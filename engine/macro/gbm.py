"""Глобальный градиентный бустинг по панели регионов (LightGBM; CatBoost – backend: catboost).

Самостоятельный и простой вариант для макропанелей (идеи – из engine/forecast/global_model.py): одна модель на
все регионы и все горизонты (h – признак). Ряд предварительно приведён к шкале цели (level / log).

Цель: z = y[t+h] - base[t], где base[t] – среднее последних 12 месяцев (поэтому модель учит отклонение от
собственного уровня региона, а не сам уровень, и регионы разного размера сопоставимы).
Признаки в точке t (всё известно к t):
  лаги y[t], y[t-1], y[t-2], y[t-5], y[t-11] минус base[t]; среднее трёх последних минус base; СКО за 12 мес.;
  base[t] (уровень региона); месяц целевой даты (sin, cos, номер); горизонт h;
  национальные ковариаты на t: значение и разность к t-3 (ключевая ставка, курс, Brent, ИПЦ).
Обучающие примеры – только пары (t, h) с t + h <= origin: цель известна к дате прогноза.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _features(W: pd.DataFrame, cov: pd.DataFrame, lags: list[int]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """W – дата × регион (шкала цели). Возвращает (признаки по (t, регион), base по (t, регион))."""
    base = W.rolling(12, min_periods=12).mean()
    f = {}
    for k in lags:
        f[f"lag{k}"] = W.shift(k - 1) - base
    f["mean3"] = W.rolling(3, min_periods=3).mean() - base
    f["std12"] = W.rolling(12, min_periods=12).std()
    f["base"] = base
    long = pd.concat({k: v.stack(future_stack=True) for k, v in f.items()}, axis=1)
    long.index.names = ["date", "entity"]
    if cov is not None and len(cov.columns):
        c = cov.reindex(W.index)
        cf = pd.concat([c.add_prefix("cov_"), (c - c.shift(3)).add_prefix("dcov3_")], axis=1)
        long = long.join(cf, on="date")
    return long, base.stack(future_stack=True).rename("base").to_frame().rename_axis(["date", "entity"])


def _fit_predict(Xtr, ytr, Xte, params: dict) -> np.ndarray:
    backend = params.get("backend", "lightgbm")
    if backend == "catboost":
        from catboost import CatBoostRegressor
        m = CatBoostRegressor(iterations=params.get("n_estimators", 250), learning_rate=params.get("learning_rate", 0.05),
                              depth=params.get("depth", 5), loss_function="MAE", random_seed=params.get("random_state", 42),
                              verbose=False, thread_count=1)
        m.fit(Xtr, ytr)
        return m.predict(Xte)
    import lightgbm as lgb
    kw = {k: v for k, v in params.items() if k not in ("backend", "lags")}
    kw.setdefault("objective", "l1")                         # метрика – MAE
    m = lgb.LGBMRegressor(n_jobs=1, verbose=-1, **kw)
    m.fit(Xtr, ytr)
    return m.predict(Xte)


def forecast_panel(panel: pd.DataFrame, horizon: int, cov: pd.DataFrame | None, params: dict) -> pd.DataFrame:
    """panel: entity, date, value (шкала цели, история до origin включительно). Возвращает entity, h, yhat."""
    W = panel.pivot(index="date", columns="entity", values="value").sort_index()
    W = W.reindex(pd.date_range(W.index.min(), W.index.max(), freq="MS"))
    W.index.name = "date"
    origin = W.index[-1]
    lags = params.get("lags", [1, 2, 3, 6, 12])
    X, base = _features(W, cov, lags)
    X = X.join(base.rename(columns={"base": "_b"}))
    # цели: y[t+h] - base[t]
    rows = []
    for h in range(1, horizon + 1):
        tgt = W.shift(-h).stack(future_stack=True).rename("y_future")
        d = X.join(tgt)
        d["h"] = h
        d["target_date"] = d.index.get_level_values("date") + pd.DateOffset(months=h)
        rows.append(d)
    D = pd.concat(rows)
    mo = D["target_date"].dt.month.to_numpy()
    D["tm_sin"], D["tm_cos"], D["tm"] = np.sin(2 * np.pi * mo / 12), np.cos(2 * np.pi * mo / 12), mo
    feat = [c for c in D.columns if c not in ("y_future", "target_date", "_b")]
    D["z"] = D["y_future"] - D["_b"]
    train = D[D["z"].notna() & (D["target_date"] <= origin) & D["_b"].notna()]
    if len(train) < 100:
        raise ValueError(f"gbm_global: мало обучающих примеров ({len(train)})")
    test = D[(D.index.get_level_values("date") == origin) & D["_b"].notna()]
    if test.empty:
        raise ValueError("gbm_global: нет признаков на дату прогноза")
    pred = _fit_predict(train[feat], train["z"], test[feat], params)
    out = pd.DataFrame({"entity": test.index.get_level_values("entity"), "h": test["h"].to_numpy(),
                        "yhat": test["_b"].to_numpy() + pred})
    return out.reset_index(drop=True)
