"""Уведомления: лента из alerts, счётчик непрочитанных, настройки каналов и привязка Telegram.

GET    /api/notifications?kind=&unread=&limit=&offset=   лента алертов бизнесов пользователя
GET    /api/notifications/unread-count                   число непрочитанных (значок в верхней панели)
POST   /api/notifications/{id}/read                      отметить прочитанным
POST   /api/notifications/read-all                       {kind?} отметить всё прочитанным
GET/PUT /api/me/notifications                            настройки: каналы, частота, тихие часы, виды
POST   /api/me/notifications/telegram/link               одноразовый код привязки (15 минут)
DELETE /api/me/notifications/telegram                    отвязать Telegram"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from api.auth import current_user, get_db, require_csrf
from db.models import Alert, Business, User
from engine.notify import prefs as P
from engine.notify import telegram as TG

router = APIRouter(prefix="/api", tags=["уведомления"])
unsafe = APIRouter(prefix="/api", tags=["уведомления"], dependencies=[Depends(require_csrf)])


def _own_alerts(user: User):
    return (select(Alert).join(Business, Business.id == Alert.business_id)
            .where(Business.user_id == user.id, Business.is_demo.is_(False)))


def _kind_filter(q, kind: str | None):
    if kind == "tax":
        return q.where(Alert.kind.like("tax%"))
    return q.where(Alert.kind == kind) if kind else q


def _out(a: Alert, biz_name: str) -> dict:
    return {"id": a.id, "business_id": a.business_id, "business": biz_name, "kind": a.kind, "group": P.kind_group(a.kind),
            "severity": a.severity, "title": a.title, "body": a.body, "amount_rub": float(a.amount_rub) if a.amount_rub is not None else None,
            "action": a.action, "sources": a.sources or [], "created_at": a.created_at.isoformat() if a.created_at else None,
            "read": a.read_at is not None}


@router.get("/notifications", summary="Лента уведомлений (алерты моих бизнесов)")
def list_notifications(kind: str | None = Query(None, max_length=32), unread: bool = Query(False), limit: int = Query(30, ge=1, le=100),
                       offset: int = Query(0, ge=0, le=10000), user: User = Depends(current_user), db: Session = Depends(get_db)):
    if kind and kind not in P.KINDS:
        raise HTTPException(422, "Неизвестный вид уведомлений.")
    base = _kind_filter(_own_alerts(user), kind)
    if unread:
        base = base.where(Alert.read_at.is_(None))
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    rows = db.execute(base.add_columns(Business.name).order_by(Alert.created_at.desc(), Alert.id.desc()).limit(limit).offset(offset)).all()
    return {"items": [_out(a, n) for a, n in rows], "total": total, "unread": _unread(db, user), "kinds": P.KINDS}


def _unread(db: Session, user: User) -> int:
    return db.scalar(select(func.count()).select_from(_own_alerts(user).where(Alert.read_at.is_(None)).subquery())) or 0


@router.get("/notifications/unread-count", summary="Число непрочитанных уведомлений")
def unread_count(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return {"unread": _unread(db, user)}


class ReadAll(BaseModel):
    kind: str | None = None


@unsafe.post("/notifications/read-all", summary="Отметить все прочитанными")
def read_all(body: ReadAll, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ids = [a.id for a in db.scalars(_kind_filter(_own_alerts(user).where(Alert.read_at.is_(None)), body.kind))]
    r = db.execute(update(Alert).where(Alert.id.in_(ids)).values(read_at=datetime.now(UTC))) if ids else None
    db.commit()
    return {"ok": True, "marked": r.rowcount if r else 0, "unread": _unread(db, user)}


@unsafe.post("/notifications/{alert_id}/read", summary="Отметить уведомление прочитанным")
def mark_read(alert_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    a = db.scalar(_own_alerts(user).where(Alert.id == alert_id))
    if a is None:
        raise HTTPException(404, "Уведомление не найдено.")
    if a.read_at is None:
        a.read_at = datetime.now(UTC)
        db.commit()
    return {"ok": True, "unread": _unread(db, user)}


# ---------------------------------------------------------------- настройки

def _prefs_out(db: Session, user: User) -> dict:
    p = P.get_or_create(db, user.id)
    db.commit()
    return P.public(p, TG.enabled(), TG.bot_username())


@router.get("/me/notifications", summary="Настройки уведомлений")
def get_prefs(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _prefs_out(db, user)


class PrefsIn(BaseModel):
    channels: dict[str, bool] | None = None
    frequency: str | None = None
    quiet_from: str | None = None
    quiet_to: str | None = None
    tz_offset_min: int | None = None
    kinds: list[str] | None = None


@unsafe.put("/me/notifications", summary="Сохранить настройки уведомлений (поля из тела запроса)")
def put_prefs(body: PrefsIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = P.get_or_create(db, user.id)
    try:
        P.apply(p, {k: getattr(body, k) for k in body.model_fields_set})
    except P.PrefError as e:
        db.rollback()
        raise HTTPException(422, str(e)) from None
    db.commit()
    return P.public(p, TG.enabled(), TG.bot_username())


@unsafe.post("/me/notifications/telegram/link", summary="Получить код привязки Telegram")
def telegram_link(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not TG.enabled():
        raise HTTPException(503, "Telegram-бот пока не подключён: администратор не задал токен бота.")
    if user.role == "guest":
        raise HTTPException(403, "В демо-режиме недоступно.")
    p = P.get_or_create(db, user.id)
    code, exp = TG.new_link_code(db, p)
    db.commit()
    bot = TG.bot_username()
    return {"code": code, "expires_at": exp.isoformat(), "bot_username": bot, "command": f"/start {code}",
            "instruction": f"Откройте бота{' @' + bot if bot else ''} в Telegram и отправьте ему: /start {code}. Код действует 15 минут."}


@unsafe.delete("/me/notifications/telegram", summary="Отвязать Telegram")
def telegram_unlink(user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = P.get_or_create(db, user.id)
    TG.unlink(p)
    db.commit()
    return P.public(p, TG.enabled(), TG.bot_username())
