"""Прогноз вперёд из последнего месяца данных для каждой включённой цели: 1…12 месяцев, интервалы P10 / P50 / P90.

Члены ансамбля – модели, оставшиеся в бэктесте цели (reports/macro/backtest_points.parquet). Каждая модель считается
по полной истории; интервал – конформные смещения по остаткам бэктеста этой же модели и горизонта (intervals.calibrate).
mean_all – простое среднее прогнозов членов; его интервал калибруется по остаткам бэктеста mean_all.
Нойкаст (h = 0) – прогноз ИПЦ ещё не опубликованного месяца (nowcast.py).
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from engine.macro import intervals as iv
from engine.macro import panel as P
from engine.macro.backtest import MEAN_ALL
from engine.macro.core import predict
from engine.macro.registry import Target

log = logging.getLogger("macro")
STALE_MONTHS = 2          # регион, чей последний месяц отстаёт от общего больше, чем на столько, не прогнозируется


def forward(t: Target, td: P.TargetData, cov: pd.DataFrame | None, points: pd.DataFrame, model_params: dict,
            run_id: str, n_jobs: int = -1) -> tuple[pd.DataFrame, dict]:
    """Строки таблицы forecasts по цели и отчёт."""
    pts = points[(points["target_id"] == t.id) & (points["h"] >= 1)]
    members = [m for m in pts["model"].unique() if m != MEAN_ALL]
    if not members:
        raise ValueError(f"{t.id}: нет бэктеста – сначала macro_backtest")
    panel = td.panel()
    origin = panel["date"].max()
    last = panel.groupby("entity")["date"].max()
    fresh = last[last >= origin - pd.DateOffset(months=STALE_MONTHS)].index
    panel = panel[panel["entity"].isin(fresh)]
    fc, rep = predict(t, members, {origin: panel}, cov, t.forecast_horizon, {**model_params, **t.model_params}, n_jobs)
    got = [m for m in members if m in set(fc["model"])]
    in_ens = [m for m in got if m not in t.ensemble_exclude]
    if in_ens:
        ens = fc[fc["model"].isin(in_ens)].groupby(["entity", "origin", "h"], as_index=False)["yhat"].mean().assign(model=MEAN_ALL)
        fc = pd.concat([fc, ens[fc.columns]], ignore_index=True)
    rows = []
    hs = list(range(1, t.forecast_horizon + 1))
    for model, g in fc.groupby("model"):
        cal = iv.fill_horizons(iv.calibrate(pts[pts["model"] == model], t.interval, t.min_cal), hs)
        if not cal:
            continue
        g = g[g["h"].isin(hs)]
        lo = g["h"].map(lambda h: cal[h]["lo"]).to_numpy()
        hi = g["h"].map(lambda h: cal[h]["hi"]).to_numpy()
        yhat = g["yhat"].to_numpy(float)
        if t.interval == "rel":
            p10, p90 = yhat * np.exp(lo), yhat * np.exp(hi)
        else:
            p10, p90 = yhat + lo, yhat + hi
        rows.append(pd.DataFrame({
            "target_id": t.id, "entity": g["entity"].to_numpy(), "model": model, "origin": g["origin"].to_numpy(),
            "horizon": g["h"].to_numpy(), "period": [o + pd.DateOffset(months=int(h)) for o, h in zip(g["origin"], g["h"], strict=True)],
            "p10": p10, "p50": yhat, "p90": p90, "run_id": run_id}))
    out = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()
    rep.update({"origin": f"{origin:%Y-%m}", "entities": int(panel["entity"].nunique()),
                "stale_entities": int(len(last) - len(fresh)), "members": got})
    return out, rep


def nowcast_rows(res: dict, points: pd.DataFrame, cfg: dict, run_id: str) -> pd.DataFrame:
    """Нойкаст текущего месяца: строки forecasts (h = 0) для nowcast_dfm и nowcast_bridge с конформными интервалами."""
    fwd = res.get("forward")
    pts = res.get("points")
    if fwd is None or pts is None or pts.empty:
        return pd.DataFrame()
    tid = cfg["nowcast"].get("target", "cpi_mom_ru")
    rows = []
    for model, key in (("nowcast_dfm", "yhat"), ("nowcast_bridge", "bridge")):
        cal = iv.calibrate(pts[pts["model"] == model].assign(h=0), "abs", cfg["defaults"].get("min_cal", 8)).get(0)
        if not cal:
            continue
        v = float(fwd[key])
        rows.append({"target_id": tid, "entity": "RU", "model": model, "origin": fwd["last_cpi"], "horizon": 0,
                     "period": fwd["period"], "p10": v + cal["lo"], "p50": v, "p90": v + cal["hi"], "run_id": run_id})
    return pd.DataFrame(rows)
