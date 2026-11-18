"""Таблицы этапа 3 в data/civion.duckdb и чтение для API.

forecasts(target_id, entity, model, origin, horizon, period, p10, p50, p90, run_id)
model_metrics(target_id, model, horizon, mae, wape, mase, coverage80, n_points, window,
              + rel_prophet, n_eval_cov, cal_window, q_lo, q_hi, run_id)
scenarios(target_id, scenario, period, value, method, run_id)
macro_runs(run_id, step, status, started_at, duration_s, n_rows, message)

Источник правды для отката – parquet в reports/macro/ (его бэкапит и откатывает воркер); таблицы DuckDB
пересоздаются из него (publish_from_reports). Публикация рядов (engine/sources/store.py) заменяет файл DuckDB целиком, но
переносит эти таблицы из прежнего файла.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime

import duckdb
import pandas as pd

from engine.config import REPORTS_DIR
from engine.macro import panel as P

log = logging.getLogger("macro")
REPORT_DIR = REPORTS_DIR / "macro"
TABLES = ("forecasts", "model_metrics", "scenarios", "macro_runs")

DDL = {
    "forecasts": "target_id VARCHAR, entity VARCHAR, model VARCHAR, origin DATE, horizon INTEGER, period DATE, "
                 "p10 DOUBLE, p50 DOUBLE, p90 DOUBLE, run_id VARCHAR",
    "model_metrics": "target_id VARCHAR, model VARCHAR, horizon INTEGER, mae DOUBLE, wape DOUBLE, mase DOUBLE, "
                     "coverage80 DOUBLE, n_points INTEGER, \"window\" VARCHAR, rel_prophet DOUBLE, n_eval_cov INTEGER, "
                     "cal_window VARCHAR, q_lo DOUBLE, q_hi DOUBLE, run_id VARCHAR",
    "scenarios": "target_id VARCHAR, scenario VARCHAR, period DATE, value DOUBLE, method VARCHAR, run_id VARCHAR",
    "macro_runs": "run_id VARCHAR, step VARCHAR, status VARCHAR, started_at TIMESTAMP, duration_s DOUBLE, "
                  "n_rows INTEGER, message VARCHAR",
}
FILES = {"forecasts": "forecasts.parquet", "model_metrics": "model_metrics.parquet", "scenarios": "scenarios.parquet"}


def new_run_id() -> str:
    return datetime.now().strftime("macro-%Y%m%d-%H%M%S")


def ensure_tables(con: duckdb.DuckDBPyConnection) -> None:
    for t, cols in DDL.items():
        con.execute(f"create table if not exists {t} ({cols})")


def write_table(con, name: str, df: pd.DataFrame) -> int:
    """Заменить содержимое таблицы (в одной транзакции) строками df (недостающие столбцы – NULL)."""
    cols = [c.split()[0].strip('"') for c in DDL[name].split(", ")]
    df = df.reindex(columns=cols)
    con.execute(f"drop table if exists {name}")
    con.execute(f"create table {name} ({DDL[name]})")
    con.register("_df", df)
    con.execute(f"insert into {name} select * from _df")
    con.unregister("_df")
    return len(df)


def publish_from_reports(extra_runs: pd.DataFrame | None = None) -> dict:
    """Пересоздать таблицы DuckDB из parquet-файлов reports/macro/. Нет файла – таблица остаётся пустой."""
    counts = {}
    con = P.connect(read_only=False)
    try:
        ensure_tables(con)
        con.execute("begin")
        for name, f in FILES.items():
            path = REPORT_DIR / f
            df = pd.read_parquet(path) if path.exists() else pd.DataFrame()
            counts[name] = write_table(con, name, df)
        if extra_runs is not None and len(extra_runs):
            con.register("_r", extra_runs.reindex(columns=[c.split()[0] for c in DDL["macro_runs"].split(", ")]))
            con.execute("insert into macro_runs select * from _r")
            con.unregister("_r")
        con.execute("commit")
    except Exception:
        try:
            con.execute("rollback")
        except duckdb.Error:
            pass
        raise
    finally:
        con.close()
    log.info("macro_published  %s", counts)
    return counts


def log_run(step: str, status: str, started: float, n_rows: int, message: str, run_id: str) -> pd.DataFrame:
    return pd.DataFrame([{"run_id": run_id, "step": step, "status": status, "started_at": pd.Timestamp(datetime.fromtimestamp(started)),
                          "duration_s": round(time.time() - started, 1), "n_rows": n_rows, "message": message[:500]}])
