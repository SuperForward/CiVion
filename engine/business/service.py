"""Сборка расчётов бизнеса из базы: вход прогноза, чувствительности и денежного потока; обработчики задач очереди."""

from __future__ import annotations

import logging
import threading
import time
from datetime import date

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import Business, BusinessProfile, Job
from engine.business import ingest, jobs, store
from engine.business import macro_ctx as MC
from engine.business.cashflow import CashInputs, simulate
from engine.business.forecast import (
    MIN_HISTORY,
    NotEnoughHistory,
    config,
    forecast_business,
)
from engine.business.sensitivity import CUSTOM, SensInputs, compute_sensitivity
from engine.business.series import BusinessData, last_mean, load_data

log = logging.getLogger("business.service")
SHARE_KEYS = ("purchases", "logistics", "rent", "payroll", "energy", "other")

_ctx_cache: dict[str | None, tuple[float, MC.MacroCtx]] = {}
_ctx_lock = threading.Lock()


def macro_ctx(region: str | None, ttl: float = 120.0) -> MC.MacroCtx:
    """Макроконтекст региона с кэшем на 2 минуты (ползунки «что если» зовут расчёт часто)."""
    with _ctx_lock:
        hit = _ctx_cache.get(region)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    ctx = MC.load_ctx(region)
    with _ctx_lock:
        _ctx_cache[region] = (time.time(), ctx)
    return ctx


def clear_ctx_cache() -> None:
    with _ctx_lock:
        _ctx_cache.clear()


# ---------------------------------------------------------------- задачи очереди

@jobs.handler("parse_upload")
def _job_parse(db: Session, payload: dict) -> None:
    ingest.process_upload(db, int(payload["upload_id"]))


@jobs.handler("business_forecast")
def _job_forecast(db: Session, payload: dict) -> None:
    recompute(db, int(payload["business_id"]))


# ---------------------------------------------------------------- прогноз

def _profile(db: Session, biz: Business) -> BusinessProfile | None:
    return db.get(BusinessProfile, biz.id)


def recompute(db: Session, business_id: int) -> dict | None:
    """Пересчитать и сохранить прогноз выручки и маржи. None – данных меньше 3 месяцев (старый прогноз удаляется)."""
    biz = db.get(Business, business_id)
    if biz is None:
        store.clear(business_id)
        return None
    data = load_data(db, business_id)
    if data.revenue is None or len(data.revenue) < MIN_HISTORY:
        store.clear(business_id)
        return None
    ctx = macro_ctx(biz.region_code)
    try:
        fcs = forecast_business(data.revenue, data.purchases, okved=biz.okved_main, city_id=biz.city_id, horizon=12,
                                cpi_mom_pct=ctx.cpi_mom_p50)
    except NotEnoughHistory:
        store.clear(business_id)
        return None
    run_id = store.save(business_id, list(fcs.values()))
    log.info("business_forecast  id=%s n=%s method=%s run=%s", business_id, len(data.revenue), fcs["revenue"].method, run_id)
    jobs.enqueue(db, "tax_recompute", {"business_id": business_id}, dedupe=True)       # новый прогноз – пересчитать налоги
    jobs.enqueue(db, "score_events", {"business_id": business_id}, dedupe=True)        # и значимость событий
    return {"run_id": run_id, "history_months": len(data.revenue), "method": fcs["revenue"].method}


def _stored_forecasts(db: Session, biz: Business, data: BusinessData, compute_if_missing: bool = True) -> dict[str, dict]:
    rows = store.load(biz.id)
    if not rows and compute_if_missing and data.revenue is not None and len(data.revenue) >= MIN_HISTORY:
        recompute(db, biz.id)
        rows = store.load(biz.id)
    out: dict[str, dict] = {}
    for r in rows:
        m = out.setdefault(r["metric"], {"metric": r["metric"], "method": r["method"], "history_months": r["history_months"],
                                         "run_id": r["run_id"], "points": [], **r["meta"]})
        m["points"].append({"period": r["period"].isoformat(), "horizon": len(m["points"]) + 1, "p10": round(r["p10"], 2),
                            "p50": round(r["p50"], 2), "p90": round(r["p90"], 2)})
    return out


def _history(data: BusinessData, n: int = 36) -> list[dict]:
    if data.revenue is None:
        return []
    return [{"period": ts.date().isoformat(), "value": round(float(v), 2)} for ts, v in data.revenue.iloc[-n:].items()]


def _updating(db: Session, business_id: int) -> bool:
    for j in db.scalars(select(Job).where(Job.status.in_(("queued", "running")), Job.kind.in_(("parse_upload", "business_forecast")))):
        if (j.payload or {}).get("business_id") == business_id:
            return True
    return False


def get_forecast(db: Session, biz: Business) -> dict:
    data = load_data(db, biz.id)
    fcs = _stored_forecasts(db, biz, data)
    n = 0 if data.revenue is None else len(data.revenue)
    out = {"business_id": biz.id, "available": "revenue" in fcs, "history_months": n,
           "last_month": data.last_month.isoformat() if data.last_month else None,
           "history": _history(data), "history_margin": _history_margin(data),
           "forecasts": fcs, "data_notes": data.notes, "updating": _updating(db, biz.id)}
    if "revenue" not in fcs:
        out["reason"] = (f"Для прогноза нужно хотя бы {MIN_HISTORY} полных месяца продаж: загрузите продажи, чеки ОФД или выписку."
                         if n < MIN_HISTORY else "Прогноз ещё считается.")
    else:
        out["honesty"] = _honesty(fcs["revenue"], n)
    return out


def _history_margin(data: BusinessData) -> list[dict]:
    if data.revenue is None or data.purchases is None:
        return []
    both = pd.concat([data.revenue.rename("r"), data.purchases.rename("p")], axis=1, join="inner").dropna().iloc[-36:]
    return [{"period": ts.date().isoformat(), "value": round(float(r - p), 2)} for ts, (r, p) in both.iterrows()]


def _honesty(rev: dict, n: int) -> str:
    base = f"Прогноз опирается на {n} {_months(n)} вашей истории; метод: {rev['method']}; "
    base += ("интервал построен по проверке на вашей истории." if rev.get("interval_method") == "backtest"
             else "интервал построен по правилу – он шире, потому что данных мало.")
    return base


def _months(n: int) -> str:
    return "месяце" if n % 10 == 1 and n % 100 != 11 else "месяцах"


# ---------------------------------------------------------------- вход чувствительности и денежного потока

def _cost_structure(biz: Business, prof: BusinessProfile | None, data: BusinessData, rev_ref: float) -> tuple[float, dict, str, list[str]]:
    """База затрат в месяц (без налогов и процентов), доли статей и источник."""
    cfg = config()
    notes: list[str] = []
    hist = {}
    for k in ("purchases", "logistics", "rent", "payroll", "energy"):
        v = last_mean(data.costs.get(k))
        if v:
            hist[k] = v
    other = (last_mean(data.costs.get("other")) or 0.0) + (last_mean(data.costs.get("telecom")) or 0.0)
    if other:
        hist["other"] = other
    hist_total = sum(hist.values())
    covers = len(hist) >= 3 and "purchases" in hist
    prof_shares = {k: float(v) for k, v in ((prof.cost_shares if prof else None) or {}).items() if k in SHARE_KEYS and v}
    s = sum(prof_shares.values())
    if s > 0:
        prof_shares = {k: v / s for k, v in prof_shares.items()}
    if covers:
        base = hist_total
        if prof_shares:
            return base, {k: prof_shares.get(k, 0.0) for k in SHARE_KEYS}, "затраты из загруженных файлов, структура из анкеты", notes
        return base, {k: hist.get(k, 0.0) / hist_total for k in SHARE_KEYS}, "структура затрат из загруженных файлов (последние 3 мес.)", notes
    base = rev_ref * cfg["default_cost_to_revenue"]
    if prof_shares:
        notes.append(f"База затрат оценена как {cfg['default_cost_to_revenue'] * 100:.0f}% выручки (нет полной истории расходов): "
                     "загрузите расходы или выписку для точности.")
        return base, {k: prof_shares.get(k, 0.0) for k in SHARE_KEYS}, "структура затрат из анкеты", notes
    notes.append("Структура затрат не заполнена – использована типичная для малого бизнеса: заполните анкету (шаг 4) для точного расчёта.")
    d = cfg["default_cost_shares"]
    return base, {k: float(d.get(k, 0.0)) for k in SHARE_KEYS}, "типичная структура (анкета не заполнена)", notes


def _revenue_month(fcs: dict[str, dict], data: BusinessData) -> np.ndarray:
    if "revenue" in fcs:
        return np.array([p["p50"] for p in fcs["revenue"]["points"]], float)
    v = last_mean(data.revenue) or 0.0
    return np.full(12, v)


def sens_inputs(db: Session, biz: Business, data: BusinessData, fcs: dict[str, dict]) -> SensInputs:
    prof = _profile(db, biz)
    rev = _revenue_month(fcs, data)
    base, shares, src, notes = _cost_structure(biz, prof, data, float(np.mean(rev)) if len(rev) else 0.0)
    return SensInputs(
        revenue_month=rev, cost_base=base, cost_shares=shares, cost_source=src,
        purchase_ccy={k: float(v) for k, v in ((prof.purchase_ccy if prof else None) or {}).items()},
        import_share=float(prof.import_share) if prof and prof.import_share is not None else None,
        comp_import_share=float(prof.competitors_import_share) if prof and prof.competitors_import_share is not None else None,
        credit=dict((prof.credit if prof else None) or {}), notes=notes)


def get_sensitivity(db: Session, biz: Business, whatif: dict | None = None) -> dict:
    data = load_data(db, biz.id)
    if data.revenue is None or len(data.revenue) < MIN_HISTORY:
        return {"business_id": biz.id, "available": False,
                "reason": "Загрузите продажи за 3 и более месяцев: без выручки нельзя оценить влияние факторов в рублях."}
    fcs = _stored_forecasts(db, biz, data)
    ctx = macro_ctx(biz.region_code)
    out = compute_sensitivity(sens_inputs(db, biz, data, fcs), ctx, whatif)
    out["business_id"] = biz.id
    out["current"] = {"usd": ctx.fx["USD"].current if "USD" in ctx.fx else None, "cny": ctx.fx["CNY"].current if "CNY" in ctx.fx else None,
                      "eur": ctx.fx["EUR"].current if "EUR" in ctx.fx else None,
                      "key_rate": ctx.key_rate.current if ctx.key_rate else None, "brent": ctx.brent.current if ctx.brent else None}
    return out


def cash_inputs(db: Session, biz: Business, data: BusinessData, fcs: dict[str, dict]) -> CashInputs:
    prof = _profile(db, biz)
    pts = fcs["revenue"]["points"]
    rev = np.array([p["p50"] for p in pts], float)
    rev_ref = float(np.mean(rev))
    base, shares, src, notes = _cost_structure(biz, prof, data, rev_ref)
    notes = list(notes)
    # переменные затраты: закупки / выручка
    ratio = None
    if data.purchases is not None and data.revenue is not None:
        both = pd.concat([data.revenue.rename("r"), data.purchases.rename("p")], axis=1, join="inner").dropna().iloc[-6:]
        if len(both) >= 2 and both["r"].sum() > 0:
            ratio = float(both["p"].sum() / both["r"].sum())
    if ratio is None:
        ratio = shares.get("purchases", 0.0) * base / rev_ref if rev_ref > 0 else 0.0
        notes.append("Доля закупок в выручке взята из структуры затрат (нет рядов закупок).")
    # постоянные затраты
    fixed: dict[str, float] = {}
    for k in ("rent", "payroll", "energy", "logistics", "taxes"):
        v = last_mean(data.costs.get(k))
        if v:
            fixed[k] = v
    other = (last_mean(data.costs.get("other")) or 0.0) + (last_mean(data.costs.get("telecom")) or 0.0)
    if other:
        fixed["other"] = other
    non_purchase_hist = [k for k in fixed if k != "taxes"]
    if len(non_purchase_hist) < 2:
        fixed = {k: base * shares.get(k, 0.0) for k in ("rent", "payroll", "energy", "logistics", "other") if shares.get(k, 0.0) > 0}
        notes.append("Постоянные затраты оценены по структуре затрат (в загруженных файлах нет расходов по статьям).")
    if "taxes" not in fixed:
        notes.append("Налоги в денежном потоке не учтены: их нет в загруженных расходах (загрузите выписку – они подтянутся).")
    credit = dict((prof.credit if prof else None) or {})
    if not float(credit.get("amount") or 0):
        cr = last_mean(data.costs.get("credit"))
        if cr:
            fixed["credit"] = cr
            notes.append("Платежи по кредиту взяты из выписки (кредит в анкете не указан).")
    bal = float(prof.cash_balance) if prof and prof.cash_balance is not None else None
    return CashInputs(balance=bal, balance_at=prof.cash_balance_at.isoformat() if prof and prof.cash_balance_at else None,
                      periods=[p["period"] for p in pts], p10=np.array([p["p10"] for p in pts]), p50=rev,
                      p90=np.array([p["p90"] for p in pts]), variable_ratio=ratio, fixed=fixed, credit=credit, notes=notes)


def cash_seed(business_id: int) -> int:
    return 20260000 + int(business_id)


def get_cashflow(db: Session, biz: Business, seed: int | None = None) -> dict:
    data = load_data(db, biz.id)
    if data.revenue is None or len(data.revenue) < MIN_HISTORY:
        return {"business_id": biz.id, "available": False,
                "reason": "Загрузите продажи за 3 и более месяцев и укажите остаток на счёте (или загрузите выписку)."}
    fcs = _stored_forecasts(db, biz, data)
    if "revenue" not in fcs:
        return {"business_id": biz.id, "available": False, "reason": "Прогноз выручки ещё считается."}
    ci = cash_inputs(db, biz, data, fcs)
    out = simulate(ci, macro_ctx(biz.region_code), seed=seed if seed is not None else cash_seed(biz.id))
    out["business_id"] = biz.id
    if out.get("available"):
        fan = out["fan"]["p10"]
        out["worst_p10_balance"] = min(fan)
        out["shortfall_p10"] = round(max(0.0, -min(fan)), 0)
    return out


# ---------------------------------------------------------------- «Пульс»

_pulse_cache: dict[tuple, tuple[float, dict]] = {}
PULSE_TTL = 10.0


def clear_pulse_cache() -> None:
    """Сбросить кэш «Пульса» (любое изменение данных: запись через API, завершение задачи)."""
    _pulse_cache.clear()


def get_pulse(db: Session, biz: Business) -> dict:
    """Сводка «Пульса»; расчёт тяжёлый (чувствительность, Монте-Карло), поэтому результат живёт 10 секунд на бизнес."""
    key = (str(db.get_bind().url), biz.id)          # разные базы (тесты, несколько окружений) не смешиваются
    hit = _pulse_cache.get(key)
    if hit and time.monotonic() - hit[0] < PULSE_TTL:
        return hit[1]
    out = _compute_pulse(db, biz)
    if len(_pulse_cache) > 500:
        _pulse_cache.clear()
    _pulse_cache[key] = (time.monotonic(), out)
    return out


def _compute_pulse(db: Session, biz: Business) -> dict:
    data = load_data(db, biz.id)
    prof = _profile(db, biz)
    fc = get_forecast(db, biz)
    pulse: dict = {"business": {"id": biz.id, "name": biz.name, "is_demo": biz.is_demo, "city_id": biz.city_id},
                   "forecast": fc, "updating": fc["updating"]}
    missing: list[dict] = []
    if data.revenue is None:
        missing.append({"id": "sales", "text": "Загрузите продажи (шаблон, чеки ОФД или выписку), чтобы построить прогноз выручки.",
                        "href": "/app/data"})
    elif len(data.revenue) < MIN_HISTORY:
        missing.append({"id": "sales", "text": f"Продаж пока за {len(data.revenue)} мес. – нужно хотя бы {MIN_HISTORY}.", "href": "/app/data"})
    if "bank_statement" not in data.uploads and (prof is None or prof.cash_balance is None):
        missing.append({"id": "bank", "text": "Загрузите выписку из банка или укажите остаток денег, чтобы посчитать денежный поток.",
                        "href": "/app/data"})
    if data.purchases is None:
        missing.append({"id": "purchases", "text": "Загрузите закупки, чтобы увидеть валовую маржу и точнее посчитать влияние курса.",
                        "href": "/app/data"})
    if prof is None or not prof.cost_shares:
        missing.append({"id": "costs", "text": "Заполните структуру затрат в анкете – от неё зависит расчёт влияния факторов.",
                        "href": "/app/onboarding"})
    if not biz.city_id:
        missing.append({"id": "city", "text": "Выберите город: от него зависят инфляция и зарплаты региона.", "href": "/app/onboarding"})
    pulse["missing"] = missing
    try:
        from engine.events import service as events_service
        pulse["events"] = events_service.top_for_pulse(db, biz, 3, 7)
    except Exception as e:      # noqa: BLE001  события – дополнение «Пульса»: их сбой не должен ломать сводку
        log.warning("pulse_events_failed  business=%s %s", biz.id, e)
        pulse["events"] = []
    try:
        from engine.advice import engine as advice_engine
        pulse["actions"] = advice_engine.top_actions(db, biz.id, 3)
    except Exception as e:      # noqa: BLE001  план действий – дополнение «Пульса»
        log.warning("pulse_actions_failed  business=%s %s", biz.id, e)
        pulse["actions"] = []
    pulse["freshness"] = {"last_data_month": data.last_month.isoformat() if data.last_month else None,
                          "history_months": fc["history_months"], "uploads": data.uploads,
                          "run_id": (fc["forecasts"].get("revenue") or {}).get("run_id"),
                          "cash_balance_at": prof.cash_balance_at.isoformat() if prof and prof.cash_balance_at else None}
    if fc["available"]:
        sens = get_sensitivity(db, biz)
        cash = get_cashflow(db, biz)
        pulse["cashflow"] = cash
        facs = []
        if sens.get("available") is not False and "factors" in sens:
            cand = []
            for f in sens["factors"]:
                if f.get("available"):
                    cand.append({"id": f["id"], "name": f["name"], "effects": f["effects"]["12"], "headline": f.get("headline"),
                                 "effect_base": f["effects"]["12"].get("базовый", 0.0),
                                 "worst": min(v for k, v in f["effects"]["12"].items() if k != CUSTOM)})
            comp = sens.get("competitive") or {}
            if comp.get("available") and comp.get("label"):
                e = comp["effects"]["12"]
                cand.append({"id": "competitive", "name": "Окно для повышения цены" if max(e.values()) > 0 else "Ценовая позиция",
                             "effects": e, "headline": _comp_headline(comp), "effect_base": e.get("базовый", 0.0),
                             "worst": min(v for k, v in e.items() if k != CUSTOM)})
            cand.sort(key=lambda x: -max(abs(x["worst"]), abs(x["effect_base"])))
            facs = cand[:3]
        pulse["top_factors"] = facs
        pulse["sensitivity_notes"] = sens.get("notes", []) if isinstance(sens, dict) else []
        pulse["headlines"] = _headlines(cash, fc)
    else:
        pulse["cashflow"] = {"available": False, "reason": fc.get("reason")}
        pulse["top_factors"] = []
        pulse["headlines"] = []
    return pulse


def _comp_headline(comp: dict) -> str:
    e = comp["effects"]["12"]
    v = e.get("базовый", 0.0)
    rub = f"{abs(v):,.0f}".replace(",", " ")
    if v > 0:
        return (f"Валюта дорожает, а конкуренты импортируют больше вас: у вас может появиться ценовой запас, потенциальный эффект около {rub} ₽ "
                "за 12 месяцев (базовый сценарий, верхняя оценка без учёта оттока клиентов). Варианты для рассмотрения: сверить цены на товары, "
                "где конкуренты сильнее зависят от валюты.")
    return (f"Ваши закупки зависят от валюты сильнее, чем у конкурентов: при росте курса возможные потери из-за цен около {rub} ₽ "
            "(базовый сценарий). Варианты для рассмотрения: увеличение доли рублёвых поставщиков.")


def _month_ru(iso: str | None) -> str:
    if not iso:
        return ""
    names = ["январе", "феврале", "марте", "апреле", "мае", "июне", "июле", "августе", "сентябре", "октябре", "ноябре", "декабре"]
    d = date.fromisoformat(iso)
    return f"{names[d.month - 1]} {d.year}"


def _headlines(cash: dict, fc: dict) -> list[str]:
    out = []
    if cash.get("available"):
        p6 = cash["prob_gap"].get("6", 0.0)
        first = cash.get("first_negative_p10")
        short = f"{cash.get('shortfall_p10', 0):,.0f}".replace(",", " ")
        if p6 >= 0.05 and first:
            out.append(f"Ситуация: вероятность кассового разрыва за 6 месяцев — {p6 * 100:.0f}%, при неудачном развитии (P10) "
                       f"деньги могут закончиться уже в {_month_ru(first)}. Оценка: возможный дефицит до {short} ₽. "
                       "Варианты для рассмотрения: отсрочка платежей поставщикам, предварительное обсуждение овердрафта с банком.")
        else:
            out.append(f"Ситуация: вероятность кассового разрыва за 6 месяцев — {p6 * 100:.0f}%, запас денег достаточный. "
                       "Варианты для рассмотрения: поддерживать резерв на 1–2 месяца постоянных расходов.")
    return out
