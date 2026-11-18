"""Денежный поток: Монте-Карло на 12 месяцев (2 000 траекторий), вероятность кассового разрыва, веер остатка.

Модель одного месяца t траектории:
  выручка_t   = lognormal, подогнанная к P10 / P50 / P90 прогноза: μ = ln P50, σ = (ln P90 − ln P10) / (2 · 1,2816);
                шоки соседних месяцев связаны автокорреляцией rho_revenue (AR(1)), чтобы плохой месяц не «забывался» тут же;
  переменные  = доля закупок в выручке × выручка_t;
  постоянные  = средние за 3 последних мес. по статьям (аренда, ФОТ, энергия, логистика, налоги, прочее)
                × (1 + рост по сценарию: аренда / энергия / прочее – накопленный ИПЦ × передача, ФОТ – рост г/г × t/12 × передача)
                × lognormal-шум (σ = cost_noise);
  кредит      = проценты (сумма × ставка / 12; у плавающего кредита ставка = ставка + отклонение ключевой по сценарию)
                + погашение долга сумма / срок (если срок указан; иначе только проценты);
  остаток_t   = остаток_{t−1} + выручка_t − переменные − постоянные − кредит.
Сценарий (низкий / базовый / высокий ИПЦ, ФОТ и ставки) выбирается для каждой траектории случайно с весами из конфига.
Генератор случайных чисел с фиксированным зерном: тот же вход даёт тот же результат.
Разрыв – остаток < 0 в каком-либо месяце. Налоги учитываются, только если есть в истории расходов (выписка).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from engine.business.forecast import Z90, config
from engine.business.macro_ctx import SCN, MacroCtx

FIXED_KEYS = ("rent", "payroll", "energy", "logistics", "other", "taxes", "telecom")


@dataclass
class CashInputs:
    balance: float | None
    balance_at: str | None
    periods: list[str]                         # ISO-даты начала месяцев
    p10: np.ndarray
    p50: np.ndarray
    p90: np.ndarray
    variable_ratio: float                      # закупки / выручка
    fixed: dict[str, float]                    # статья -> ₽ в месяц
    credit: dict = field(default_factory=dict)  # amount, rate (доля годовых), floating, term_months
    notes: list[str] = field(default_factory=list)


def _credit_payment(credit: dict, key_pp: np.ndarray | None, scn_idx: np.ndarray, n: int) -> np.ndarray:
    """Платёж по кредиту по траекториям: (paths, n)."""
    amount = float(credit.get("amount") or 0)
    paths = len(scn_idx)
    if amount <= 0:
        return np.zeros((paths, n))
    rate = float(credit.get("rate") or 0)
    rate = rate / 100.0 if rate > 1.0 else rate          # допускаем ввод 18 вместо 0,18
    pay = np.full((paths, n), 0.0)
    if credit.get("floating") and key_pp is not None:
        r = rate + key_pp[scn_idx] / 100.0             # key_pp: (3, n) -> (paths, n)
    else:
        r = np.full((paths, n), rate)
    pay += amount * np.maximum(r, 0.0) / 12.0
    term = credit.get("term_months")
    if term:
        pay += amount / float(term)
    return pay


def simulate(inp: CashInputs, ctx: MacroCtx, *, seed: int, paths: int | None = None) -> dict:
    cfg = config()["cashflow"]
    n = min(cfg["horizon"], len(inp.p50))
    paths = paths or cfg["paths"]
    if inp.balance is None:
        return {"available": False, "reason": "Укажите остаток денег на счёте или загрузите выписку, чтобы посчитать денежный поток.",
                "notes": inp.notes}
    rng = np.random.default_rng(seed)
    w = np.array([cfg["scenario_weights"][s] for s in SCN], float)
    scn_idx = rng.choice(3, size=paths, p=w / w.sum())

    # выручка
    p10 = np.maximum(np.asarray(inp.p10[:n], float), 1.0)
    p50 = np.maximum(np.asarray(inp.p50[:n], float), 1.0)
    p90 = np.maximum(np.asarray(inp.p90[:n], float), p10 + 1.0)
    mu = np.log(p50)
    sigma = np.maximum((np.log(p90) - np.log(p10)) / (2 * Z90), 0.01)
    rho = cfg["rho_revenue"]
    eps = rng.standard_normal((paths, n))
    z = np.empty((paths, n))
    z[:, 0] = eps[:, 0]
    for t in range(1, n):
        z[:, t] = rho * z[:, t - 1] + np.sqrt(1 - rho ** 2) * eps[:, t]
    revenue = np.exp(mu + sigma * z)
    variable = inp.variable_ratio * revenue

    # постоянные затраты с ростом по сценарию
    t_idx = np.arange(1, n + 1)
    cpi = np.stack([ctx.cpi_cum[s][:n] for s in SCN]) if ctx.cpi_cum else np.zeros((3, n))
    wage = np.stack([ctx.wage_yoy[s] * t_idx / 12.0 for s in SCN]) if ctx.wage_yoy else np.zeros((3, n))
    ptr = config()["pass_through"]
    fixed = np.zeros((paths, n))
    for key, amt in inp.fixed.items():
        if key == "payroll":
            g = 1.0 + wage * ptr["wage_payroll"]
        elif key == "rent":
            g = 1.0 + cpi * ptr["cpi_rent"]
        elif key == "energy":
            g = 1.0 + cpi * ptr["cpi_energy"]
        elif key in ("taxes", "credit"):
            g = np.ones((3, n))
        else:
            g = 1.0 + cpi * ptr["cpi_other"]
        noise = np.exp(cfg["cost_noise"] * rng.standard_normal((paths, n)))
        fixed += amt * g[scn_idx] * noise
    key_pp = None
    if ctx.key_rate is not None:
        key_pp = np.stack([ctx.key_rate.paths[s][:n] - ctx.key_rate.current for s in SCN])
    credit = _credit_payment(inp.credit, key_pp, scn_idx, n)

    net = revenue - variable - fixed - credit
    balance = float(inp.balance) + np.cumsum(net, axis=1)
    below = balance < 0
    prob = {str(k): round(float(np.mean(below[:, :k].any(axis=1))), 4) for k in (3, 6, 12) if k <= n}
    p10b, p50b, p90b = (np.percentile(balance, q, axis=0) for q in (10, 50, 90))

    def first_below(curve: np.ndarray) -> str | None:
        idx = np.flatnonzero(curve < 0)
        return inp.periods[int(idx[0])] if len(idx) else None

    return {
        "available": True, "paths": paths, "seed": seed, "months": inp.periods[:n],
        "balance_start": round(float(inp.balance), 0), "balance_at": inp.balance_at,
        "prob_gap": prob,
        "first_negative_median": first_below(p50b), "first_negative_p10": first_below(p10b),
        "fan": {"p10": [round(float(x), 0) for x in p10b], "p50": [round(float(x), 0) for x in p50b],
                "p90": [round(float(x), 0) for x in p90b]},
        "assumptions": {
            "variable_cost_ratio": round(inp.variable_ratio, 3),
            "fixed_costs_month": {k: round(v, 0) for k, v in inp.fixed.items()},
            "credit": inp.credit or None,
            "revenue_p50_month": round(float(np.mean(p50)), 0),
            "scenario_weights": cfg["scenario_weights"], "rho_revenue": rho,
        },
        "notes": inp.notes,
    }
