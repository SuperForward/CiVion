"""Модели макропрогноза и единый реестр MODELS.

Две формы модели:
  local  – fn(y, horizon, params) -> np.ndarray, y: месячный pd.Series без пропусков; по одному ряду за раз;
  global – fn(panel, horizon, ctx) -> DataFrame[entity, h, yhat], сразу вся панель (бустинг, VAR / BVAR, фундаментальные).
У local-модели есть scale: "base" – работает в единицах цели (базовые модели: сезонный наивный, дрейф),
"model" – в шкале transform цели (ETS, SARIMAX, Theta, Prophet), прогноз потом возвращается в единицы цели.

Готовые функции engine/forecast/models.py (naive, seasonal_naive, seasonal_naive_drift, prophet) используются как есть.
ИТОГОВЫЙ АНСАМБЛЬ mean_all – простое среднее всех доступных членов (без подобранных весов), см. backtest.py.
"""

from __future__ import annotations

import logging
import warnings
from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

from engine.forecast import models as base_models
from engine.macro import gbm, varblock

log = logging.getLogger("macro")


@dataclass
class Model:
    name: str
    kind: str                              # local | global
    fn: Callable
    scale: str = "model"                   # для local: base | model
    needs: str = ""                        # global: block (нац. блок ИПЦ/ставка/курс) | panel | contexts
    desc: str = ""


# --------------------------------------------------------------- локальные модели

def _snaive_drift(y: pd.Series, h: int, p: dict) -> np.ndarray:
    return base_models.seasonal_naive_drift(y, h, {"k": p.get("k", 3)})


def _seasonal_naive(y: pd.Series, h: int, p: dict) -> np.ndarray:
    out = base_models.seasonal_naive(y, h, p)
    if np.isnan(out).any():
        raise ValueError("seasonal_naive: в истории нет значения «год назад»")
    return out


def _ets(y: pd.Series, h: int, p: dict) -> np.ndarray:
    """ETS (statsmodels ETSModel): аддитивная ошибка, тренд нет / затухающий, сезонность нет / аддитивная
    (если истории >= seasonal_min_obs); выбор по AICc."""
    from statsmodels.tsa.exponential_smoothing.ets import ETSModel
    y = y.asfreq("MS")
    seas_opts = [None]
    if len(y) >= p.get("seasonal_min_obs", 36):
        seas_opts.append("add")
    best, best_aic = None, np.inf
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for trend, damped in ((None, False), ("add", True)):
            for seas in seas_opts:
                try:
                    res = ETSModel(y, error="add", trend=trend, damped_trend=damped, seasonal=seas,
                                   seasonal_periods=12 if seas else None).fit(disp=False, maxiter=100)
                except Exception:        # noqa: BLE001  не сошлось – пробуем следующую конфигурацию
                    continue
                if np.isfinite(res.aicc) and res.aicc < best_aic and np.isfinite(res.forecast(h)).all():
                    best, best_aic = res, res.aicc
    if best is None:
        raise RuntimeError("ets: ни одна конфигурация не сошлась")
    return np.asarray(best.forecast(h), float)


_SARIMAX_GRID = [  # ((p, d, q), (P, D, Q)); сезонные – только при достаточной истории
    ((1, 0, 0), (0, 0, 0)), ((1, 0, 1), (0, 0, 0)), ((0, 1, 1), (0, 0, 0)), ((1, 1, 1), (0, 0, 0)),
    ((1, 0, 0), (1, 0, 0)), ((1, 0, 1), (1, 0, 0)), ((0, 1, 1), (0, 1, 1)),
]


def _sarimax(y: pd.Series, h: int, p: dict) -> np.ndarray:
    """SARIMAX: автоподбор порядка по AIC на малой сетке (_SARIMAX_GRID)."""
    from statsmodels.tsa.statespace.sarimax import SARIMAX
    y = y.asfreq("MS")
    seasonal_ok = len(y) >= p.get("seasonal_min_obs", 36)
    best, best_aic = None, np.inf
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for order, sorder in _SARIMAX_GRID:
            if sorder != (0, 0, 0) and not seasonal_ok:
                continue
            try:
                res = SARIMAX(y, order=order, seasonal_order=sorder + (12,) if sorder != (0, 0, 0) else (0, 0, 0, 0),
                              trend="c" if order[1] == 0 and sorder[1] == 0 else None,
                              enforce_stationarity=False, enforce_invertibility=False).fit(disp=False, maxiter=60)
            except Exception:            # noqa: BLE001
                continue
            if np.isfinite(res.aic) and res.aic < best_aic:
                f = res.forecast(h)
                if np.isfinite(f).all():
                    best, best_aic = f, res.aic
    if best is None:
        raise RuntimeError("sarimax: ни одна конфигурация не сошлась")
    return np.asarray(best, float)


def _theta(y: pd.Series, h: int, p: dict) -> np.ndarray:
    from statsmodels.tsa.forecasting.theta import ThetaModel
    y = y.asfreq("MS")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        m = ThetaModel(y, period=12, deseasonalize=len(y) >= 24, method="additive" if (y <= 0).any() else "auto")
        return np.asarray(m.fit().forecast(h), float)


def _prophet(y: pd.Series, h: int, p: dict) -> np.ndarray:
    logging.getLogger("cmdstanpy").setLevel(logging.WARNING)
    logging.getLogger("prophet").setLevel(logging.WARNING)
    kw = {"uncertainty_samples": 0, **p}
    kw["yearly_seasonality"] = bool(len(y) >= 24)
    return base_models.prophet(y, h, kw)


# --------------------------------------------------------------- глобальные модели

def _gbm(panel: pd.DataFrame, h: int, ctx: dict) -> pd.DataFrame:
    return gbm.forecast_panel(panel, h, ctx.get("cov"), ctx.get("params", {}))


def _block_data(panel: pd.DataFrame, ctx: dict, with_brent: bool = False) -> tuple[pd.DataFrame, list[str]]:
    """Национальный блок: цель + ключевая ставка + курс USD (+ Brent), общий период без пропусков."""
    cov = ctx.get("cov")
    if cov is None or "key_rate" not in cov or "usd" not in cov:
        raise ValueError("нет ковариат key_rate / usd для блока VAR")
    y = panel.set_index("date")["value"].rename("target")
    cols = ["key_rate", "usd"] + (["brent"] if with_brent and "brent" in cov else [])
    d = pd.concat([y, cov[cols]], axis=1).loc[:y.index.max()].dropna()
    if len(d) < 36:
        raise ValueError(f"блок VAR: {len(d)} общих месяцев, нужно не меньше 36")
    return d, ["target"] + cols


def _var(panel: pd.DataFrame, h: int, ctx: dict) -> pd.DataFrame:
    d, _ = _block_data(panel, ctx)
    f = varblock.var_forecast(d.to_numpy(float), h, ctx.get("params", {}).get("max_lags", 3))
    return pd.DataFrame({"entity": panel["entity"].iloc[0], "h": range(1, h + 1), "yhat": f[:, 0]})


def _bvar(panel: pd.DataFrame, h: int, ctx: dict) -> pd.DataFrame:
    p = ctx.get("params", {})
    d, cols = _block_data(panel, ctx)
    rw = [c in p.get("rw_vars", []) for c in cols]
    f = varblock.bvar_forecast(d.to_numpy(float), h, lags=p.get("lags", 2), lam=p.get("lam", 0.2),
                               theta=p.get("theta", 0.5), decay=p.get("decay", 1.0), rw=rw)
    return pd.DataFrame({"entity": panel["entity"].iloc[0], "h": range(1, h + 1), "yhat": f[:, 0]})


def _foundation(backend: str):
    def fn(panel: pd.DataFrame, h: int, ctx: dict) -> pd.DataFrame:
        from engine.forecast import foundation
        W = panel.pivot(index="date", columns="entity", values="value").sort_index()
        ents = list(W.columns)
        q = foundation.predict(backend, [W[e].dropna().to_numpy(float) for e in ents], h)
        mid = q[..., len(foundation.QUANTILES) // 2]
        return pd.DataFrame([{"entity": e, "h": i + 1, "yhat": float(mid[k, i])}
                             for k, e in enumerate(ents) for i in range(h)])
    return fn


def unavailable(name: str) -> str | None:
    """Причина, по которой модель нельзя запустить (None – можно). Фундаментальные – по наличию весов."""
    if name in ("chronos", "timesfm"):
        from engine.forecast import foundation
        ok, why = foundation.available(name)
        return None if ok else why
    return None


MODELS: dict[str, Model] = {m.name: m for m in [
    Model("naive", "local", lambda y, h, p: base_models.naive(y, h, p), "base", desc="последнее значение"),
    Model("seasonal_naive", "local", _seasonal_naive, "base", desc="тот же месяц год назад"),
    Model("seasonal_naive_drift", "local", _snaive_drift, "base", desc="год назад × рост за последние 3 мес. к прошлому году"),
    Model("ets", "local", _ets, "model", desc="ETS (statsmodels), выбор по AICc"),
    Model("sarimax", "local", _sarimax, "model", desc="SARIMAX, автоподбор порядка по AIC на малой сетке"),
    Model("theta", "local", _theta, "model", desc="Theta (statsmodels)"),
    Model("prophet", "local", _prophet, "model", desc="Prophet (эталон)"),
    Model("gbm_global", "global", _gbm, needs="panel", desc="LightGBM по всем регионам сразу"),
    Model("var", "global", _var, needs="block", desc="VAR (statsmodels): цель, ставка, курс"),
    Model("bvar", "global", _bvar, needs="block", desc="BVAR, приор Миннесоты (numpy): цель, ставка, курс"),
    Model("chronos", "global", _foundation("chronos"), needs="contexts", desc="Chronos-Bolt (нужны веса)"),
    Model("timesfm", "global", _foundation("timesfm"), needs="contexts", desc="TimesFM 2.5 (нужны веса)"),
]}
