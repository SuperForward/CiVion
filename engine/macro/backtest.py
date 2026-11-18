"""Бэктест макромоделей: скользящий origin по каждой цели и горизонту.

Схема (без утечек): origin o – месяц последнего известного наблюдения. На o модель видит только панель
panel(origin=o) – периоды <= o и (если версий несколько) значения, известные к o + задержке публикации
(engine/macro/panel.py). Прогнозы строятся на 1…12 месяцев, факт – значение целевого месяца из актуальной панели
(пересмотренные значения: пока в хранилище нет разных версий, это единственный доступный факт).
Ковариаты (ставка, курс, Brent, ИПЦ) обрезаются по o.

Оценка – на общих точках (entity, origin, h): точка входит, только если её дали все модели набора, поэтому
MAE моделей сравнимы. Модель, которая дала прогноз меньше чем на половине точек, исключается из набора и
ансамбля (причина – в отчёте). Ансамбль mean_all – простое среднее прогнозов всех оставшихся членов.

Метрики по горизонту: MAE и WAPE (сумма |ошибок| / сумма |факта|, в единицах цели, по всем регионам); MASE – MAE модели
к MAE сезонного наивного на тех же точках (<1: лучше сезонного наивного); rel_prophet – MAE модели / MAE Prophet;
coverage80 – покрытие честного (rolling) конформного интервала 80% (intervals.py).
WAPE индексов вроде «100,3% к пред. месяцу» близок к нулю по построению (уровень ~100): для них смотрите MASE.
"""

from __future__ import annotations

import logging
import time

import numpy as np
import pandas as pd

from engine.macro import intervals as iv
from engine.macro import panel as P
from engine.macro.core import predict
from engine.macro.registry import Target

log = logging.getLogger("macro")
MEAN_ALL = "mean_all"
MIN_SHARE = 0.5          # модель, давшая меньше такой доли точек, исключается


def pick_origins(td: P.TargetData, t: Target) -> list[pd.Timestamp]:
    """Последние n_origins месяцев до последнего наблюдения (origin = L-1 … L-n_origins, шаг step),
    с историей не короче min_train."""
    p = td.panel()
    last = p["date"].max()
    first_ok = p.groupby("entity")["date"].min().median() + pd.DateOffset(months=t.min_train - 1)
    out = []
    o = last - pd.DateOffset(months=1)
    while len(out) < t.n_origins and o >= first_ok:
        out.append(o)
        o = o - pd.DateOffset(months=t.step)
    return sorted(out)


def _actuals(td: P.TargetData) -> pd.DataFrame:
    return td.panel().rename(columns={"value": "y"})[["entity", "date", "y"]]


def add_mean_all(points: pd.DataFrame, members: list[str]) -> pd.DataFrame:
    sub = points[points["model"].isin(members)]
    g = sub.groupby(["entity", "origin", "h", "date"], as_index=False).agg(y=("y", "first"), yhat=("yhat", "mean"))
    return pd.concat([points, g.assign(model=MEAN_ALL)[points.columns]], ignore_index=True)


def run(t: Target, td: P.TargetData, cov: pd.DataFrame | None, model_params: dict, n_jobs: int = -1) -> dict:
    """Бэктест одной цели. Возвращает {"points", "metrics", "report"}."""
    t0 = time.perf_counter()
    origins = pick_origins(td, t)
    if not origins:
        raise ValueError(f"{t.id}: данных не хватает ни на один origin (min_train={t.min_train})")
    panels = {o: td.panel(origin=o) for o in origins}
    params = {**model_params, **t.model_params}
    fc, rep = predict(t, t.models, panels, cov, 12, params, n_jobs)
    act = _actuals(td)
    fc = fc.assign(date=[o + pd.DateOffset(months=int(h)) for o, h in zip(fc["origin"], fc["h"], strict=True)])
    pts = fc.merge(act, on=["entity", "date"], how="inner")
    n_all = pts.groupby("model").size()
    n_ref = int(n_all.max()) if len(n_all) else 0
    dropped = {m: f"дал {n} из {n_ref} точек" for m, n in n_all.items() if n < MIN_SHARE * n_ref}
    members = [m for m in n_all.index if m not in dropped]
    pts = pts[pts["model"].isin(members)]
    # общие точки
    cnt = pts.groupby(["entity", "origin", "h"])["model"].transform("nunique")
    pts = pts[cnt == len(members)].reset_index(drop=True)
    pts = add_mean_all(pts[["model", "entity", "origin", "h", "date", "y", "yhat"]],
                       [m for m in members if m not in t.ensemble_exclude])
    pts.insert(0, "target_id", t.id)
    metrics = evaluate(t, pts)
    rep.update({"dropped": dropped, "members": members, "n_origins": len(origins),
                "origins": f"{origins[0]:%Y-%m}…{origins[-1]:%Y-%m}", "common_points": int(len(pts) / (len(members) + 1)),
                "n_vintage_days": td.n_vintage_days, "seconds_total": round(time.perf_counter() - t0, 1)})
    return {"points": pts, "metrics": metrics, "report": rep}


def evaluate(t: Target, pts: pd.DataFrame) -> pd.DataFrame:
    """Таблица метрик (по model × horizon из t.horizons)."""
    rows = []
    ref = {}
    for m in ("seasonal_naive", "prophet"):
        g = pts[pts["model"] == m]
        if len(g):
            ref[m] = g.assign(ae=(g["y"] - g["yhat"]).abs()).groupby("h")["ae"].mean()
    for model, g in pts.groupby("model"):
        cov = iv.rolling_coverage(g, t.interval, t.min_cal).set_index("h")
        cal = iv.calibrate(g, t.interval, t.min_cal)
        for h in t.horizons:
            gh = g[g["h"] == h]
            if gh.empty:
                continue
            err = (gh["y"] - gh["yhat"]).abs()
            mae = float(err.mean())
            c = cal.get(h, {})
            rows.append({
                "target_id": t.id, "model": model, "horizon": h, "mae": mae,
                "wape": float(err.sum() / gh["y"].abs().sum()),
                "mase": mae / ref["seasonal_naive"].get(h, np.nan) if "seasonal_naive" in ref else np.nan,
                "rel_prophet": mae / ref["prophet"].get(h, np.nan) if "prophet" in ref else np.nan,
                "coverage80": float(cov["coverage80"].get(h, np.nan)) if h in cov.index else np.nan,
                "n_eval_cov": int(cov["n_eval"].get(h, 0)) if h in cov.index else 0,
                "n_points": int(len(gh)),
                "window": f"origin {gh['origin'].min():%Y-%m}…{gh['origin'].max():%Y-%m}",
                "cal_window": c.get("window", ""), "q_lo": c.get("lo", np.nan), "q_hi": c.get("hi", np.nan),
            })
    return pd.DataFrame(rows)
