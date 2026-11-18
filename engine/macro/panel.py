"""Загрузка цели из DuckDB в месячную панель (entity, date, value) и преобразования ряда.

Источник – таблицы series / series_meta в data/civion.duckdb (engine/sources/store.py): все версии
наблюдений с vintage_at.

Правило vintage_at (бэктест не подглядывает в будущее). Для даты прогноза origin наблюдение известно, если
его период <= origin и версия появилась не позже origin + задержка публикации (release_lag_days). Версия,
загруженная при первом наполнении ряда (первый день загрузки), считается «исходной публикацией» и известна
всегда: иначе при первой загрузке всей истории одним днём все origin в прошлом остались бы без данных.
Ограничение: пока в хранилище нет пересмотров (все версии – одного дня), вся история – исходная публикация и
бэктест делается на последних (пересмотренных) значениях, а не на тех, что видели в реальном времени.
`TargetData.n_vintage_days` показывает, сколько разных дней загрузки накоплено.
"""

from __future__ import annotations

import fnmatch
import time

import duckdb
import numpy as np
import pandas as pd

from engine.macro.registry import Target
from engine.sources.store import DUCKDB_FILE

_DAILY_TAIL_DAYS = {"D": 4, "W": 8}      # месяц считается полным, если данные доходят до конца месяца с таким зазором


def connect(path=None, read_only: bool = True, retries: int = 20) -> duckdb.DuckDBPyConnection:
    """Соединение с DuckDB. Файл на Windows занят, пока его пишет другой процесс, – ждём."""
    path = str(path or DUCKDB_FILE)
    last = None
    for _ in range(retries):
        try:
            return duckdb.connect(path, read_only=read_only)
        except duckdb.IOException as e:       # noqa: PERF203
            last = e
            time.sleep(0.5)
    raise last


# --------------------------------------------------------------- версии и агрегация

def as_of(df: pd.DataFrame, cutoff: pd.Timestamp | None) -> pd.DataFrame:
    """Актуальные на cutoff значения: по каждому (series_id, period) – самая поздняя версия среди известных.
    Известна версия с vintage_at <= cutoff или из первого дня загрузки ряда (см. docstring модуля)."""
    if df.empty:
        return df
    if cutoff is not None:
        first = df.groupby("series_id")["vintage_at"].transform("min").dt.normalize()
        ok = (df["vintage_at"] <= cutoff) | (df["vintage_at"].dt.normalize() == first)
        df = df[ok]
    return df.sort_values("vintage_at").drop_duplicates(["series_id", "period"], keep="last")


def to_monthly(df: pd.DataFrame, freq: str, agg: str) -> pd.DataFrame:
    """Свернуть ряды до месяцев. df: series_id, entity, period, value, vintage_at. Неполные месяцы
    (данные не доходят до конца месяца) отбрасываются, как и месяцы, куда попало меньше половины
    обычного числа наблюдений."""
    if df.empty or freq == "M":
        out = df.assign(date=df["period"].dt.to_period("M").dt.to_timestamp()) if len(df) else df.assign(date=pd.NaT)
        return out[["series_id", "entity", "date", "value", "vintage_at"]]
    d = df.assign(date=df["period"].dt.to_period("M").dt.to_timestamp())
    g = d.groupby(["series_id", "entity", "date"])
    fn = {"last": "last", "mean": "mean", "sum": "sum"}[agg]
    out = g.agg(value=("value", fn), vintage_at=("vintage_at", "max"), last=("period", "max"), n=("period", "size")
                ).reset_index()
    end = out["date"] + pd.offsets.MonthEnd(0)
    out = out[out["last"] >= end - pd.Timedelta(days=_DAILY_TAIL_DAYS.get(freq, 4))]
    typ = out.groupby("series_id")["n"].transform("median")
    out = out[out["n"] >= 0.5 * typ]
    return out[["series_id", "entity", "date", "value", "vintage_at"]]


def _glob(patterns: list[str]) -> str:
    return " or ".join(f"s.series_id glob '{p}'" for p in patterns)


class TargetData:
    """Все версии наблюдений цели из DuckDB; panel() – месячная панель на дату прогноза."""

    def __init__(self, t: Target, raw: pd.DataFrame, src_freq: str, names: dict[str, str]):
        self.t = t
        self.raw = raw
        self.src_freq = src_freq
        self.names = names                                   # entity -> название региона / показателя
        self.n_vintage_days = int(raw["vintage_at"].dt.normalize().nunique()) if len(raw) else 0
        self._cache: dict = {}

    @property
    def entities(self) -> list[str]:
        return sorted(self.raw["entity"].unique())

    @property
    def updated_at(self) -> pd.Timestamp | None:
        return self.raw["vintage_at"].max() if len(self.raw) else None

    def panel(self, origin: pd.Timestamp | None = None, cutoff: pd.Timestamp | None = None) -> pd.DataFrame:
        """Месячная панель entity, date, value (значение * scale + offset), даты <= origin.
        cutoff – момент, по которому отбираются версии; по умолчанию из origin и release_lag_days."""
        t = self.t
        if cutoff is None and origin is not None and self.n_vintage_days > 1:
            cutoff = origin + pd.offsets.MonthEnd(0) + pd.Timedelta(days=t.release_lag_days)
        key = (cutoff,)
        if key not in self._cache:
            lat = as_of(self.raw, cutoff)
            m = to_monthly(lat, self.src_freq, t.agg)
            m = m.assign(value=m["value"].astype(float) * t.scale + t.offset)
            m = m[np.isfinite(m["value"])]
            self._cache[key] = m[["entity", "date", "value"]].sort_values(["entity", "date"]).reset_index(drop=True)
            if len(self._cache) > 4:
                self._cache.pop(next(iter(self._cache)))
        p = self._cache[key]
        return p if origin is None else p[p["date"] <= origin]


def region_names() -> dict[str, str]:
    """Код региона (ОКАТО) -> название, reference/regions.csv."""
    import csv

    from engine.sources.regions import REGIONS_CSV
    with REGIONS_CSV.open(encoding="utf-8", newline="") as f:
        return {r["code"]: r["name"] for r in csv.DictReader(f)}


def load_target(t: Target, con: duckdb.DuckDBPyConnection | None = None, entity: str | None = None) -> TargetData:
    """Прочитать цель из DuckDB (все версии; entity – только один регион). Пустой результат – ValueError (нет данных)."""
    own = con is None
    con = con or connect()
    try:
        raw = con.execute(
            f"select s.series_id, m.geo_code as entity, m.freq, s.period, s.value, s.vintage_at "
            f"from series s join series_meta m using (series_id) "
            f"where m.geo_level = ? and ({_glob(t.series)})" + (" and m.geo_code = ?" if entity else ""),
            [t.level] + ([entity] if entity else [])).df()
    finally:
        if own:
            con.close()
    if raw.empty:
        raise ValueError(f"{t.id}: в DuckDB нет рядов {t.series} (уровень {t.level})")
    freqs = raw["freq"].unique()
    if len(freqs) != 1:
        raise ValueError(f"{t.id}: у рядов разные частоты {list(freqs)}")
    names = region_names() if t.level == "region" else {"RU": "Россия"}
    return TargetData(t, raw.drop(columns="freq"), str(freqs[0]), names)


def wide(panel: pd.DataFrame) -> pd.DataFrame:
    """Панель (entity, date, value) -> матрица дата × entity."""
    return panel.pivot(index="date", columns="entity", values="value").sort_index()


def month_range(a: pd.Timestamp, b: pd.Timestamp) -> pd.DatetimeIndex:
    return pd.date_range(a, b, freq="MS")


# --------------------------------------------------------------- преобразования ряда

def forward(y: pd.Series, transform: str) -> pd.Series:
    """Ряд в единицах цели -> ряд, который видит модель. Индекс – месячный (MS), без пропусков."""
    if transform == "level":
        return y
    if transform == "log":
        return np.log(y)
    if transform == "yoy":
        return (y / y.shift(12) - 1) * 100
    if transform == "mom":
        return (y / y.shift(1) - 1) * 100
    raise ValueError(transform)


def inverse(base: pd.Series, fc: np.ndarray, transform: str) -> np.ndarray:
    """Прогноз модели (в шкале transform) -> единицы цели. base – история в единицах цели до origin."""
    fc = np.asarray(fc, float)
    if transform == "level":
        return fc
    if transform == "log":
        return np.exp(fc)
    h = len(fc)
    out: list[float] = []
    last = base.index[-1]
    if transform == "yoy":
        for i in range(1, h + 1):
            ref_date = last + pd.DateOffset(months=i - 12)
            ref = out[i - 13] if i > 12 else base.get(ref_date, np.nan)
            out.append(ref * (1 + fc[i - 1] / 100))
        return np.array(out)
    if transform == "mom":
        cur = base.iloc[-1]
        for i in range(h):
            cur = cur * (1 + fc[i] / 100)
            out.append(cur)
        return np.array(out)
    raise ValueError(transform)


def regular(y: pd.Series, max_gap: int = 2, fill: str = "linear") -> pd.Series:
    """Месячный ряд без пропусков: с первого до последнего месяца. Дыры до max_gap месяцев подряд заполняются:
    fill = linear – линейно; fill = yoy – значением того же месяца год назад × средний (геометрически) рост г/г в ближайших
    известных месяцах до и после дыры (сохраняет сезонность; нужен ряд за предыдущий год). Остались более длинные дыры –
    берётся последний непрерывный участок после них."""
    y = y.dropna().sort_index()
    if len(y) < 2:
        return y
    full = y.reindex(pd.date_range(y.index[0], y.index[-1], freq="MS"))
    if full.isna().any():
        if fill == "yoy" and (full > 0).all(skipna=True):
            full = _fill_yoy(full, max_gap)
        full = full.interpolate(limit=max_gap, limit_area="inside")
        if full.isna().any():
            last_gap = full.index[full.isna()][-1]
            full = full[full.index > last_gap]
    return full


def _fill_yoy(full: pd.Series, max_gap: int) -> pd.Series:
    out = full.copy()
    isna = out.isna().to_numpy()
    n, i = len(out), 0
    while i < n:
        if not isna[i]:
            i += 1
            continue
        j = i
        while j < n and isna[j]:
            j += 1
        if j - i <= max_gap and i >= 1 and j < n:
            ratios = []
            for k in (i - 1, j):                              # ближайшие известные месяцы до и после дыры
                if k - 12 >= 0 and not np.isnan(out.iloc[k - 12]):
                    ratios.append(np.log(out.iloc[k] / out.iloc[k - 12]))
            if ratios:
                g = float(np.mean(ratios))
                for m in range(i, j):
                    if m - 12 >= 0 and not np.isnan(out.iloc[m - 12]):
                        out.iloc[m] = out.iloc[m - 12] * np.exp(g)
        i = j
    return out


# --------------------------------------------------------------- национальные ковариаты

def covariates(cfg: dict, con: duckdb.DuckDBPyConnection | None = None, names: list[str] | None = None) -> pd.DataFrame:
    """Национальные месячные ковариаты (раздел covariates конфига): индекс – месяц, столбцы – имена.
    Нет ряда в DuckDB – столбца просто нет."""
    own = con is None
    con = con or connect()
    cols = {}
    try:
        for name, c in (cfg.get("covariates") or {}).items():
            if names is not None and name not in names:
                continue
            raw = con.execute("select s.series_id, 'RU' as entity, m.freq, s.period, s.value, s.vintage_at from series s "
                              "join series_meta m using (series_id) where s.series_id = ?", [c["series"]]).df()
            if raw.empty:
                continue
            freq = raw["freq"].iloc[0]
            lat = as_of(raw.drop(columns="freq"), None)
            m = to_monthly(lat, freq, c.get("agg", "last"))
            s = m.set_index("date")["value"].astype(float).sort_index() * c.get("scale", 1.0) + c.get("offset", 0.0)
            if c.get("dlog"):
                s = np.log(s).diff() * 100
            cols[name] = s
    finally:
        if own:
            con.close()
    return pd.DataFrame(cols).sort_index()


def match_series(pattern: str, ids: list[str]) -> list[str]:
    return [i for i in ids if fnmatch.fnmatchcase(i, pattern)]
