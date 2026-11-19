"""Сбор данных для отчёта: те же функции, что отдают экраны приложения. Сбой одного раздела не ломает отчёт –
в разделе появляется пояснение, чего не хватило."""

from __future__ import annotations

import logging
from datetime import date

from sqlalchemy.orm import Session

from db.models import Business

log = logging.getLogger("reports.data")
SOURCE_NAMES = {"cbr": "Банк России", "moex": "Московская биржа", "fns": "ФНС", "emiss": "ЕМИСС", "rosstat": "Росстат",
                "sberindex": "СберИндекс", "weather": "Погода", "calendar": "Производственный календарь",
                "news_rss": "Новости (RSS)", "trudvsem": "Работа в России"}


def _safe(name: str, fn, default=None):
    try:
        return fn()
    except Exception as e:      # noqa: BLE001
        log.warning("report_section_failed  %s: %s", name, e)
        return default


def sources_table() -> list[dict]:
    from engine.sources import status
    rows = []
    for r in status.rows():
        if r["status"] == "disabled":
            continue
        rows.append({"source": SOURCE_NAMES.get(r["source"], r["source"]), "last_success": str(r["last_success"] or "")[:10] or "н/д",
                     "status": {"ok": "актуально", "late": "запаздывает", "failing": "сбой"}.get(r["status"], r["status"])})
    return rows


def collect(db: Session, biz: Business, today: date | None = None) -> dict:
    from engine.advice import engine as advice_engine
    from engine.business import service
    from engine.events import service as events_service
    from engine.tax import service as tax_service
    today = today or date.today()
    period = date(today.year, today.month, 1)
    d: dict = {"business": {"id": biz.id, "name": biz.name, "city_id": biz.city_id, "okved": biz.okved_main, "legal_form": biz.legal_form,
                            "tax_regime": biz.tax_regime, "employees": biz.employees, "is_demo": bool(biz.is_demo)},
               "today": today, "period": period}
    pulse = _safe("pulse", lambda: service.get_pulse(db, biz), {}) or {}
    d["pulse"] = pulse
    d["forecast"] = pulse.get("forecast") or _safe("forecast", lambda: service.get_forecast(db, biz), {}) or {}
    d["cash"] = pulse.get("cashflow") or {}
    d["factors"] = pulse.get("top_factors") or []
    d["headlines"] = pulse.get("headlines") or []
    d["taxes"] = _safe("taxes", lambda: tax_service.get_taxes(db, biz, None, {}), {}) or {}
    plan = _safe("plan", lambda: advice_engine.plan_view(db, biz.id, None), {}) or {}
    d["plan"] = {**plan, "items": [i for i in plan.get("items", []) if i.get("status") == "open"][:8]}
    d["events"] = _safe("events", lambda: events_service.top_for_pulse(db, biz, 5, 30), []) or []
    if biz.okved_main and biz.city_id:
        from api.niches import niche_card
        d["niche"] = _safe("niche", lambda: niche_card(biz.okved_main, biz.city_id, None, None, db), None)
    else:
        d["niche"] = None
    d["macro"] = _safe("macro", lambda: _macro(biz), None)
    d["sources"] = _safe("sources", sources_table, []) or []
    return d


def _macro(biz: Business) -> dict | None:
    from engine.business import service
    ctx = service.macro_ctx(biz.region_code)
    if not ctx.available:
        return None
    return {"key_rate": ctx.key_rate.current if ctx.key_rate else None,
            "fx": {k: v.current for k, v in ctx.fx.items()},
            "brent": ctx.brent.current if ctx.brent else None,
            "key_rate_date": ctx.key_rate.last_date if ctx.key_rate else None}
