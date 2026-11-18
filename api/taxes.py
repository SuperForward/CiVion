"""Налоги (этап 7): сравнение режимов бизнеса, анонимный калькулятор, календарь, справочник правил, очередь изменений НК (админ).

GET   /api/businesses/{id}/taxes      сравнение режимов × форм, рекомендация, пороги, ближайшие платежи, сигналы
POST  /api/tax/calc                   калькулятор для произвольных цифр (без входа; ограничение частоты по IP)
GET   /api/tax/calendar?year=         календарь платежей и отчётности (без входа)
GET   /api/tax/rules?year=            справочник правил с нормами, ссылками и отметкой «проверено»
GET   /api/admin/tax-reviews          очередь изменений Налогового кодекса (только admin)
PATCH /api/admin/tax-reviews/{id}     отметить: new / reviewed / applied / ignored + заметка
POST  /api/admin/tax-reviews/sync     поставить в очередь проверку новых законов и законопроектов"""

from __future__ import annotations

import os
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.auth import _audit, client_ip, current_user, get_db, limiter
from api.businesses import csrf_unsafe, get_business
from db.models import TaxRuleReview, User
from engine.tax import calc, lawwatch
from engine.tax import calendar as cal
from engine.tax import rules as R
from engine.tax import service as tsvc

router = APIRouter(prefix="/api", tags=["налоги"], dependencies=[Depends(csrf_unsafe)])
DISCLAIMER = tsvc.DISCLAIMER


def _rate(request: Request, scope: str, limit_env: str, default: int, window: float = 60.0) -> None:
    limit = int(os.environ.get(limit_env, default))
    if not limiter.hit(f"{scope}:{client_ip(request)}", limit, window):
        raise HTTPException(429, "Слишком много запросов. Подождите минуту и повторите.")


# ---------------------------------------------------------------- бизнес

@router.get("/businesses/{business_id}/taxes", summary="Налоги бизнеса: сравнение режимов, рекомендация, пороги, календарь")
def business_taxes(business_id: int, year: int | None = Query(None, ge=2025, le=2027),
                   patent_cost: float | None = Query(None, ge=0, le=1e10), input_vat_share: float | None = Query(None, ge=0, le=1),
                   retail_area_m2: float | None = Query(None, ge=0, le=1e6), npd_b2c_share: float | None = Query(None, ge=0, le=1),
                   sme_priority: bool | None = Query(None), user: User = Depends(current_user), db: Session = Depends(get_db)):
    biz = get_business(db, user, business_id)
    ov = {k: v for k, v in {"patent_cost": patent_cost, "input_vat_share": input_vat_share, "retail_area_m2": retail_area_m2,
                            "npd_b2c_share": npd_b2c_share, "sme_priority_activity": sme_priority}.items() if v is not None}
    return tsvc.get_taxes(db, biz, year, ov)


# ---------------------------------------------------------------- анонимный калькулятор

class CalcIn(BaseModel):
    year: int = Field(2026, ge=2025, le=2027)
    revenue: float = Field(ge=0, le=1e12)
    expenses: float = Field(0, ge=0, le=1e12)
    payroll: float = Field(0, ge=0, le=1e12)
    employees: int = Field(0, ge=0, le=100_000)
    city_id: str | None = Field(None, max_length=32)
    activity: str = Field("retail", max_length=16)
    retail_area_m2: float | None = Field(None, ge=0, le=1e6)
    patent_cost: float | None = Field(None, ge=0, le=1e10)
    npd_b2c_share: float = Field(1.0, ge=0, le=1)
    input_vat_share: float = Field(0.0, ge=0, le=1)
    sme: bool = True
    sme_priority_activity: bool = False
    current_form: str | None = Field(None, max_length=8)
    current_regime: str | None = Field(None, max_length=16)


@router.post("/tax/calc", summary="Налоговый калькулятор для произвольных цифр (без входа, с ограничением частоты)")
def tax_calc(body: CalcIn, request: Request):
    _rate(request, "taxcalc", "CIVION_TAX_CALC_RATE", 30)
    if body.activity not in calc.ACTIVITIES:
        raise HTTPException(422, "Вид деятельности: " + ", ".join(calc.ACTIVITIES) + ".")
    cur = None
    if body.current_form or body.current_regime:
        if body.current_form not in calc.FORMS or body.current_regime not in calc.REGIMES:
            raise HTTPException(422, "Текущая форма: ИП или ООО; режим: " + ", ".join(calc.REGIMES) + ".")
        cur = (body.current_form, body.current_regime)
    d = body.model_dump(exclude={"current_form", "current_regime"})
    inp = calc.TaxInput(**d)
    out = calc.compare(inp, cur)
    out["disclaimer"] = DISCLAIMER
    out["rules"] = tsvc.rules_status()
    return out


# ---------------------------------------------------------------- календарь и правила

@router.get("/tax/calendar", summary="Календарь платежей и отчётности за год")
def tax_calendar(year: int | None = Query(None, ge=2025, le=2027), form: str | None = Query(None, max_length=8),
                 regime: str | None = Query(None, max_length=16), employees: bool = Query(True)):
    if form not in (None, *calc.FORMS) or regime not in (None, *calc.REGIMES):
        raise HTTPException(422, "Неизвестная форма или режим.")
    y = year or date.today().year
    return {"year": y, "items": cal.build(y, form, regime, has_employees=employees), "disclaimer": DISCLAIMER,
            "note": "Срок, выпавший на выходной, перенесён на понедельник; праздничные дни не учтены."}


@router.get("/tax/rules", summary="Справочник налоговых правил года: значение, норма, источник, проверено ли")
def tax_rules(year: int = Query(2026, ge=2025, le=2027)):
    r = R.rules_for(year)
    items = r.flat()
    return {"year": year, "items": items, "total": len(items), "verified": len([p for p in items if p.get("verified")]),
            "disclaimer": DISCLAIMER}


# ---------------------------------------------------------------- админ: очередь изменений НК

def require_admin(user: User = Depends(current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(403, "Раздел доступен только администраторам.")
    return user


class ReviewPatch(BaseModel):
    status: str | None = Field(None, max_length=16)
    note: str | None = Field(None, max_length=5000)


def _review_out(r: TaxRuleReview) -> dict:
    return {"id": r.id, "kind": r.kind, "ref": r.ref, "number": r.number, "title": r.title,
            "published_on": r.published_on.isoformat() if r.published_on else None, "url": r.url, "status": r.status,
            "reviewer": r.reviewer, "note": r.note, "reviewed_at": r.reviewed_at.isoformat() if r.reviewed_at else None}


@router.get("/admin/tax-reviews", summary="Очередь изменений Налогового кодекса (admin)")
def list_reviews(status: str | None = Query(None, max_length=16), limit: int = Query(200, ge=1, le=500),
                 user: User = Depends(require_admin), db: Session = Depends(get_db)):
    q = select(TaxRuleReview).order_by(TaxRuleReview.published_on.desc(), TaxRuleReview.id.desc()).limit(limit)
    if status:
        if status not in lawwatch.STATUSES:
            raise HTTPException(422, "Статус: " + ", ".join(lawwatch.STATUSES) + ".")
        q = q.where(TaxRuleReview.status == status)
    counts = dict(db.execute(select(TaxRuleReview.status, func.count()).group_by(TaxRuleReview.status)).all())
    return {"items": [_review_out(r) for r in db.scalars(q)], "counts": {s: int(counts.get(s, 0)) for s in lawwatch.STATUSES}}


@router.patch("/admin/tax-reviews/{review_id}", summary="Отметить элемент очереди (admin)")
def patch_review(review_id: int, body: ReviewPatch, request: Request, user: User = Depends(require_admin),
                 db: Session = Depends(get_db)):
    r = db.get(TaxRuleReview, review_id)
    if r is None:
        raise HTTPException(404, "Элемент не найден.")
    f = body.model_fields_set
    if "status" in f:
        if body.status not in lawwatch.STATUSES:
            raise HTTPException(422, "Статус: " + ", ".join(lawwatch.STATUSES) + ".")
        r.status = body.status
        r.reviewer = user.email
        r.reviewed_at = datetime.now(UTC)
    if "note" in f:
        r.note = (body.note or "").strip() or None
    _audit(db, "tax_review", client_ip(request), user.id, f"{r.id}:{r.status}")
    db.commit()
    return _review_out(r)


@router.post("/admin/tax-reviews/sync", summary="Проверить новые законы и законопроекты (в фоне, admin)")
def sync_reviews(request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    from engine.business import jobs
    jobs.enqueue(db, "tax_law_watch", {"months": 12}, dedupe=True)
    _audit(db, "tax_review_sync", client_ip(request), user.id)
    db.commit()
    return {"ok": True, "queued": True}
