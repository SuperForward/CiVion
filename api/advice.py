"""Рекомендации и план действий (этап 9).

GET   /api/businesses/{id}/actions?view=plan|history&category=   действия плана (по срочности и приоритету) или история
PATCH /api/actions/{id}                                           {status: done | snoozed (until) | dismissed (reason) | open}
GET   /api/actions/{id}/explain                                   «почему»: факты с источниками, формула, доверие
POST  /api/businesses/{id}/pricing-arguments                      {percent?}: тексты для клиентов и B2B с цифрами
Демо-бизнес читают все, менять его действия нельзя (как и остальные данные демо)."""

from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from api.auth import current_user, get_db
from api.businesses import csrf_unsafe, get_business
from db.models import Action, User
from engine.advice import engine as E
from engine.advice import facts as F
from engine.advice import pricing, programs

router = APIRouter(prefix="/api", tags=["рекомендации"], dependencies=[Depends(csrf_unsafe)])
MAX_SNOOZE_DAYS = 365


class ActionPatch(BaseModel):
    status: str = Field(pattern="^(done|snoozed|dismissed|open)$")
    until: date | None = None
    reason: str | None = Field(default=None, max_length=500)


class PricingIn(BaseModel):
    percent: float | None = Field(default=None, gt=0, le=50)


def _action(db: Session, user: User, action_id: int, write: bool = False) -> Action:
    a = db.get(Action, action_id)
    if a is None:
        raise HTTPException(404, "Действие не найдено.")
    get_business(db, user, a.business_id, write=write)
    return a


@router.get("/businesses/{business_id}/actions", summary="План действий: по срочности и приоритету; история")
def actions(business_id: int, view: str = Query("plan", pattern="^(plan|history)$"), category: str | None = Query(None, max_length=32),
            user: User = Depends(current_user), db: Session = Depends(get_db)):
    biz = get_business(db, user, business_id)
    if category and category not in E.CATEGORIES:
        raise HTTPException(422, "Неизвестная категория.")
    if view == "plan":
        pv = E.plan_view(db, biz.id, category)
        items, counts, total = pv["items"], pv["counts"], {"total_effect_rub": pv["total_effect_rub"], "total_note": pv["total_note"]}
    else:
        items = [E.to_dict(a) for a in E.list_actions(db, biz.id, "history", category)]
        counts, total = {c: 0 for c in E.CATEGORIES}, {}
    return {"business_id": biz.id, "view": view, "items": items, "categories": E.CATEGORIES, "counts": counts,
            "urgencies": E.URGENCIES, "support": programs.stats(), **total}


@router.patch("/actions/{action_id}", summary="Сделано / отложить до даты / не актуально (с причиной) / вернуть в план")
def patch_action(action_id: int, body: ActionPatch, user: User = Depends(current_user), db: Session = Depends(get_db)):
    a = _action(db, user, action_id, write=True)
    if body.status == "snoozed":
        if body.until is None or body.until <= date.today() or body.until > date.today() + timedelta(days=MAX_SNOOZE_DAYS):
            raise HTTPException(422, "Укажите дату отсрочки: не раньше завтрашнего дня и не позже чем через год.")
    if body.status == "dismissed" and not (body.reason or "").strip():
        raise HTTPException(422, "Напишите коротко, почему действие не актуально: это помогает точнее подбирать советы.")
    E.set_status(db, a, body.status, body.until, (body.reason or "").strip() or None)
    return E.to_dict(a, full=False)


@router.get("/actions/{action_id}/explain", summary="Почему мы это советуем: факты, источники, формула, доверие")
def explain(action_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    a = _action(db, user, action_id)
    d = E.to_dict(a, full=True)
    ex = d.pop("explanation") or {}
    return {"action": d, "facts": ex.get("facts", []), "confidence": ex.get("confidence"), "when": ex.get("when"),
            "effect_formula": ex.get("effect_formula"), "effect_note": ex.get("effect_note"), "priority": ex.get("priority"),
            "how": "Приоритет = эффект в ₽ (середина диапазона) × вес срочности × доверие."}


@router.post("/businesses/{business_id}/pricing-arguments", summary="Аргументы для повышения цены: текст для клиентов и для B2B")
def pricing_args(business_id: int, body: PricingIn | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)):
    biz = get_business(db, user, business_id)
    facts = F.build(db, biz)
    return pricing.pricing_arguments(facts, percent=body.percent if body else None, business_name=None)
