"""Нойкаст ИПЦ текущего (ещё не опубликованного) месяца: DynamicFactorMQ по недельным ценам Росстата, курсу и Brent.

Данные (всё месячное, с января 2022 г. – длиннее недельных цен нет):
  cpi  – ИПЦ м/м, п.п. (rosstat.cpi_mom.total − 100); у нойкастируемого месяца пропуск;
  wk   – недельные цены: по каждой неделе среднее log(индекс/100) по всем товарам (rosstat.cpi_week.*), за месяц –
         сумма по неделям, начавшимся в этом месяце, ×100; считаются только полные месяцы (есть все понедельники);
  usd  – прирост курса ЦБ, % к прошлому месяцу; brent – прирост цены Brent, %.
Модель: один общий фактор AR(1), остатки каждого ряда AR(1), данные стандартизованы; параметры – EM (statsmodels
DynamicFactorMQ). Оценка пропущенного cpi – сглаженное состояние на последний месяц (учитывает wk, usd и brent месяца).

Сравнивается с naive (последний известный м/м), seasonal_naive (тот же месяц год назад) и мостовой регрессией
cpi ~ wk (OLS, расширяющееся окно). Момент нойкаста – начало следующего месяца, когда известны все недели прошедшего
(в реальности последняя неделя публикуется на несколько дней позже – небольшая оптимистичность оценки).
Нойкаст выключается флагом nowcast.enabled в configs/metrics.yaml; если недельных данных меньше 36 месяцев –
пропускается с причиной в отчёте.
"""

from __future__ import annotations

import logging
import warnings

import numpy as np
import pandas as pd

from engine.macro import intervals as iv

log = logging.getLogger("macro")
NOWCAST_MODELS = ("naive", "seasonal_naive", "nowcast_bridge", "nowcast_dfm")


def weekly_monthly(con, pattern: str) -> pd.Series:
    """Сумма средних недельных лог-приростов цен за месяц, ×100; только месяцы, где есть все понедельники."""
    w = con.execute("select series_id, period, value from series_latest where series_id glob ?", [pattern]).df()
    if w.empty:
        return pd.Series(dtype=float)
    w = w[w["value"] > 50]
    w["lc"] = np.log(w["value"] / 100)
    wk = w.groupby("period")["lc"].agg(["mean", "count"])
    wk = wk[wk["count"] >= 0.3 * wk["count"].median()]
    m = wk["mean"].groupby(wk.index.to_period("M").to_timestamp()).agg(["sum", "size"])
    idx = m.index
    expected = [len(pd.date_range(d, d + pd.offsets.MonthEnd(0), freq="W-MON")) for d in idx]
    m = m[m["size"].to_numpy() == np.array(expected)]
    return (m["sum"] * 100).rename("wk")


def _dfm_nowcast(x: pd.DataFrame, factors: int, orders: int) -> float:
    """x: месячные данные, у последней строки cpi = NaN. Оценка cpi в этой строке."""
    from statsmodels.tsa.statespace.dynamic_factor_mq import DynamicFactorMQ
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = DynamicFactorMQ(x, factors=factors, factor_orders=orders, idiosyncratic_ar1=True,
                              standardize=True).fit(disp=False, maxiter=60)
    Z = np.asarray(res.model.ssm["design"])
    Z = Z[:, :, 0] if Z.ndim == 3 else Z
    s = Z @ res.smoothed_state[:, -1]
    k = list(x.columns).index("cpi")
    return float(s[k] * res.model._endog_std["cpi"] + res.model._endog_mean["cpi"])


def _bridge(x: pd.DataFrame) -> float:
    tr = x.iloc[:-1].dropna(subset=["cpi", "wk"])
    A = np.column_stack([np.ones(len(tr)), tr["wk"]])
    b = np.linalg.lstsq(A, tr["cpi"].to_numpy(), rcond=None)[0]
    return float(b[0] + b[1] * x["wk"].iloc[-1])


def build_data(con, cfg: dict, cov: pd.DataFrame) -> pd.DataFrame:
    nc = cfg["nowcast"]
    wk = weekly_monthly(con, nc["weekly_pattern"])
    cpi = cov["cpi_mom"] if "cpi_mom" in cov else pd.Series(dtype=float)
    cols = {"cpi": cpi, "wk": wk}
    for k in ("usd", "brent"):
        if k in cov:
            cols[k] = cov[k]
    d = pd.DataFrame(cols)
    d = d.loc[wk.index.min():wk.index.max()] if len(wk) else d.iloc[0:0]
    return d


def run(con, cfg: dict, cov: pd.DataFrame, run_forward: bool = True) -> dict:
    """Бэктест нойкаста и прогноз на текущий месяц. Возвращает {"points", "forward", "report"} либо {"report": {"skipped": ...}}."""
    nc = cfg.get("nowcast") or {}
    if not nc.get("enabled", False):
        return {"report": {"skipped": "нойкаст выключен флагом nowcast.enabled"}}
    d = build_data(con, cfg, cov)
    if len(d) < 36 or "wk" not in d:
        return {"report": {"skipped": f"недельных данных мало: {len(d)} полных месяцев (нужно >= 36)"}}
    known = d["cpi"].dropna()
    last_cpi = known.index.max()
    rows = []
    origins = [o for o in d.index if o <= last_cpi and o >= d.index[0] + pd.DateOffset(months=30)][-nc.get("n_origins", 24):]
    for o in origins:
        x = d.loc[:o].copy()
        y = x.loc[o, "cpi"]
        x.loc[o, "cpi"] = np.nan
        prev = known[known.index < o]
        sn = known.get(o - pd.DateOffset(months=12), np.nan)
        preds = {"naive": prev.iloc[-1], "seasonal_naive": sn, "nowcast_bridge": _bridge(x),
                 "nowcast_dfm": _dfm_nowcast(x.dropna(axis=1, how="all"), nc.get("factors", 1), nc.get("factor_orders", 1))}
        for m, v in preds.items():
            rows.append({"model": m, "entity": "RU", "origin": o, "h": 0, "date": o, "y": y, "yhat": v})
    pts = pd.DataFrame(rows).dropna(subset=["yhat"])
    cnt = pts.groupby(["origin"])["model"].transform("nunique")
    pts = pts[cnt == len(NOWCAST_MODELS)].reset_index(drop=True)
    pts.insert(0, "target_id", nc.get("target", "cpi_mom_ru"))
    fwd = None
    if run_forward:
        cur = d.index[d["cpi"].isna() & d["wk"].notna()]
        cur = [m for m in cur if m > last_cpi]
        if cur:
            o = cur[-1]
            x = d.loc[:o].copy()
            x.loc[o, "cpi"] = np.nan
            fwd = {"period": o, "yhat": _dfm_nowcast(x.dropna(axis=1, how="all"), nc.get("factors", 1), nc.get("factor_orders", 1)),
                   "bridge": _bridge(x), "last_cpi": last_cpi}
    return {"points": pts, "forward": fwd,
            "report": {"months": len(d), "range": f"{d.index[0]:%Y-%m}…{d.index[-1]:%Y-%m}", "origins": len(origins)}}


def evaluate(target_id: str, pts: pd.DataFrame, min_cal: int = 8) -> pd.DataFrame:
    rows = []
    ref = pts[pts["model"] == "seasonal_naive"]
    ref_mae = float((ref["y"] - ref["yhat"]).abs().mean()) if len(ref) else np.nan
    pro = None
    for model, g in pts.groupby("model"):
        err = (g["y"] - g["yhat"]).abs()
        cov = iv.rolling_coverage(g, "abs", min_cal)
        cal = iv.calibrate(g, "abs", min_cal).get(0, {})
        rows.append({"target_id": target_id, "model": model, "horizon": 0, "mae": float(err.mean()),
                     "wape": float(err.sum() / g["y"].abs().sum()), "mase": float(err.mean()) / ref_mae,
                     "rel_prophet": pro, "coverage80": float(cov["coverage80"].iloc[0]) if len(cov) else np.nan,
                     "n_eval_cov": int(cov["n_eval"].iloc[0]) if len(cov) else 0, "n_points": int(len(g)),
                     "window": f"origin {g['origin'].min():%Y-%m}…{g['origin'].max():%Y-%m}",
                     "cal_window": cal.get("window", ""), "q_lo": cal.get("lo", np.nan), "q_hi": cal.get("hi", np.nan)})
    return pd.DataFrame(rows)

