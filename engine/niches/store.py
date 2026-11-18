"""Отдельный файл DuckDB для таблиц ниш: data/niches.duckdb (путь – переменная CIVION_NICHES_DB).

Почему не data/civion.duckdb: публикация рядов (engine/sources/store.py publish_series) заменяет тот файл целиком.
Ниши – свой файл, как и прогнозы бизнеса (engine/business/store.py): пересчитываются независимо от публикации рядов,
и ничего не нужно переносить при каждой публикации.

Таблицы:
  msp_main(snapshot, region, okved, category, n, n_new)   субъекты МСП по региону, основному ОКВЭД (до группы xx.xx) и категории
  msp_pairs(snapshot, main_code, extra_code, n)           сколько субъектов с основным main_code имеют доп. вид extra_code
  msp_codes(snapshot, code, n_main, n_any)                сколько субъектов указывают код основным / любым
  msp_okved_names(code, name)                             официальные названия ОКВЭД-2 из реестра
  msp_snapshots(snapshot, source_url, entities, files, parsed_at)
  niche_seasonality / niche_season_meta                   12 коэффициентов по нише и городу; пики, уверенность, источники
  niche_index                                             пять индексов по (ниша, город)
  niche_adjacent                                          5 смежных ниш с причинами
  niche_competition                                       плотность МСП на 10 тыс. жителей
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import duckdb
import pandas as pd

from engine.config import DATA_DIR

_lock = threading.Lock()


def db_path() -> Path:
    return Path(os.environ.get("CIVION_NICHES_DB") or (DATA_DIR / "niches.duckdb"))


def connect(read_only: bool = False, retries: int = 40) -> duckdb.DuckDBPyConnection:
    p = db_path()
    if read_only and not p.exists():
        raise FileNotFoundError(str(p))
    p.parent.mkdir(parents=True, exist_ok=True)
    last = None
    for _ in range(retries):
        try:
            return duckdb.connect(str(p), read_only=read_only)
        except duckdb.IOException as e:       # файл занят другим процессом (воркер / API) – ждём
            last = e
            time.sleep(0.25)
    raise last


def replace_table(name: str, df: pd.DataFrame, where: str | None = None) -> None:
    """Записать таблицу; where – удалить прежние строки по условию (иначе таблица пересоздаётся целиком)."""
    with _lock:
        con = connect()
        try:
            exists = con.execute("select count(*) from information_schema.tables where table_name=?", [name]).fetchall()[0][0]
            con.register("_df", df)
            if where and exists:
                con.execute(f"delete from {name} where {where}")
                con.execute(f"insert into {name} select * from _df")
            else:
                con.execute(f"create or replace table {name} as select * from _df")
        finally:
            con.close()


def read(sql: str, params: list | None = None) -> pd.DataFrame:
    """Запрос на чтение; нет файла или таблицы – пустая таблица."""
    try:
        con = connect(read_only=True)
    except FileNotFoundError:
        return pd.DataFrame()
    try:
        return con.execute(sql, params or []).df()
    except duckdb.CatalogException:
        return pd.DataFrame()
    finally:
        con.close()
