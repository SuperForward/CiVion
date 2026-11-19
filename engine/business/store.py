"""Таблица business_forecasts в DuckDB (data/business.duckdb; путь можно задать CIVION_BUSINESS_DB).

business_forecasts(business_id, metric, period, p10, p50, p90, method, history_months, run_id)

Отдельный файл, а не data/civion.duckdb: публикация рядов (engine/sources/store.py) заменяет тот файл целиком, а читатели
макропрогнозов держат его открытым; прогнозы бизнеса пересчитываются чаще и не должны ждать их."""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path

import duckdb

from engine.business.forecast import Forecast
from engine.config import DATA_DIR

_lock = threading.Lock()
DDL = ("business_id INTEGER, metric VARCHAR, period DATE, p10 DOUBLE, p50 DOUBLE, p90 DOUBLE, method VARCHAR, "
       "history_months INTEGER, run_id VARCHAR, meta VARCHAR")


def db_path() -> Path:
    return Path(os.environ.get("CIVION_BUSINESS_DB") or (DATA_DIR / "business.duckdb"))


def _connect(read_only: bool = False, retries: int = 40) -> duckdb.DuckDBPyConnection:
    p = db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    last = None
    for _ in range(retries):
        try:
            con = duckdb.connect(str(p), read_only=read_only)
            return con
        except duckdb.IOException as e:     # файл занят другим процессом (воркер / API) – ждём
            last = e
            time.sleep(0.25)
    raise last


def _meta(f: Forecast) -> dict:
    return {"interval_method": f.interval_method, "seasonality_source": f.seasonality_source, "cpi_adjusted": f.cpi_adjusted,
            "backtest_errors": f.backtest_errors, "notes": f.notes, "seasonality": f.seasonality}


def new_run_id() -> str:
    return datetime.now().strftime("biz-%Y%m%d-%H%M%S")


def save(business_id: int, forecasts: list[Forecast], run_id: str | None = None) -> str:
    """Заменить прогнозы бизнеса (прежние строки удаляются)."""
    run_id = run_id or new_run_id()
    _cache.pop((str(db_path()), business_id), None)
    with _lock:
        con = _connect()
        try:
            con.execute(f"create table if not exists business_forecasts ({DDL})")
            con.execute("delete from business_forecasts where business_id = ?", [business_id])
            rows = [(business_id, f.metric, p, float(a), float(b), float(c), f.method, f.history_months, run_id,
                     json.dumps(_meta(f), ensure_ascii=False))
                    for f in forecasts
                    for p, a, b, c in zip(f.periods, f.p10, f.p50, f.p90, strict=True)]
            if rows:
                con.executemany("insert into business_forecasts values (?,?,?,?,?,?,?,?,?,?)", rows)
        finally:
            con.close()
    return run_id


def clear(business_id: int) -> None:
    _cache.pop((str(db_path()), business_id), None)
    if not db_path().exists():
        return
    with _lock:
        con = _connect()
        try:
            con.execute(f"create table if not exists business_forecasts ({DDL})")
            con.execute("delete from business_forecasts where business_id = ?", [business_id])
        finally:
            con.close()


_cache: dict[tuple, tuple[float, list[dict]]] = {}
CACHE_TTL = 10.0        # секунд: экраны «Пульс», «Прогноз», «Риски» читают прогноз по нескольку раз за запрос


def load(business_id: int) -> list[dict]:
    """Прогноз бизнеса из кэша (10 с, сбрасывается при save/clear в этом процессе; воркер в другом процессе виден через TTL)."""
    key = (str(db_path()), business_id)
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_TTL:
        return [dict(r) for r in hit[1]]
    rows = _load_uncached(business_id)
    _cache[key] = (time.monotonic(), rows)
    return [dict(r) for r in rows]


def _load_uncached(business_id: int) -> list[dict]:
    """Строки прогноза бизнеса: metric, period, p10, p50, p90, method, history_months, run_id (по метрике и периоду)."""
    if not db_path().exists():
        return []
    with _lock:
        con = _connect(read_only=True)
        try:
            names = {r[0] for r in con.execute("select table_name from duckdb_tables()").fetchall()}
            if "business_forecasts" not in names:
                return []
            cur = con.execute("select metric, period, p10, p50, p90, method, history_months, run_id, meta from business_forecasts "
                              "where business_id = ? order by metric, period", [business_id])
            cols = [d[0] for d in cur.description]
            out = [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
            for r in out:
                r["meta"] = json.loads(r["meta"]) if r.get("meta") else {}
            return out
        finally:
            con.close()
