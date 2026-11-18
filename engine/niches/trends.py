"""Поисковый интерес по нише: Google Trends через неофициальный клиент pytrends (прокси спроса, не продажи).

Запросы: 2–4 ключевых слова на нишу (колонка trends в reference/okved_synonyms.csv), 5 лет, шаг – неделя (так отдаёт
Trends для «today 5-y»), затем среднее по месяцам. География: RU и, по запросу, регион города (ISO 3166-2, REGION_GEO).
Слова одной ниши идут в одном запросе, поэтому их относительные масштабы сохраняются (сумма по словам = интерес ниши).

Правила вежливости. Между запросами пауза (PAUSE_S, по умолчанию 20 с, плюс случайные 0–5 с). Ответ HTTP 429 (лимит) –
сразу останавливаем сбор: пропуск записывается в data/raw/trends/_status.json (какие ниши остались без данных и когда
была попытка), лимит не обходится – ни смены адреса, ни прокси, ни повторов «в лоб». Следующий запуск продолжает с того
места, где остановился: уже скачанные ниши не запрашиваются повторно, пока кэш свежий (CACHE_DAYS).
Сырой результат каждой ниши – data/raw/trends/<geo>__<ниша>.json (в git не попадает)."""

from __future__ import annotations

import json
import logging
import random
import time
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from engine.config import RAW_DIR, ROOT
from engine.niches import okved

log = logging.getLogger("niches.trends")
TRENDS_DIR = RAW_DIR / "trends"
STATUS = TRENDS_DIR / "_status.json"
SYN_CSV = ROOT / "reference" / "okved_synonyms.csv"
CACHE_DAYS = 30
PAUSE_S = 20.0
MAX_KEYWORDS = 4

REGION_GEO = {"moscow": "RU-MOW", "spb": "RU-SPE", "kazan": "RU-TA", "ekaterinburg": "RU-SVE", "novosibirsk": "RU-NVS",
              "nnovgorod": "RU-NIZ", "krasnodar": "RU-KDA", "samara": "RU-SAM", "rostov": "RU-ROS", "ufa": "RU-BA",
              "chelyabinsk": "RU-CHE", "perm": "RU-PER", "voronezh": "RU-VOR"}


class RateLimited(RuntimeError):
    """Google ответил 429: сбор прекращается, лимит не обходится."""


def keywords_by_niche() -> dict[str, list[str]]:
    """{ниша: ключевые слова}: слова ПЕРВОЙ строки синонимов, попавшей в нишу (основной вид деятельности ниши – так
    слова зоомагазина не портят профиль цветочного). Если в строке меньше двух слов – добираем из следующих строк."""
    syn = pd.read_csv(SYN_CSV, dtype=str, keep_default_na=False)
    out: dict[str, list[str]] = {}
    for r in syn.itertuples():
        kws = [k.strip() for k in r.trends.split(";") if k.strip()]
        if not kws:
            continue
        n = okved.niche_of(r.okved)
        cur = out.get(n)
        if cur is None:
            out[n] = kws[:MAX_KEYWORDS]
        elif len(cur) < 2:
            for k in kws:
                if k not in cur and len(cur) < MAX_KEYWORDS:
                    cur.append(k)
    return out


def _path(geo: str, niche: str) -> Path:
    return TRENDS_DIR / f"{geo}__{niche}.json"


def is_fresh(geo: str, niche: str, days: int = CACHE_DAYS) -> bool:
    p = _path(geo, niche)
    if not p.exists():
        return False
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if d.get("keywords") != keywords_by_niche().get(niche):       # список слов поменяли – кэш устарел
            return False
        return datetime.fromisoformat(d["fetched_at"]) > datetime.now() - timedelta(days=days)
    except (OSError, ValueError, KeyError):
        return False


def _fetch_one(kws: list[str], geo: str) -> pd.DataFrame:
    from pytrends.exceptions import TooManyRequestsError
    from pytrends.request import TrendReq
    tr = TrendReq(hl="ru-RU", tz=-180, timeout=(10, 30), retries=0, backoff_factor=0)
    try:
        tr.build_payload(kws, timeframe="today 5-y", geo=geo)
        df = tr.interest_over_time()
    except TooManyRequestsError as e:
        raise RateLimited(str(e)) from e
    except Exception as e:      # noqa: BLE001
        if "429" in str(e):
            raise RateLimited(str(e)) from e
        raise
    return df.drop(columns=["isPartial"], errors="ignore")


def collect(niches: list[str] | None = None, geos: list[str] | None = None, pause_s: float | None = None,
            max_requests: int | None = None) -> dict:
    """Скачать недостающее. Возвращает {fetched, skipped_fresh, failed, rate_limited, remaining}."""
    try:
        import pytrends  # noqa: F401
    except ImportError:
        return {"fetched": 0, "skipped_fresh": 0, "failed": 0, "rate_limited": False, "remaining": [],
                "error": "не установлен pytrends (pip install pytrends)"}
    TRENDS_DIR.mkdir(parents=True, exist_ok=True)
    kw_map = keywords_by_niche()
    niches = [n for n in (niches or sorted(kw_map)) if n in kw_map]
    geos = geos or ["RU"]
    pause = PAUSE_S if pause_s is None else pause_s
    res = {"fetched": 0, "skipped_fresh": 0, "failed": 0, "rate_limited": False, "remaining": []}
    todo = [(g, n) for g in geos for n in niches]
    n_req = 0
    for i, (geo, niche) in enumerate(todo):
        if is_fresh(geo, niche):
            res["skipped_fresh"] += 1
            continue
        if max_requests is not None and n_req >= max_requests:
            res["remaining"] = [f"{g}:{n}" for g, n in todo[i:] if not is_fresh(g, n)]
            break
        if n_req:
            time.sleep(pause + random.uniform(0, 5))
        n_req += 1
        try:
            df = _fetch_one(kw_map[niche], geo)
        except RateLimited as e:
            log.warning("trends_429  %s %s – сбор остановлен, лимит не обходим", geo, niche)
            res["rate_limited"] = True
            res["remaining"] = [f"{g}:{n}" for g, n in todo[i:] if not is_fresh(g, n)]
            res["note"] = str(e)[:200]
            break
        except Exception as e:      # noqa: BLE001
            log.warning("trends_failed  %s %s: %s", geo, niche, e)
            res["failed"] += 1
            continue
        pts = [[d.strftime("%Y-%m-%d")] + [float(v) for v in row] for d, row in zip(df.index, df.to_numpy(), strict=True)]
        _path(geo, niche).write_text(json.dumps({"geo": geo, "niche": niche, "keywords": list(df.columns), "timeframe": "today 5-y",
                                                 "fetched_at": datetime.now().isoformat(timespec="seconds"), "points": pts},
                                                ensure_ascii=False), encoding="utf-8")
        res["fetched"] += 1
    status = {"at": datetime.now().isoformat(timespec="seconds"), **res, "have": sorted(p.stem for p in TRENDS_DIR.glob("*__*.json"))}
    STATUS.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def load_monthly(niche: str, geo: str = "RU") -> pd.Series | None:
    """Месячный индекс интереса ниши (сумма слов, среднее по неделям месяца); нет файла – None."""
    p = _path(geo, niche)
    if not p.exists():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        df = pd.DataFrame(d["points"], columns=["date"] + d["keywords"])
    except (OSError, ValueError, KeyError):
        return None
    if d["keywords"] != keywords_by_niche().get(niche):            # файл собран по другому списку слов – не используем
        return None
    df["date"] = pd.to_datetime(df["date"])
    s = df.set_index("date").sum(axis=1)
    m = s.resample("MS").mean()
    return m.iloc[1:-1] if len(m) > 14 else m           # крайние месяцы неполные


def seasonal_index(m: pd.Series) -> np.ndarray | None:
    """12 коэффициентов по среднему отношению месяца к среднему своего года; нужно минимум 24 месяца и непустые значения."""
    if m is None or len(m) < 24 or float(m.sum()) <= 0:
        return None
    df = pd.DataFrame({"v": m.to_numpy(), "y": m.index.year, "mo": m.index.month})
    full = df.groupby("y")["mo"].transform("nunique") >= 11            # только годы почти целиком
    df = df[full]
    if df["y"].nunique() < 2:
        return None
    df["r"] = df["v"] / df.groupby("y")["v"].transform("mean")
    f = df.groupby("mo")["r"].mean().reindex(range(1, 13))
    if f.isna().any() or (f <= 0).any():
        return None
    return (f / f.mean()).to_numpy()

