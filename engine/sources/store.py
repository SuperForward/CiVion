"""Хранилище длинных рядов.

    data/series/by_source/<источник>.parquet       все версии наблюдений: series_id, period, value, vintage_at
    data/series/by_source/<источник>.meta.parquet  описание рядов (SeriesMeta + updated_at)
    data/series/status/<источник>.json             результат последней попытки скачивания
    data/series/series.parquet, series_meta.parquet  опубликованные ряды (после проверок качества)
    data/civion.duckdb                              те же таблицы series, series_meta (+ представление series_latest)

vintage_at – время, когда наблюдение (или его новое значение) появилось у нас: бэктест берёт только
строки с vintage_at <= даты прогноза и так не подглядывает в будущее. Ряд, которого сегодня нет в
выгрузке источника, не удаляется: ранее полученные наблюдения остаются.

Публикация атомарна: временные файлы -> проверка -> подмена. Сбой на любом шаге оставляет прошлые
хорошие файлы нетронутыми.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import asdict
from datetime import datetime

import duckdb
import pandas as pd

from engine.config import DATA_DIR
from engine.sources import quality
from engine.sources.base import SeriesMeta, next_expected, resolve_lag

log = logging.getLogger("sources")

SERIES_DIR = DATA_DIR / "series"
BY_SOURCE = SERIES_DIR / "by_source"
STATUS_DIR = SERIES_DIR / "status"
SERIES_PARQUET = SERIES_DIR / "series.parquet"
META_PARQUET = SERIES_DIR / "series_meta.parquet"
REPORT_JSON = SERIES_DIR / "publish_report.json"
DUCKDB_FILE = DATA_DIR / "civion.duckdb"

SERIES_COLS = ["series_id", "period", "value", "vintage_at"]
META_COLS = ["series_id", "name", "unit", "freq", "geo_level", "geo_code", "okved", "source", "source_url",
             "license", "updated_at", "next_expected_at"]


def _now() -> pd.Timestamp:
    return pd.Timestamp(datetime.now().replace(microsecond=0))


def _atomic_parquet(df: pd.DataFrame, path) -> None:
    tmp = path.with_name(path.name + ".tmp")
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(tmp, index=False)
    back = pd.read_parquet(tmp)                     # проверка: файл читается и не потерял строки
    if len(back) != len(df):
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"{path.name}: после записи {len(back)} строк вместо {len(df)}")
    os.replace(tmp, path)


def latest(df: pd.DataFrame) -> pd.DataFrame:
    """Актуальный срез: по каждому (series_id, period) – самая поздняя версия."""
    if df.empty:
        return df
    return df.sort_values("vintage_at").drop_duplicates(["series_id", "period"], keep="last")


def load_source(name: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    s, m = BY_SOURCE / f"{name}.parquet", BY_SOURCE / f"{name}.meta.parquet"
    series = pd.read_parquet(s) if s.exists() else pd.DataFrame(columns=SERIES_COLS)
    meta = pd.read_parquet(m) if m.exists() else pd.DataFrame(columns=META_COLS)
    return series, meta


def ingest(name: str, df: pd.DataFrame, metas: list[SeriesMeta], lag_days: float | dict = 0,
           now: pd.Timestamp | None = None) -> dict:
    """Добавить результат parse() в хранилище источника. Новыми версиями считаются только новые или
    изменившиеся (period, value); если ничего не изменилось, файлы не трогаются."""
    now = now or _now()
    old, old_meta = load_source(name)
    cur = latest(old)
    if df.empty:                                    # источник ничего не отдал (например, пустая папка СберИндекса)
        return {"rows": len(cur), "series": int(cur["series_id"].nunique()), "new_rows": 0, "new_series": 0,
                "last_period": cur["period"].max() if len(cur) else None,
                "next_expected_median": old_meta["next_expected_at"].median() if len(old_meta) else None}
    new = df[["series_id", "period", "value"]].copy()
    new["period"] = pd.to_datetime(new["period"])
    new["value"] = new["value"].astype(float)
    m = new.merge(cur[["series_id", "period", "value"]], on=["series_id", "period"], how="left",
                  suffixes=("", "_old"))
    diff = m["value_old"].isna() | ((m["value"] - m["value_old"]).abs() > 1e-9 * m["value_old"].abs().clip(lower=1e-12))
    add = m.loc[diff, ["series_id", "period", "value"]].assign(vintage_at=now)
    merged = pd.concat([old[SERIES_COLS], add], ignore_index=True) if not add.empty else old[SERIES_COLS]

    # описание рядов: новое перекрывает старое, ряды, пропавшие из выгрузки, остаются
    changed_ids = set(add["series_id"])
    rows = {r["series_id"]: r for r in old_meta.to_dict("records")}
    for md in metas:
        r = asdict(md)
        prev = rows.get(md.series_id, {})
        r["updated_at"] = now if md.series_id in changed_ids or not prev else prev.get("updated_at", now)
        rows[md.series_id] = r
    for sid in changed_ids & set(rows):
        rows[sid]["updated_at"] = now
    cur_all = latest(merged)
    last = cur_all.groupby("series_id")["period"].max()
    for sid, r in rows.items():
        if sid in last.index:
            r["next_expected_at"] = next_expected(last[sid], r["freq"], resolve_lag(lag_days, r["freq"]))
    meta = pd.DataFrame(list(rows.values()))[META_COLS] if rows else pd.DataFrame(columns=META_COLS)
    meta["next_expected_at"] = pd.to_datetime(meta["next_expected_at"])
    meta["updated_at"] = pd.to_datetime(meta["updated_at"])

    static = [c for c in META_COLS if c not in ("updated_at", "next_expected_at")]
    same_meta = (not old_meta.empty and len(meta) == len(old_meta)
                 and meta[static].reset_index(drop=True).equals(old_meta[static].reset_index(drop=True)))
    if not add.empty:
        _atomic_parquet(merged, BY_SOURCE / f"{name}.parquet")
    if not add.empty or not same_meta:
        _atomic_parquet(meta, BY_SOURCE / f"{name}.meta.parquet")
    return {"rows": len(cur_all), "series": int(cur_all["series_id"].nunique()), "new_rows": len(add),
            "new_series": len(set(add["series_id"]) - set(cur["series_id"])),
            "last_period": cur_all["period"].max() if len(cur_all) else None,
            "next_expected_median": meta["next_expected_at"].median() if len(meta) else None}


# ------------------------------------------------------------------ статус скачивания

def read_status(name: str) -> dict:
    f = STATUS_DIR / f"{name}.json"
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except (OSError, ValueError):
        return {}


def write_status(name: str, **fields) -> dict:
    """Обновить статус источника (поля, которых нет в fields, сохраняются)."""
    STATUS_DIR.mkdir(parents=True, exist_ok=True)
    st = {**read_status(name), **fields}
    tmp = STATUS_DIR / f"{name}.json.tmp"
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, STATUS_DIR / f"{name}.json")
    return st


# ------------------------------------------------------------------ публикация

CARRY_TABLES = ("forecasts", "model_metrics", "scenarios", "macro_runs")      # таблицы этапа 3 (engine/macro/store.py)


def _carry_over_tables(con) -> None:
    """Файл DuckDB заменяется целиком – таблицы, которые пишут другие шаги (макропрогнозы), переносим из прежнего файла."""
    if not DUCKDB_FILE.exists():
        return
    try:
        con.execute(f"attach '{DUCKDB_FILE.as_posix()}' as old_db (read_only)")
        have = {r[0] for r in con.execute("select table_name from duckdb_tables() where database_name = 'old_db'").fetchall()}
        for t in CARRY_TABLES:
            if t in have:
                con.execute(f"create table {t} as select * from old_db.{t}")
        con.execute("detach old_db")
    except duckdb.Error as e:                  # прежний файл не читается – таблицы пересоздаст шаг macro_forecast
        log.warning("duckdb_carry_over_failed  %s", e)


def _publish_duckdb(series: pd.DataFrame, meta: pd.DataFrame) -> None:
    tmp = DUCKDB_FILE.with_name(DUCKDB_FILE.name + ".tmp")
    tmp.unlink(missing_ok=True)
    con = duckdb.connect(str(tmp))
    try:
        con.register("_s", series)
        con.register("_m", meta)
        con.execute("create table series as select series_id, period, value, vintage_at from _s")
        con.execute("create table series_meta as select * from _m")
        con.execute("create view series_latest as select series_id, period, value, vintage_at from series "
                    "qualify row_number() over (partition by series_id, period order by vintage_at desc) = 1")
        n_s = con.execute("select count(*) from series").fetchone()[0]
        n_m = con.execute("select count(*) from series_meta").fetchone()[0]
        _carry_over_tables(con)
    finally:
        con.close()
    if n_s != len(series) or n_m != len(meta):
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"DuckDB: записано {n_s}/{n_m} строк вместо {len(series)}/{len(meta)}")
    for attempt in range(20):
        try:
            os.replace(tmp, DUCKDB_FILE)
            return
        except PermissionError:           # файл читает приложение – ждём
            time.sleep(0.5)
    tmp.unlink(missing_ok=True)
    raise RuntimeError(f"не удалось заменить {DUCKDB_FILE.name}: файл занят")


# ------------------------------------------------------------------ разовые исправления данных

CORRECTIONS_APPLIED = SERIES_DIR / "corrections_applied.json"


def apply_corrections(corrections: list[dict] | None = None) -> list[str]:
    """Разовые исправления ошибок разбора (configs/sources.yaml, раздел corrections). Ошибка разбора – не пересмотр данных
    источником: версии, загруженные до bad_before, у перечисленных рядов удаляются, а исправленное значение
    (первая версия с vintage_at >= bad_before) получает vintage_at самой ранней удалённой версии того же периода – это те
    же наблюдения, известные с тех же дат, только разобранные верно, поэтому для бэктеста они «известны» исторически.
    Период, которого нет в исправленной загрузке, удаляется (его значение – результат того же сбоя разбора).
    Каждое исправление применяется один раз (id записывается в corrections_applied.json); файл источника
    переписывается атомарно. Возвращает id применённых исправлений."""
    if corrections is None:
        from engine.sources import registry
        corrections = registry.load().get("corrections") or []
    done = json.loads(CORRECTIONS_APPLIED.read_text(encoding="utf-8")) if CORRECTIONS_APPLIED.exists() else []
    applied = []
    for c in corrections:
        if c["id"] in done:
            continue
        series_df, meta = load_source(c["source"])
        if series_df.empty:
            continue
        before = pd.Timestamp(c["bad_before"])
        sel = series_df["series_id"].isin(c["series"])
        bad = series_df[sel & (series_df["vintage_at"] < before)]
        good = series_df[sel & (series_df["vintage_at"] >= before)]
        first_bad = bad.groupby(["series_id", "period"])["vintage_at"].min().rename("first_bad")
        fixed = (good.sort_values("vintage_at").drop_duplicates(["series_id", "period"], keep="first")
                 .join(first_bad, on=["series_id", "period"]))
        fixed["vintage_at"] = fixed["first_bad"].fillna(fixed["vintage_at"])
        fixed = fixed.drop(columns="first_bad")
        rest = series_df[sel & (series_df["vintage_at"] >= before)].drop(fixed.index)     # более поздние пересмотры остаются
        out = pd.concat([series_df[~sel], fixed, rest], ignore_index=True)[SERIES_COLS]
        _atomic_parquet(out, BY_SOURCE / f"{c['source']}.parquet")
        log.warning("data_corrected  %s: удалено версий %d, исправлено периодов %d", c["id"], len(bad), len(fixed))
        applied.append(c["id"])
        done.append(c["id"])
    if applied:
        CORRECTIONS_APPLIED.write_text(json.dumps(done, ensure_ascii=False), encoding="utf-8")
    return applied


def publish(cfg: dict | None = None, today=None, force: bool = False) -> dict:
    """Собрать ряды всех источников, проверить качество, опубликовать (parquet + DuckDB).
    Возвращает отчёт; при отказе (RuntimeError) прошлые файлы остаются."""
    cfg = cfg or {}
    apply_corrections(cfg.get("corrections"))
    series_parts, meta_parts = [], []
    for f in sorted(BY_SOURCE.glob("*.parquet")):
        if f.name.endswith(".meta.parquet"):
            continue
        s, m = load_source(f.stem)
        if not s.empty:
            series_parts.append(s)
            meta_parts.append(m)
    if not series_parts:
        raise RuntimeError("нет данных ни одного источника (data/series/by_source пуст)")
    series = pd.concat(series_parts, ignore_index=True)
    meta = pd.concat(meta_parts, ignore_index=True).drop_duplicates("series_id", keep="last")
    meta = meta[meta["series_id"].isin(series["series_id"].unique())].reset_index(drop=True)

    lat = latest(series)
    problems = quality.check(lat, dict(zip(meta["series_id"], meta["freq"], strict=False)), cfg.get("quality"),
                             today, source_of=dict(zip(meta["series_id"], meta["source"], strict=False)))
    bad = set(problems)
    good_series = series[~series["series_id"].isin(bad)].reset_index(drop=True)
    good_meta = meta[~meta["series_id"].isin(bad)].reset_index(drop=True)

    prev_n = len(pd.read_parquet(META_PARQUET, columns=["series_id"])) if META_PARQUET.exists() else 0
    share = cfg.get("quality", {}).get("min_publish_share", 0.5)
    if prev_n and len(good_meta) < prev_n * share and not force:
        raise RuntimeError(f"публикация отменена: рядов стало {len(good_meta)} против {prev_n} в прошлой "
                           f"публикации (порог {share:.0%}); прошлые данные оставлены")
    if good_meta.empty:
        raise RuntimeError("после проверок качества не осталось ни одного ряда; прошлые данные оставлены")

    _atomic_parquet(good_series[SERIES_COLS], SERIES_PARQUET)
    _atomic_parquet(good_meta[META_COLS], META_PARQUET)
    _publish_duckdb(good_series[SERIES_COLS], good_meta[META_COLS])
    by_source = good_meta.groupby("source")["series_id"].nunique().to_dict()
    report = {"published_at": str(_now()), "rows": len(good_series), "series": len(good_meta),
              "series_by_source": by_source, "excluded": {k: v for k, v in sorted(problems.items())}}
    REPORT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    log.info("series_published  рядов %d, наблюдений %d, исключено по качеству %d", len(good_meta), len(good_series),
             len(bad))
    return report
