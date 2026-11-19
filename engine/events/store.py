"""DuckDB data/events.duckdb (путь – CIVION_EVENTS_DB): отдельный файл, как у ниш и прогнозов бизнеса, – публикация рядов
(publish_series) заменяет civion.duckdb целиком, а события пересчитываются независимо от неё.

Таблицы:
  events(id, published_at, source, title, url, kind_raw, kind, kind_prob, regions[], okveds[], okveds_sim[], sign,
         strength, confidence, factor, magnitude (JSON), also_in (JSON), n_sources, built_at)
         – одна запись на историю; published_at – UTC без пояса; хранятся только заголовки и ссылки;
  event_scores(business_id, event_id, score, components (JSON), impact (JSON), published_at, scored_at)
         – значимость и влияние на конкретный бизнес (engine/events/score.py).
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import duckdb
import pandas as pd

from engine.config import DATA_DIR

_lock = threading.Lock()

DDL = {
    "events": """create table if not exists events (
        id varchar primary key, published_at timestamp, source varchar, title varchar, url varchar, kind_raw varchar,
        kind varchar, kind_prob double, regions varchar[], okveds varchar[], okveds_sim varchar[], sign integer,
        strength integer, confidence double, factor varchar, magnitude varchar, also_in varchar, n_sources integer,
        built_at timestamp)""",
    "event_scores": """create table if not exists event_scores (
        business_id integer, event_id varchar, score double, components varchar, impact varchar,
        published_at timestamp, scored_at timestamp, primary key (business_id, event_id))""",
}


def db_path() -> Path:
    return Path(os.environ.get("CIVION_EVENTS_DB") or (DATA_DIR / "events.duckdb"))


def connect(read_only: bool = False, retries: int = 40) -> duckdb.DuckDBPyConnection:
    p = db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    if read_only and not p.exists():
        raise FileNotFoundError(str(p))
    last = None
    for _ in range(retries):
        try:
            con = duckdb.connect(str(p), read_only=read_only)
            if not read_only:
                for ddl in DDL.values():
                    con.execute(ddl)
            return con
        except duckdb.Error as e:       # файл занят другим процессом или соединением (воркер / API) – ждём
            last = e
            time.sleep(0.25)
    raise last


def _jsonable(v):
    return json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v


def save_events(df: pd.DataFrame) -> int:
    """Заменить таблицу events целиком (лента пересобирается из сырых файлов, это идемпотентно)."""
    d = df.copy()
    d["published_at"] = pd.to_datetime(d["published_at"], utc=True).dt.tz_convert("UTC").dt.tz_localize(None)
    d["magnitude"] = d["magnitude"].map(_jsonable)
    d["also_in"] = d["also_in"].map(_jsonable)
    d["built_at"] = pd.Timestamp.now("UTC").tz_localize(None)
    cols = ["id", "published_at", "source", "title", "url", "kind_raw", "kind", "kind_prob", "regions", "okveds", "okveds_sim",
            "sign", "strength", "confidence", "factor", "magnitude", "also_in", "n_sources", "built_at"]
    d = d[cols]
    with _lock:
        con = connect()
        try:
            con.register("_ev", d)
            con.execute("begin")
            con.execute("delete from events")
            con.execute("insert into events select * from _ev")
            con.execute("commit")
        finally:
            con.close()
    return len(d)


def _row(r: dict) -> dict:
    for k in ("magnitude", "also_in"):
        try:
            r[k] = json.loads(r[k]) if r.get(k) else ({} if k == "magnitude" else [])
        except ValueError:
            r[k] = {} if k == "magnitude" else []
    pa = r["published_at"]
    r["published_at"] = pa.isoformat() + "Z" if hasattr(pa, "isoformat") else str(pa)
    for k in ("regions", "okveds", "okveds_sim"):
        r[k] = list(r.get(k) or [])
    return r


_ev_cache: dict[tuple, list[dict]] = {}


def _stamp() -> int:
    """Отметка версии файла: кэш чтения действителен, пока файл не менялся (воркер пишет событие или оценки – отметка меняется)."""
    try:
        st = db_path().stat()
        return st.st_mtime_ns ^ st.st_size
    except OSError:
        return 0


def read_events(where: str = "", params: list | None = None, order: str = "published_at desc", limit: int | None = None) -> list[dict]:
    key = ("events", where, tuple(params or []), order, limit, _stamp())
    hit = _ev_cache.get(key)
    if hit is not None:
        return [dict(r) for r in hit]
    rows = _read_events(where, params, order, limit)
    if len(_ev_cache) > 64:
        _ev_cache.clear()
    _ev_cache[key] = rows
    return [dict(r) for r in rows]


def _read_events(where: str = "", params: list | None = None, order: str = "published_at desc", limit: int | None = None) -> list[dict]:
    try:
        con = connect(read_only=True)
    except FileNotFoundError:
        return []
    try:
        sql = "select * from events " + (f"where {where} " if where else "") + f"order by {order}" + (f" limit {int(limit)}" if limit else "")
        cur = con.execute(sql, params or [])
        cols = [c[0] for c in cur.description]
        return [_row(dict(zip(cols, r, strict=True))) for r in cur.fetchall()]
    except duckdb.CatalogException:
        return []
    finally:
        con.close()


def get_event(event_id: str) -> dict | None:
    rows = read_events("id = ?", [event_id], limit=1)
    return rows[0] if rows else None


def replace_scores(business_id: int, rows: list[dict]) -> None:
    """Перезаписать оценки бизнеса целиком."""
    df = pd.DataFrame(rows, columns=["business_id", "event_id", "score", "components", "impact", "published_at", "scored_at"]) if rows \
        else pd.DataFrame(columns=["business_id", "event_id", "score", "components", "impact", "published_at", "scored_at"])
    for c in ("components", "impact"):
        df[c] = df[c].map(_jsonable)
    with _lock:
        con = connect()
        try:
            con.execute("begin")
            con.execute("delete from event_scores where business_id = ?", [business_id])
            if len(df):
                con.register("_sc", df)
                con.execute("insert into event_scores select * from _sc")
            con.execute("commit")
        finally:
            con.close()


def read_scores(business_id: int) -> list[dict]:
    key = ("scores", business_id, _stamp())
    hit = _ev_cache.get(key)
    if hit is not None:
        return [dict(r) for r in hit]
    rows = _read_scores(business_id)
    if len(_ev_cache) > 64:
        _ev_cache.clear()
    _ev_cache[key] = rows
    return [dict(r) for r in rows]


def _read_scores(business_id: int) -> list[dict]:
    try:
        con = connect(read_only=True)
    except FileNotFoundError:
        return []
    try:
        cur = con.execute("select * from event_scores where business_id = ? order by score desc", [business_id])
        cols = [c[0] for c in cur.description]
        out = []
        for r in cur.fetchall():
            d = dict(zip(cols, r, strict=True))
            for k in ("components", "impact"):
                d[k] = json.loads(d[k]) if d.get(k) else {}
            out.append(d)
        return out
    except duckdb.CatalogException:
        return []
    finally:
        con.close()
