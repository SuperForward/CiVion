"""Общее ядро: прогнозы набора моделей из нескольких дат origin одним параллельным проходом.

predict(t, models, panels, cov, horizon) -> (DataFrame[model, origin, entity, h, yhat], отчёт об ошибках)
panels – {origin: панель (entity, date, value) в единицах цели, история до origin включительно}.
Единицы цели: модель видит ряд в шкале transform, прогноз возвращается в единицах цели (panel.forward / inverse).
Параллельно – по (origin, регион) для local-моделей и по origin для global.
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict

import numpy as np
import pandas as pd
from joblib import Parallel, delayed

from engine.config import n_jobs as budget_jobs
from engine.macro import panel as P
from engine.macro.models import MODELS, unavailable
from engine.macro.registry import Target

log = logging.getLogger("macro")


def _local_job(name: str, params: dict, transform: str, origin, entity: str, base: pd.Series, horizon: int):
    try:
        m = MODELS[name]
        if m.scale == "base":
            fc = np.asarray(m.fn(base, horizon, params), float)
        else:
            y = P.forward(base, transform).dropna()
            fc = P.inverse(base, np.asarray(m.fn(y, horizon, params), float), transform)
        if len(fc) != horizon or not np.isfinite(fc).all():
            return name, origin, entity, None, "нечисловой прогноз"
        return name, origin, entity, fc, ""
    except Exception as e:                       # noqa: BLE001  сбой одной модели не роняет расчёт
        return name, origin, entity, None, f"{type(e).__name__}: {str(e)[:120]}"


def _panel_forward(panel: pd.DataFrame, transform: str) -> pd.DataFrame:
    if transform == "level":
        return panel
    parts = []
    for e, g in panel.groupby("entity"):
        y = P.forward(g.set_index("date")["value"], transform).dropna()
        parts.append(pd.DataFrame({"entity": e, "date": y.index, "value": y.to_numpy()}))
    return pd.concat(parts, ignore_index=True)


def _global_job(name: str, params: dict, transform: str, origin, panel: pd.DataFrame, cov, horizon: int):
    try:
        m = MODELS[name]
        pm = _panel_forward(panel, transform)
        out = m.fn(pm, horizon, {"params": params, "cov": cov})
        rows = []
        for e, g in out.groupby("entity"):
            base = panel[panel["entity"] == e].set_index("date")["value"].sort_index()
            g = g.sort_values("h")
            if len(g) != horizon or len(base) == 0:
                continue
            fc = P.inverse(base, g["yhat"].to_numpy(float), transform)
            rows.append(pd.DataFrame({"entity": e, "h": g["h"].to_numpy(), "yhat": fc}))
        if not rows:
            return name, origin, None, "пустой прогноз"
        res = pd.concat(rows, ignore_index=True)
        res = res[np.isfinite(res["yhat"])]
        return name, origin, res, ""
    except Exception as e:                       # noqa: BLE001
        return name, origin, None, f"{type(e).__name__}: {str(e)[:120]}"


def predict(t: Target, models: list[str], panels: dict, cov: pd.DataFrame | None, horizon: int,
            params: dict, n_jobs: int = -1) -> tuple[pd.DataFrame, dict]:
    """Прогнозы models для каждого origin из panels. Возвращает (таблица, отчёт).
    Отчёт: {"skipped": {модель: причина}, "failed": {модель: [число сбоев, пример причины]}, "seconds": {модель: с}}."""
    n_jobs = budget_jobs(n_jobs)
    skipped, run = {}, []
    for name in models:
        why = unavailable(name)
        if why:
            skipped[name] = why
        else:
            run.append(name)
    frames, fails, secs = [], defaultdict(lambda: [0, ""]), {}
    for name in run:
        t0 = time.perf_counter()
        m = MODELS[name]
        pr = params.get(name, {})
        if m.kind == "local":
            jobs = []
            for origin, panel in panels.items():
                for e, g in panel.groupby("entity"):
                    base = P.regular(g.set_index("date")["value"].sort_index(), t.max_gap, t.fill)
                    base = base.asfreq("MS") if len(base) else base
                    if len(base) >= t.min_train and base.index[-1] == origin:
                        jobs.append(delayed(_local_job)(name, pr, t.transform, origin, e, base, horizon))
            res = Parallel(n_jobs=n_jobs, batch_size="auto")(jobs) if jobs else []
            rows = []
            for _, origin, e, fc, why in res:
                if fc is None:
                    fails[name][0] += 1
                    fails[name][1] = fails[name][1] or why
                else:
                    rows.append(pd.DataFrame({"origin": origin, "entity": e, "h": np.arange(1, horizon + 1), "yhat": fc}))
            df = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=["origin", "entity", "h", "yhat"])
        else:
            sel = t.covariates if m.needs == "panel" else None
            jobs = []
            for origin, panel in panels.items():
                c = None
                if cov is not None and len(cov):
                    c = cov.loc[:origin]
                    if sel is not None:
                        c = c[[x for x in sel if x in c.columns]]
                hist = _filled(panel, t)
                hist = hist[hist["entity"].isin(_long_enough(hist, t.min_train))]
                if hist.empty:
                    continue
                jobs.append(delayed(_global_job)(name, pr, t.transform, origin, hist, c, horizon))
            res = Parallel(n_jobs=min(n_jobs, max(1, len(jobs))))(jobs) if jobs else []
            rows = []
            for _, origin, out, why in res:
                if out is None:
                    fails[name][0] += 1
                    fails[name][1] = fails[name][1] or why
                else:
                    rows.append(out.assign(origin=origin))
            df = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=["origin", "entity", "h", "yhat"])
        secs[name] = round(time.perf_counter() - t0, 1)
        frames.append(df.assign(model=name))
        log.info("macro_model  %s %s: прогнозов %d, сбоев %d, %.1f с", t.id, name, len(df), fails[name][0], secs[name])
    out = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["model", "origin", "entity", "h", "yhat"])
    return out[["model", "origin", "entity", "h", "yhat"]], {"skipped": skipped, "failed": dict(fails), "seconds": secs}


def _filled(panel: pd.DataFrame, t: Target) -> pd.DataFrame:
    """Панель с заполненными короткими дырами (panel.regular) – вход глобальных моделей."""
    if panel.empty:
        return panel
    parts = []
    for e, g in panel.groupby("entity"):
        y = P.regular(g.set_index("date")["value"].sort_index(), t.max_gap, t.fill)
        parts.append(pd.DataFrame({"entity": e, "date": y.index, "value": y.to_numpy()}))
    return pd.concat(parts, ignore_index=True)


def _long_enough(panel: pd.DataFrame, min_train: int) -> list[str]:
    n = panel.groupby("entity")["date"].nunique()
    return list(n[n >= min_train].index)
