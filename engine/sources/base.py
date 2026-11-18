"""Базовые классы коннекторов.

Каждый источник – наследник Source с тремя методами:

    fetch(ctx) -> FetchResult      скачать сырые файлы в data/raw/<имя>/ (перезаписываются только
                                   изменившиеся: engine.io_util.write_if_changed); нет сети –
                                   SourceUnavailable (воркер считает это «отложено», а не сбоем)
    parse(ctx) -> DataFrame        длинная таблица series_id, period, value из сырых файлов
    meta()     -> list[SeriesMeta] описание рядов, которые вернул последний parse()

parse() работает только с файлами на диске и не ходит в сеть: тесты разбирают сохранённые
образцы из tests/fixtures/sources/<имя>/ без интернета.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pandas as pd
import requests

from engine.config import RAW_DIR
from engine.io_util import write_if_changed

USER_AGENT = "CiVion-data/0.1"
FREQS = ("D", "W", "M", "Q", "Y")
GEO_LEVELS = ("country", "region", "city")
log = logging.getLogger("sources")


class SourceUnavailable(RuntimeError):
    """Источник недоступен (нет сети, сайт лёг, страница изменилась): скачивание откладывается,
    ранее опубликованные данные остаются."""


@dataclass
class SeriesMeta:
    series_id: str
    name: str
    unit: str
    freq: str                       # 'D','W','M','Q','Y'
    geo_level: str                  # 'country','region','city'
    geo_code: str                   # 'RU', код региона (ОКАТО, 2 знака) или код города из configs/cities.yaml
    source: str
    source_url: str
    license: str
    okved: str | None = None
    next_expected_at: pd.Timestamp | None = None   # считает рамка: период + лаг публикации из sources.yaml


@dataclass
class FetchResult:
    changed: list[str] = field(default_factory=list)      # файлы, содержимое которых изменилось
    unchanged: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)        # частичные сбои и пояснения для лога

    def add(self, path: Path, was_changed: bool) -> None:
        (self.changed if was_changed else self.unchanged).append(path.name)

    def require_some(self, what: str = "") -> FetchResult:
        """Если не скачан ни один файл – источник недоступен; частичный успех остаётся с пометками в notes."""
        if not (self.changed or self.unchanged):
            raise SourceUnavailable(f"{what}: не удалось скачать ни одного файла: " + "; ".join(self.notes[:3]))
        return self


class Http:
    """requests с вежливыми настройками: User-Agent CiVion-data/0.1, пауза между запросами,
    повтор при временных ошибках. Любой сбой сети или ответ не 2xx – SourceUnavailable."""

    def __init__(self, delay_s: float = 1.0, timeout: float = 60, retries: int = 2):
        self.delay_s, self.timeout, self.retries = delay_s, timeout, retries
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self._last = 0.0
        self._streak = 0               # запросов подряд без успеха: сеть лежит – не мучаем остальные файлы источника

    def get(self, url: str, *, params: dict | None = None, verify=True, headers: dict | None = None,
            timeout: float | None = None, stream: bool = False, session: requests.Session | None = None):
        err = ""
        if self._streak >= 3:
            raise SourceUnavailable(f"{url}: пропущено, три запроса подряд не удались")
        for attempt in range(self.retries + 1):
            wait = self.delay_s - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            try:
                r = (session or self.session).get(url, params=params, verify=verify, headers=headers,
                                                  stream=stream, timeout=timeout or self.timeout)
            except requests.RequestException as e:
                err = f"{type(e).__name__}: {str(e)[:200]}"
            else:
                if r.status_code < 400:
                    self._streak = 0
                    return r
                err = f"HTTP {r.status_code}"
                if r.status_code < 500 and r.status_code != 429:
                    break               # 4xx (кроме 429) повтором не лечится
                if r.status_code == 429:    # лимит запросов: ждём, сколько просит сервер (или нарастающую паузу)
                    ra = r.headers.get("Retry-After", "")
                    pause = min(float(ra), 90) if ra.isdigit() else 20 * (attempt + 1)
                    if attempt < self.retries:
                        time.sleep(pause)
                    continue
            if attempt < self.retries:
                time.sleep(2 * (attempt + 1))
        self._streak += 1
        raise SourceUnavailable(f"{url}: {err}")

    def bytes(self, url: str, **kw) -> bytes:
        return self.get(url, **kw).content

    def text(self, url: str, encoding: str | None = None, **kw) -> str:
        r = self.get(url, **kw)
        if encoding:
            r.encoding = encoding
        return r.text


@dataclass
class Context:
    """Всё, что нужно fetch/parse: папка сырых файлов, параметры из sources.yaml, HTTP-клиент."""

    name: str
    raw_dir: Path
    params: dict = field(default_factory=dict)
    http: Http = field(default_factory=Http)
    today: date = field(default_factory=date.today)

    def download(self, result: FetchResult, filename: str, url: str, check=None, transform=None, **kw) -> bool:
        """Скачать url в raw_dir/filename. Сбой одного файла не роняет источник: он попадает в
        result.notes (если не скачалось вообще ничего, FetchResult.require_some поднимет SourceUnavailable).
        check(data) -> None или текст причины: ответ не тот (страница ошибки вместо данных).
        transform(data) -> bytes: убрать из ответа служебные поля, меняющиеся при каждом запросе
        (иначе файл «изменился» при каждом скачивании)."""
        try:
            data = self.http.bytes(url, **kw)
            why = check(data) if check else None
            if why:
                raise SourceUnavailable(f"{url}: {why}")
        except SourceUnavailable as e:
            result.notes.append(f"{filename}: {e}")
            log.warning("download_failed  %s: %s", filename, e)
            return False
        return self.save(filename, transform(data) if transform else data, result)

    def save(self, name: str, data: bytes, result: FetchResult | None = None) -> bool:
        """Записать сырой файл в raw_dir, только если содержимое изменилось."""
        changed = write_if_changed(self.raw_dir / name, data)
        if result is not None:
            result.add(self.raw_dir / name, changed)
        return changed


class Source:
    """Базовый класс. Подклассы задают name и реализуют fetch/parse; описание рядов накапливается
    через self.add_meta() внутри parse() и отдаётся meta()."""

    name: str = ""
    raw_subdir: str | None = None       # если сырые файлы лежат не в data/raw/<name> (совместимость с прежними шагами)

    def __init__(self, name: str | None = None, every_h: float = 24, lag_days: float | dict = 0,
                 params: dict | None = None, raw_dir: Path | None = None):
        self.name = name or self.name
        self.every_h = every_h
        self.lag_days = lag_days
        self.params = params or {}
        self.raw_dir = Path(raw_dir) if raw_dir else RAW_DIR / (self.raw_subdir or self.name)
        self._meta: dict[str, SeriesMeta] = {}

    def context(self) -> Context:
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        return Context(self.name, self.raw_dir, self.params, Http(delay_s=float(self.params.get("delay_s", 1.0)),
                                                                     retries=int(self.params.get("retries", 2))))

    def fetch(self, ctx: Context) -> FetchResult:
        raise NotImplementedError

    def parse(self, ctx: Context) -> pd.DataFrame:
        raise NotImplementedError

    def meta(self) -> list[SeriesMeta]:
        return list(self._meta.values())

    def add_meta(self, series_id: str, **kw) -> None:
        kw.setdefault("source", self.name)
        self._meta[series_id] = SeriesMeta(series_id=series_id, **kw)

    @staticmethod
    def frame(rows: list[tuple]) -> pd.DataFrame:
        df = pd.DataFrame(rows, columns=["series_id", "period", "value"])
        df["period"] = pd.to_datetime(df["period"])
        df["value"] = pd.to_numeric(df["value"], errors="coerce")
        return df.dropna(subset=["value"]).sort_values(["series_id", "period"]).reset_index(drop=True)


_RU = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
               ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t",
                "u", "f", "h", "c", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"], strict=True))


def slug(text: str, max_len: int = 48) -> str:
    """«Бензин АИ-92, л» -> 'benzin_ai_92_l': латинская часть идентификатора ряда."""
    s = "".join(_RU.get(ch, ch) for ch in str(text).lower())
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    return s[:max_len].strip("_") or "x"


def freq_offset(freq: str) -> pd.DateOffset:
    return {"D": pd.DateOffset(days=1), "W": pd.DateOffset(weeks=1), "M": pd.DateOffset(months=1),
            "Q": pd.DateOffset(months=3), "Y": pd.DateOffset(years=1)}[freq]


def resolve_lag(lag, freq: str) -> float:
    """lag_days в sources.yaml: число (для всех частот) или словарь {частота: дни}."""
    if isinstance(lag, dict):
        return float(lag.get(freq, lag.get("default", 0)))
    return float(lag or 0)


def next_expected(last_period, freq: str, lag_days: float) -> pd.Timestamp:
    """Когда ждать следующее наблюдение: начало периода, следующего за последним, плюс его длина
    (то есть его конец) и лаг публикации из sources.yaml. Для дневных рядов – следующий день + лаг."""
    last = pd.Timestamp(last_period)
    if freq == "D":
        return last + pd.Timedelta(days=1 + lag_days)
    return last + freq_offset(freq) * 2 + pd.Timedelta(days=lag_days)
