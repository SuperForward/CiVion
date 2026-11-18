"""Прогноз выручки (и валовой маржи) бизнеса на 1–12 месяцев с интервалом P10 / P50 / P90.

Метод зависит от длины истории n (полных месяцев):
  n >= 24   ансамбль: среднее seasonal_naive_drift, ETS и Theta (модели engine.macro.models); их тренд уже содержит
            прошлую инфляцию, поэтому ИПЦ поверх не накладывается;
  3..23     уровень = средняя десезонализированная выручка последних min(n, 6) мес. × сезонный профиль ниши
            seasonal_profile(okved, city_id) × накопленный рост цен по прогнозу ИПЦ региона (если он есть в DuckDB);
  < 3       прогноза нет – честное сообщение «нужно хотя бы 3 месяца».
Интервал:
  n >= 12   эмпирический: скользящий бэктест этого же метода на собственной истории; берутся квантили 10 и 90 стандартизованных
            ошибок z = ln(факт / прогноз) / sqrt(h), интервал на горизонте h: p50 · exp(q · sqrt(h)). При n < 24 интервал
            дополнительно расширяется в short_history_widen раз (истории мало, оценка квантилей шумная);
  n < 12    правило: σ = rule_sigma_short при n = 3, линейно до rule_sigma_min при n = 12, затем σ(h) = σ · sqrt(h),
            не больше rule_sigma_cap; P10/P90 = p50 · exp(∓1,2816 · σ(h)).
В ответе всегда указаны метод, длина истории и способ построения интервала.
"""

from __future__ import annotations

import logging
import warnings
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache

import numpy as np
import pandas as pd
import yaml

from engine.business.seasonality import SeasonalProfile, seasonal_profile
from engine.config import CONFIGS_DIR

log = logging.getLogger("business.forecast")
Z90 = 1.2815515655446004
MIN_HISTORY = 3
ENSEMBLE_MIN = 24


@lru_cache(maxsize=1)
def config() -> dict:
    with open(CONFIGS_DIR / "sensitivity.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


@dataclass
class Forecast:
    metric: str
    periods: list[date]
    p10: np.ndarray
    p50: np.ndarray
    p90: np.ndarray
    method: str
    history_months: int
    interval_method: str                       # backtest | rule
    seasonality_source: str | None = None
    cpi_adjusted: bool = False
    backtest_errors: int = 0
    notes: list[str] = field(default_factory=list)
    seasonality: dict | None = None            # профиль ниши: 12 коэффициентов, пики, источники, уверенность

    def to_dict(self) -> dict:
        return {"metric": self.metric, "method": self.method, "history_months": self.history_months,
                "interval_method": self.interval_method, "seasonality_source": self.seasonality_source,
                "cpi_adjusted": self.cpi_adjusted, "notes": self.notes, "seasonality": self.seasonality,
                "points": [{"period": p.isoformat(), "horizon": i + 1, "p10": round(float(a), 2),
                            "p50": round(float(b), 2), "p90": round(float(c), 2)}
                           for i, (p, a, b, c) in enumerate(zip(self.periods, self.p10, self.p50, self.p90, strict=True))]}


class NotEnoughHistory(ValueError):
    pass


# ---------------------------------------------------------------- точечные прогнозы

def _ensemble(y: pd.Series, h: int) -> tuple[np.ndarray, list[str]]:
    from engine.macro import models as M
    members = {"seasonal_naive_drift": M._snaive_drift, "ets": M._ets, "theta": M._theta}
    outs, used = [], []
    for name, fn in members.items():
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                f = np.asarray(fn(y, h, {}), float)
            if f.shape == (h,) and np.isfinite(f).all():
                outs.append(f)
                used.append(name)
        except Exception as e:      # noqa: BLE001  член ансамбля не сошёлся – берём остальных
            log.info("ensemble_member_failed  %s: %s", name, e)
    if len(outs) < 2:
        raise RuntimeError("ансамбль: сошлось меньше двух моделей")
    return np.mean(outs, axis=0), used


def _level(y: pd.Series, h: int, prof: SeasonalProfile, cpi_ratio: np.ndarray | None) -> np.ndarray:
    k = min(len(y), 6)
    tail = y.iloc[-k:]
    f_tail = np.array([prof.factor(ts.month) for ts in tail.index])
    level = float(np.mean(tail.to_numpy() / f_tail))
    months = [(y.index[-1] + pd.DateOffset(months=i)).month for i in range(1, h + 1)]
    out = level * np.array([prof.factor(m) for m in months])
    if cpi_ratio is not None:
        out = out * cpi_ratio[:h]
    return out


def _point(y: pd.Series, h: int, prof: SeasonalProfile, cpi_ratio: np.ndarray | None) -> tuple[np.ndarray, str, list[str]]:
    n = len(y)
    if n >= ENSEMBLE_MIN:
        try:
            f, used = _ensemble(y, h)
            return np.maximum(f, 0.0), "ансамбль: " + " + ".join(used), []
        except RuntimeError as e:
            log.warning("ensemble_failed  %s – переход на уровень × сезонность", e)
    return np.maximum(_level(y, h, prof, cpi_ratio), 0.0), "уровень × сезонность ниши", []


# ---------------------------------------------------------------- интервалы

def rule_sigma(n: int, cfg: dict | None = None) -> float:
    """σ логарифма выручки на горизонте 1 мес. по длине истории (правило для n < 12)."""
    c = (cfg or config())["forecast"]
    if n >= 12:
        return c["rule_sigma_min"]
    t = (n - 3) / 9.0
    return c["rule_sigma_short"] + (c["rule_sigma_min"] - c["rule_sigma_short"]) * max(0.0, min(1.0, t))


def _backtest(y: pd.Series, prof: SeasonalProfile, cpi_ratio: np.ndarray | None, hmax: int = 12,
              max_origins: int = 10) -> np.ndarray:
    n = len(y)
    min_train = 15 if n >= ENSEMBLE_MIN else 3
    origins = list(range(min_train, n))
    if len(origins) > max_origins:
        idx = np.linspace(0, len(origins) - 1, max_origins).round().astype(int)
        origins = [origins[i] for i in sorted(set(idx))]
    z: list[float] = []
    for o in origins:
        h = min(hmax, n - o)
        train = y.iloc[:o]
        try:
            if n >= ENSEMBLE_MIN and o >= 15:
                f, _ = _ensemble(train, h)
            else:
                f = _level(train, h, prof, None)
        except Exception:       # noqa: BLE001
            continue
        act = y.iloc[o:o + h].to_numpy()
        for i in range(h):
            if f[i] > 0 and act[i] > 0:
                z.append(float(np.log(act[i] / f[i]) / np.sqrt(i + 1)))
    return np.asarray(z)


def _bands(p50: np.ndarray, n: int, z: np.ndarray, cfg: dict) -> tuple[np.ndarray, np.ndarray, str]:
    c = cfg["forecast"]
    h = np.sqrt(np.arange(1, len(p50) + 1))
    if n >= 12 and len(z) >= c["min_backtest_errors"]:
        q10 = min(float(np.quantile(z, 0.10)), -0.02)
        q90 = max(float(np.quantile(z, 0.90)), 0.02)
        w = c["short_history_widen"] if n < ENSEMBLE_MIN else 1.0
        return p50 * np.exp(q10 * w * h), p50 * np.exp(q90 * w * h), "backtest"
    s = np.minimum(rule_sigma(n, cfg) * h, c["rule_sigma_cap"])
    return p50 * np.exp(-Z90 * s), p50 * np.exp(Z90 * s), "rule"


# ---------------------------------------------------------------- основная функция

def _periods(last: pd.Timestamp, h: int) -> list[date]:
    return [(last + pd.DateOffset(months=i)).date() for i in range(1, h + 1)]


def cpi_ratio_from_mom(cpi_mom_pct: np.ndarray | None, h: int) -> np.ndarray | None:
    """Накопленный рост цен по месяцам: произведение (1 + ИПЦ_мес/100) по прогнозу (в процентах к пред. месяцу, 0,5 = +0,5%)."""
    if cpi_mom_pct is None or len(cpi_mom_pct) < h:
        return None
    return np.cumprod(1.0 + np.asarray(cpi_mom_pct[:h], float) / 100.0)


def forecast_series(y: pd.Series, *, metric: str = "revenue", okved: str | None = None, city_id: str | None = None,
                    horizon: int = 12, cpi_mom_pct: np.ndarray | None = None, cfg: dict | None = None) -> Forecast:
    """Прогноз месячного ряда y (индекс – начало месяцев, без пропусков, полные месяцы)."""
    cfg = cfg or config()
    y = y.astype(float)
    n = len(y)
    if n < MIN_HISTORY:
        raise NotEnoughHistory(f"Для прогноза нужно хотя бы {MIN_HISTORY} полных месяца данных, загружено {n}.")
    prof = seasonal_profile(okved, city_id, y if n >= 12 else None)
    cpi_ratio = cpi_ratio_from_mom(cpi_mom_pct, horizon)
    p50, method, notes = _point(y, horizon, prof, cpi_ratio)
    z = _backtest(y, prof, cpi_ratio, hmax=horizon)
    lo, hi, imethod = _bands(p50, n, z, cfg)
    fc = Forecast(metric=metric, periods=_periods(y.index[-1], horizon), p10=lo, p50=p50, p90=hi, method=method,
                  history_months=n, interval_method=imethod, backtest_errors=int(len(z)), notes=notes)
    fc.seasonality = {**{k: v for k, v in prof.to_dict().items() if k != "components"}, "flat": prof.is_flat,
                      "used_in_forecast": not method.startswith("ансамбль")}
    if method.startswith("ансамбль"):
        fc.notes.append("Тренд ансамбля взят из вашей истории (она уже содержит прошлую инфляцию), ИПЦ поверх не накладывался.")
    else:
        fc.seasonality_source = prof.source
        if prof.is_flat:
            fc.notes.append(f"Сезонность ниши: {prof.source} – профиль плоский, сезонные пики и провалы в прогноз не заложены.")
        if cpi_ratio is not None:
            fc.cpi_adjusted = True
            fc.notes.append("Рост цен учтён по прогнозу ИПЦ региона.")
        else:
            fc.notes.append("Прогноз ИПЦ региона недоступен – рост цен не учтён (выручка в текущих ценах).")
    if imethod == "rule":
        fc.notes.append(f"Интервал построен по правилу (история {n} мес. < 12, проверить прогноз на собственной истории нельзя): "
                        f"чем короче история, тем шире коридор.")
    else:
        fc.notes.append(f"Интервал построен по проверке прогноза на вашей истории ({len(z)} сравнений прогноза с фактом)"
                        + ("; расширен в 1,25 раза, так как истории меньше 24 месяцев." if n < ENSEMBLE_MIN else "."))
    if n < 12:
        fc.notes.append(f"Прогноз опирается всего на {n} мес. данных: ориентируйтесь на коридор P10–P90, а не на одну цифру.")
    return fc


def forecast_business(revenue: pd.Series, purchases: pd.Series | None = None, *, okved: str | None = None,
                      city_id: str | None = None, horizon: int = 12, cpi_mom_pct: np.ndarray | None = None) -> dict[str, Forecast]:
    """Выручка и (если есть закупки) валовая маржа = выручка × доля маржи за последние 6 мес., где есть оба ряда."""
    out = {"revenue": forecast_series(revenue, okved=okved, city_id=city_id, horizon=horizon, cpi_mom_pct=cpi_mom_pct)}
    if purchases is not None and len(purchases):
        both = pd.concat([revenue.rename("r"), purchases.rename("p")], axis=1, join="inner").dropna().iloc[-6:]
        if len(both) >= 2 and both["r"].sum() > 0:
            ratio = float(np.clip(1.0 - both["p"].sum() / both["r"].sum(), -1.0, 1.0))
            r = out["revenue"]
            m = Forecast(metric="gross_margin", periods=r.periods, p10=r.p10 * ratio, p50=r.p50 * ratio, p90=r.p90 * ratio,
                         method=r.method + " × доля маржи", history_months=len(both), interval_method=r.interval_method,
                         seasonality_source=r.seasonality_source, cpi_adjusted=r.cpi_adjusted, seasonality=r.seasonality,
                         notes=[f"Валовая маржа = выручка × {ratio * 100:.1f}% (доля маржи за последние {len(both)} мес.); "
                                "интервал унаследован от выручки."])
            if ratio < 0:
                m.p10, m.p90 = m.p90, m.p10
            out["gross_margin"] = m
    return out
