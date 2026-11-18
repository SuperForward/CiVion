"""Налоги бизнеса: вход калькулятора из данных бизнеса и прогноза, ответ API, сигналы, обработчики очереди."""

from __future__ import annotations

import logging
from datetime import date

from sqlalchemy.orm import Session

from db.models import Business, BusinessProfile
from engine.business import jobs
from engine.business import service as bsvc
from engine.business.series import last_mean, load_data
from engine.tax import calc
from engine.tax import calendar as cal
from engine.tax import rules as R
from engine.tax import signals, timeline

log = logging.getLogger("tax.service")
DISCLAIMER = "Ориентир, а не налоговая консультация: проверьте расчёт с бухгалтером."
REGIME_NAMES = calc.REGIMES


def activity_of(okved: str | None) -> str:
    c = (okved or "").strip()
    if c.startswith("46"):
        return "wholesale"
    if c.startswith("47"):
        return "retail"
    if c.startswith("56"):
        return "catering"
    try:
        n = int(c.split(".")[0])
    except ValueError:
        return "services"
    return "production" if 10 <= n <= 33 else "services"


def _current(biz: Business) -> tuple[str, str] | None:
    if biz.legal_form in calc.FORMS and biz.tax_regime in calc.REGIMES:
        return biz.legal_form, biz.tax_regime
    return None


def _year_series(data, fcs: dict, today: date) -> tuple[list[tuple[date, float, str]], float | None, str]:
    """Месячный ряд выручки с 1 января прошлого года: факт + прогноз P50 + (до конца следующего года) повтор сезона.
    -> (ряд, годовая выручка на 12 месяцев вперёд, источник). Повтор сезона: месяц берётся равным тому же месяцу год назад."""
    pts = [(date.fromisoformat(p["period"]), float(p["p50"])) for p in (fcs.get("revenue") or {}).get("points", [])]
    hist: list[tuple[date, float]] = []
    if data.revenue is not None:
        hist = [(ts.date(), float(v)) for ts, v in data.revenue.items()]
    series: list[tuple[date, float, str]] = []
    jan = date(today.year - 1, 1, 1)
    last_hist = hist[-1][0] if hist else None
    for d, v in hist:
        if d >= jan:
            series.append((d, v, "факт"))
    for d, v in pts:
        if last_hist is None or d > last_hist:
            series.append((d, v, "прогноз"))
    annual, src = None, ""
    if pts:
        annual, src = float(sum(v for _, v in pts[:12])), "прогноз выручки на 12 месяцев (P50)"
    elif hist:
        tail = [v for _, v in hist[-12:]]
        annual = float(sum(tail)) if len(tail) == 12 else float(sum(tail) / len(tail) * 12)
        src = "выручка за последние месяцы, приведённая к году" if len(tail) < 12 else "выручка за последние 12 месяцев"
    # продолжение до конца следующего года: сезонный повтор, чтобы увидеть порог, который наступит позже горизонта прогноза
    if len(series) >= 12:
        by = {d: v for d, v, _ in series}
        d = date(series[-1][0].year + (series[-1][0].month // 12), series[-1][0].month % 12 + 1, 1)
        end = date(today.year + 1, 12, 1)
        while d <= end:
            prev = date(d.year - 1, d.month, 1)
            v = by.get(prev)
            if v is None:
                break
            series.append((d, v, "экстраполяция"))
            by[d] = v
            d = date(d.year + (d.month // 12), d.month % 12 + 1, 1)
    return series, annual, src


def annual_for_year(series: list[tuple[date, float, str]], year: int) -> float | None:
    vals = [v for d, v, _ in series if d.year == year]
    return float(sum(vals)) if len(vals) == 12 else None


def build_input(db: Session, biz: Business, year: int, overrides: dict | None = None) -> tuple[calc.TaxInput | None, dict]:
    """-> (TaxInput или None, meta: допущения, источник, годовая выручка, ряд месяцев)."""
    ov = overrides or {}
    data = load_data(db, biz.id)
    fcs = bsvc._stored_forecasts(db, biz, data)
    today = date.today()
    series, annual, src = _year_series(data, fcs, today)
    meta: dict = {"assumptions": [], "revenue_source": src, "series": [{"period": d.isoformat(), "value": round(v, 2), "kind": k} for d, v, k in series]}
    yr = annual_for_year(series, year)
    if yr is not None and yr > 0:
        annual, src = yr, f"выручка {year} года: факт и прогноз P50" + (" (с повтором сезона)" if any(k == "экстраполяция" and d.year == year for d, _, k in series) else "")
        meta["revenue_source"] = src
    if annual is None or annual <= 0:
        return None, meta
    prof: BusinessProfile | None = bsvc._profile(db, biz)
    hist_mean = last_mean(data.revenue) or (annual / 12)
    base, shares, cost_src, notes = bsvc._cost_structure(biz, prof, data, hist_mean)
    pay_share = float(shares.get("payroll", 0.0))
    purch_share = float(shares.get("purchases", 0.0))
    ratio = min(3.0, max(0.3, (annual / 12) / hist_mean)) if hist_mean > 0 else 1.0
    payroll = base * pay_share * 12
    other_share = max(0.0, 1.0 - pay_share - purch_share)
    expenses = base * (purch_share * ratio + other_share) * 12
    meta["assumptions"] += [f"Расходы и зарплата: {cost_src}.", *notes]
    hc = last_mean(data.headcount)
    employees = biz.employees if biz.employees is not None else (int(round(hc)) if hc else (1 if payroll > 0 else 0))
    if payroll > 0 and employees == 0:
        employees = 1
    pur_in_exp = purch_share * ratio / max(1e-9, purch_share * ratio + other_share) if (purch_share or other_share) else 0.0
    vat_share = float(ov["input_vat_share"]) if ov.get("input_vat_share") is not None else min(0.9, pur_in_exp * 0.8)
    meta["assumptions"].append(f"Входной НДС: {vat_share * 100:.0f}% расходов приходится на закупки у плательщиков НДС по ставке 22% "
                               f"(допущение: 80% закупок; уточните в бухгалтерии).")
    meta["assumptions"].append("Выручка и расходы – по цене с НДС; на УСН выручка сравнивается с порогами по годовому итогу.")
    inp = calc.TaxInput(
        year=year, legal_form=biz.legal_form or "ИП", revenue=annual, expenses=expenses, payroll=payroll, employees=employees,
        city_id=biz.city_id, activity=activity_of(biz.okved_main),
        retail_area_m2=ov.get("retail_area_m2"), patent_cost=ov.get("patent_cost"),
        npd_b2c_share=float(ov.get("npd_b2c_share", 1.0)), input_vat_share=vat_share,
        sme=True, sme_priority_activity=bool(ov.get("sme_priority_activity", False)))
    meta.update({"annual_revenue": round(annual, 2), "cost_source": cost_src})
    return inp, meta


def default_year(today: date | None = None) -> int:
    return R.supported_year((today or date.today()).year)


def get_taxes(db: Session, biz: Business, year: int | None = None, overrides: dict | None = None, today: date | None = None) -> dict:
    today = today or date.today()
    year = R.supported_year(year or default_year(today))
    inp, meta = build_input(db, biz, year, overrides)
    out: dict = {"business_id": biz.id, "year": year, "disclaimer": DISCLAIMER, "rules": rules_status(),
                 "current": {"legal_form": biz.legal_form, "regime": biz.tax_regime}}
    if inp is None:
        out.update({"available": False, "reason": "Для налогового сравнения нужна выручка: загрузите продажи, чеки ОФД или выписку "
                                                   "(не менее 3 месяцев) – тогда посчитаем нагрузку по всем режимам.",
                    "calendar": cal.upcoming(today, 3, form=biz.legal_form, regime=biz.tax_regime, has_employees=bool(biz.employees))})
        return out
    comparison = calc.compare(inp, _current(biz))
    cur = next((r for r in comparison["rows"] if _current(biz) and (r["legal_form"], r["regime"]) == _current(biz)), None)
    series = [(date.fromisoformat(s["period"]), s["value"]) for s in meta["series"]]
    th = timeline.build(series, biz.tax_regime, today)
    vat_payer = bool(cur and cur["components"].get("vat"))
    upcoming = cal.upcoming(today, 3, form=biz.legal_form, regime=biz.tax_regime, vat_payer=vat_payer,
                            has_employees=bool(inp.employees))
    for t in th:
        t["impact_note"] = _impact(t, inp, biz)
    eff = R.supported_year(today.year + 1)
    inp_eff = inp if eff == year else build_input(db, biz, eff, overrides)[0]
    decision = signals.decision(db, biz, inp_eff, today) if inp_eff is not None else None
    out.update({"available": True, "inputs": comparison["inputs"], "meta": {k: v for k, v in meta.items() if k != "series"},
                "comparison": comparison["rows"], "recommendation": comparison["best"], "notes": comparison["notes"],
                "unverified_used": comparison["unverified_total"], "thresholds": th, "calendar": upcoming,
                "decision": decision, "overrides": overrides or {},
                "series": meta["series"]})
    return out


def _impact(t: dict, inp: calc.TaxInput, biz: Business) -> str | None:
    if not t.get("crossing_month") or t["id"] != "vat_exempt":
        return None
    try:
        r = calc.calc_regime(inp, biz.legal_form or "ИП", biz.tax_regime or "УСН 6%")
    except KeyError:
        return None
    v = r.components.get("vat", 0)
    return f"При годовой выручке около {inp.revenue:,.0f} ₽ НДС составит порядка {v:,} ₽ в год ({r.variant}).".replace(",", " ") if v else None


def rules_status() -> dict:
    return {"version": R.version_info(), "disclaimer": DISCLAIMER}


# ---------------------------------------------------------------- очередь

@jobs.handler("tax_recompute")
def _job_tax(db: Session, payload: dict) -> None:
    biz = db.get(Business, int(payload["business_id"]))
    if biz is None:
        return
    signals.refresh(db, biz)
    jobs.enqueue(db, "advice_recompute", {"business_id": biz.id}, dedupe=True)       # налоги обновились – пересчитать рекомендации


@jobs.handler("tax_law_watch")
def _job_law_watch(db: Session, payload: dict) -> None:
    from engine.tax import lawwatch
    lawwatch.sync(db, months=int(payload.get("months", 12)))


def enqueue_recompute(db: Session, business_id: int) -> None:
    jobs.enqueue(db, "tax_recompute", {"business_id": business_id}, dedupe=True)

