"""Расщеплённая конформная калибровка интервалов P10 / P50 / P90 по остаткам бэктеста.

Остаток точки: r = y - yhat (interval: abs) или log(y / yhat) (interval: rel; для положительных рядов –
интервал мультипликативный). Для каждого горизонта h берутся квантили остатков 10% и 90% с конечной
выборочной поправкой (порядковые статистики floor((n+1)*0.1) и ceil((n+1)*0.9)); P10 = P50 + q_lo,
P90 = P50 + q_hi (rel: P50 * exp(q)). Окно калибровки – все точки бэктеста данного горизонта (в метриках пишется
как «origin a…b, n=…»).

Честная проверка покрытия (rolling_coverage): для каждого origin o интервал строится только по точкам, чья
целевая дата <= o (то есть известным на o), и проверяется на прогнозах из o. Это не покрытие «на обучающих
остатках»: у него нет оптимизма калибровки на тех же точках, зато оно считается лишь с того origin, когда
накоплено min_cal остатков, – у дальних горизонтов первые origin отбрасываются.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

LEVELS = (0.1, 0.9)


def residual(y, yhat, kind: str) -> np.ndarray:
    y, yhat = np.asarray(y, float), np.asarray(yhat, float)
    if kind == "rel":
        with np.errstate(divide="ignore", invalid="ignore"):
            r = np.log(y / yhat)
        return np.where((y > 0) & (yhat > 0), r, np.nan)
    return y - yhat


def offsets(res: np.ndarray, min_cal: int, levels=LEVELS) -> tuple[float, float, int] | None:
    """(q_lo, q_hi, n) или None, если остатков меньше min_cal."""
    r = np.sort(np.asarray(res, float)[np.isfinite(res)])
    n = len(r)
    if n < max(min_cal, 2):
        return None
    k_lo = int(np.floor((n + 1) * levels[0]))
    k_hi = int(np.ceil((n + 1) * levels[1]))
    lo = r[max(k_lo, 1) - 1]
    hi = r[min(k_hi, n) - 1]
    return float(lo), float(hi), n


def apply(yhat, q_lo: float, q_hi: float, kind: str) -> tuple[np.ndarray, np.ndarray]:
    yhat = np.asarray(yhat, float)
    if kind == "rel":
        return yhat * np.exp(q_lo), yhat * np.exp(q_hi)
    return yhat + q_lo, yhat + q_hi


def calibrate(points: pd.DataFrame, kind: str, min_cal: int) -> dict[int, dict]:
    """Смещения интервала по горизонтам из всех точек бэктеста одной модели: {h: {lo, hi, n, window}}.
    Нет остатков для горизонта – берётся ближайший меньший (интервал не уже)."""
    out: dict[int, dict] = {}
    for h, g in points.groupby("h"):
        o = offsets(residual(g["y"], g["yhat"], kind), min_cal)
        if o is None:
            continue
        out[int(h)] = {"lo": o[0], "hi": o[1], "n": o[2],
                       "window": f"origin {g['origin'].min():%Y-%m}…{g['origin'].max():%Y-%m}, n={o[2]}"}
    return out


def fill_horizons(cal: dict[int, dict], horizons: list[int]) -> dict[int, dict]:
    """Пропуски горизонтов (нет остатков) заполняются соседним ближайшим меньшим, а ниже первого – ближайшим большим."""
    if not cal:
        return {}
    ks = sorted(cal)
    res = {}
    for h in horizons:
        lower = [k for k in ks if k <= h]
        src = cal[lower[-1]] if lower else cal[ks[0]]
        res[h] = dict(src, filled=h not in cal)
    return res


def rolling_coverage(points: pd.DataFrame, kind: str, min_cal: int, levels=LEVELS) -> pd.DataFrame:
    """Покрытие интервала 80% по горизонтам: {h: coverage, n_eval}. points – одна модель: entity, origin, h, date, y, yhat."""
    p = points.assign(r=residual(points["y"], points["yhat"], kind))
    p = p[np.isfinite(p["r"])]
    rows = []
    for h, g in p.groupby("h"):
        hit = n = 0
        for o in sorted(g["origin"].unique()):
            cal, test = g[g["date"] <= o], g[g["origin"] == o]
            off = offsets(cal["r"].to_numpy(), min_cal, levels)
            if off is None or test.empty:
                continue
            inside = (test["r"] >= off[0]) & (test["r"] <= off[1])
            hit += int(inside.sum())
            n += len(test)
        rows.append({"h": int(h), "coverage80": hit / n if n else np.nan, "n_eval": n})
    return pd.DataFrame(rows, columns=["h", "coverage80", "n_eval"])
