"""Чтение макропрогнозов для API: цели, прогноз с историей и метриками, сценарии. Только чтение из DuckDB."""

from __future__ import annotations

import math

import pandas as pd

from engine.macro import panel as P
from engine.macro import registry as R

connect = P.connect


class NotFound(LookupError):
    """Нет такой цели / региона."""


def _num(x):
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return x
    return None if math.isnan(v) or math.isinf(v) else v


def _day(x) -> str | None:
    return None if x is None or pd.isna(x) else pd.Timestamp(x).strftime("%Y-%m-%d")


def _target(tid: str) -> tuple[dict, R.Target]:
    cfg, ts = R.load()
    for t in ts:
        if t.id == tid:
            return cfg, t
    raise NotFound(f"нет цели {tid}")


def _tables(con) -> set[str]:
    return {r[0] for r in con.execute("select table_name from duckdb_tables()").fetchall()}


def _glob(patterns: list[str]) -> str:
    return " or ".join(f"s.series_id glob '{p}'" for p in patterns)


def _freshness(con, t: R.Target, now: pd.Timestamp) -> dict:
    if not t.series or not t.enabled:
        return {}
    r = con.execute(
        f"select max(s.period), max(s.vintage_at), min(m.next_expected_at), count(distinct m.geo_code) "
        f"from series s join series_meta m using (series_id) where m.geo_level = ? and ({_glob(t.series)})",
        [t.level]).fetchone()
    last, upd, nxt, n = r
    out = {"last_period": _day(last), "updated_at": _day(upd), "entities": int(n or 0)}
    if last is not None:
        # данные «свежие», пока не просрочена ожидаемая дата следующего выпуска (+ неделя запаса)
        late = pd.Timestamp(nxt) + pd.Timedelta(days=7) < now if nxt is not None and not pd.isna(nxt) else None
        out["next_expected_at"] = _day(nxt)
        out["freshness"] = "нет данных" if late is None else ("просрочено" if late else "актуально")
        out["age_days"] = int((now - pd.Timestamp(last)).days)
    else:
        out["freshness"] = "нет данных"
    return out


def targets(con=None, now: pd.Timestamp | None = None) -> dict:
    """Список целей: название, уровень, последний период данных, свежесть; для выключенных – причина."""
    own = con is None
    con = con or connect()
    now = now or pd.Timestamp.now()
    try:
        cfg, ts = R.load()
        have = _tables(con)
        fc_ids, sc_ids = set(), set()
        if "forecasts" in have:
            fc_ids = {r[0] for r in con.execute("select distinct target_id from forecasts").fetchall()}
        if "scenarios" in have:
            sc_ids = {r[0] for r in con.execute("select distinct target_id from scenarios").fetchall()}
        items = []
        for t in ts:
            d = {"id": t.id, "name": t.name, "level": t.level, "freq": t.freq, "kind": t.kind, "unit": t.unit,
                 "source": t.source, "enabled": t.enabled, "horizons": t.horizons, "models": t.models}
            if t.enabled:
                d.update(_freshness(con, t, now))
                d["has_forecast"] = t.id in fc_ids
                d["has_scenarios"] = t.id in sc_ids
            else:
                d["reason"] = " ".join(t.reason.split())
            items.append(d)
        return {"items": items, "n_enabled": sum(i["enabled"] for i in items), "n_disabled": sum(not i["enabled"] for i in items)}
    finally:
        if own:
            con.close()


def _entity_names(t: R.Target) -> dict[str, str]:
    return P.region_names() if t.level == "region" else {"RU": "Россия"}


def forecast(target_id: str, entity: str | None = None, con=None) -> dict:
    """История ряда, прогноз (P10 / P50 / P90 всех моделей, основной – mean_all), метрики моделей, источник и дата обновления."""
    cfg, t = _target(target_id)
    if t.kind == "scenario":
        raise NotFound(f"{target_id} – сценарная цель: см. /api/macro/scenarios/{target_id}")
    if not t.enabled:
        return {"id": t.id, "name": t.name, "enabled": False, "reason": " ".join(t.reason.split()),
                "history": [], "forecast": [], "metrics": []}
    own = con is None
    con = con or connect()
    try:
        names = _entity_names(t)
        if entity is None:
            if t.level == "country":
                entity = "RU"
            else:
                raise NotFound("укажите ?entity=<код региона>")
        td = P.load_target(t, con, entity=entity) if _has_entity(con, t, entity) else None
        if td is None:
            raise NotFound(f"нет данных по {entity} для {t.id}")
        pan = td.panel()
        hist = [{"period": _day(d), "value": _num(v)} for d, v in zip(pan["date"], pan["value"], strict=True)]
        have = _tables(con)
        fc = pd.DataFrame()
        mt = pd.DataFrame()
        if "forecasts" in have:
            fc = con.execute("select * from forecasts where target_id = ? and entity = ? order by model, horizon", [t.id, entity]).df()
        if "model_metrics" in have:
            mt = con.execute("select * from model_metrics where target_id = ? order by model, horizon", [t.id]).df()
        models: dict[str, list] = {}
        for r in fc.itertuples():
            models.setdefault(r.model, []).append({"horizon": int(r.horizon), "period": _day(r.period), "p10": _num(r.p10),
                                                   "p50": _num(r.p50), "p90": _num(r.p90)})
        main = models.get("mean_all", [])
        metrics = [{k: (_num(v) if k not in ("target_id", "model", "window", "cal_window", "run_id") else v)
                    for k, v in row.items()} for row in mt.to_dict("records")]
        return {
            "id": t.id, "name": t.name, "enabled": True, "level": t.level, "entity": entity, "entity_name": names.get(entity, entity),
            "unit": t.unit, "transform": t.transform, "source": t.source,
            "data_updated_at": _day(td.updated_at), "last_period": hist[-1]["period"] if hist else None,
            "forecast_origin": _day(fc["origin"].max()) if len(fc) else None,
            "run_id": fc["run_id"].iloc[0] if len(fc) else None,
            "history": hist, "forecast": main, "models": models, "metrics": metrics,
            "note": "Интервал P10–P90 – конформный, по остаткам бэктеста; основной прогноз – среднее всех моделей (mean_all).",
        }
    finally:
        if own:
            con.close()


def _has_entity(con, t: R.Target, entity: str) -> bool:
    r = con.execute(f"select count(*) from series s join series_meta m using (series_id) where m.geo_level = ? and m.geo_code = ? "
                    f"and ({_glob(t.series)})", [t.level, entity]).fetchone()
    return bool(r and r[0])


def scenarios(target_id: str, con=None) -> dict:
    """Сценарии низкий / базовый / высокий на 1–12 месяцев; явно помечены как сценарии, а не прогноз."""
    cfg, t = _target(target_id)
    if t.kind != "scenario":
        raise NotFound(f"{target_id} – не сценарная цель (сценарии есть у key_rate, usd, cny, eur, brent)")
    own = con is None
    con = con or connect()
    try:
        if "scenarios" not in _tables(con):
            raise NotFound("сценарии ещё не рассчитаны")
        df = con.execute("select * from scenarios where target_id = ? order by scenario, period", [t.id]).df()
        if df.empty:
            raise NotFound("сценарии ещё не рассчитаны")
        last = con.execute(
            f"select s.period, s.value from series s join series_meta m using (series_id) where ({_glob(t.series)}) "
            f"order by s.period desc limit 1").fetchone()
        out = {}
        for name, g in df.groupby("scenario"):
            out[name] = {"method": g["method"].iloc[0], "points": [{"period": _day(p), "value": _num(v)} for p, v in zip(g["period"], g["value"], strict=True)]}
        return {"id": t.id, "name": t.name, "unit": t.unit, "source": t.source,
                "label": "Сценарии, а не прогноз: показывают диапазон возможного, а не наиболее вероятное значение.",
                "last_value": _num(last[1] * t.scale) if last else None, "last_date": _day(last[0]) if last else None,
                "run_id": df["run_id"].iloc[0], "scenarios": out}
    finally:
        if own:
            con.close()


def entity_list(target_id: str, con=None) -> list[dict]:
    cfg, t = _target(target_id)
    own = con is None
    con = con or connect()
    try:
        rows = con.execute(f"select distinct m.geo_code from series s join series_meta m using (series_id) "
                           f"where m.geo_level = ? and ({_glob(t.series)}) order by 1", [t.level]).fetchall()
        names = _entity_names(t)
        return [{"entity": r[0], "name": names.get(r[0], r[0])} for r in rows]
    finally:
        if own:
            con.close()

