"""Аккаунт: удаление со всеми данными (152-ФЗ), выгрузка данных, тур по приложению.

DELETE /api/me         {password}  удалить пользователя, бизнесы, ряды, файлы, отчёты, сессии; в журнале остаётся запись без персональных данных
GET    /api/me/export              zip: аккаунт, бизнесы, ряды (CSV), алерты, действия, настройки, журнал действий
POST   /api/me/tour                {done}  отметить тур пройденным (запоминается на пользователя)"""

from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import UTC, datetime

from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from api.auth import _clear_cookie, _hasher, client_ip, current_user, get_db, limiter, require_csrf
from db.models import (
    Action,
    Alert,
    AuditLog,
    Business,
    BusinessProfile,
    BusinessSeries,
    NotificationPref,
    Report,
    Upload,
    User,
)
from engine.business import purge

router = APIRouter(prefix="/api/me", tags=["аккаунт"])


def not_guest(user: User = Depends(current_user)) -> User:
    if user.role == "guest":
        raise HTTPException(403, "В демо-режиме эта функция недоступна. Зарегистрируйтесь, чтобы работать со своими данными.")
    return user


class DeleteIn(BaseModel):
    password: str = ""


@router.delete("", summary="Удалить аккаунт и все данные (нужен пароль)", dependencies=[Depends(require_csrf)])
def delete_account(body: DeleteIn, request: Request, response: Response, user: User = Depends(not_guest),
                   db: Session = Depends(get_db)):
    if not limiter.hit(f"delete:{user.id}", 5, 15 * 60):
        raise HTTPException(429, "Слишком много попыток. Подождите несколько минут и попробуйте снова.")
    try:
        ok = _hasher.verify(user.password_hash, body.password or "")
    except (VerificationError, InvalidHashError):
        ok = False
    if not ok:
        raise HTTPException(403, "Неверный пароль.")
    if user.role == "admin" and db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True))) <= 1:
        raise HTTPException(409, "Нельзя удалить последнего администратора.")
    uid = user.id
    for biz in db.scalars(select(Business).where(Business.user_id == uid)).all():
        purge.purge_external(db, biz)
    # журнал: записи пользователя обезличиваем (адрес, IP), сами события остаются
    db.execute(update(AuditLog).where(AuditLog.user_id == uid).values(object=None, ip=None))
    db.add(AuditLog(user_id=None, action="account_delete", object="user", ip=None))
    db.delete(user)
    db.commit()
    _clear_cookie(response)
    return {"ok": True, "message": "Аккаунт и все ваши данные удалены."}


def _csv(rows: list[dict], fields: list[str]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow(r)
    return buf.getvalue()


def _iso(v):
    return v.isoformat() if hasattr(v, "isoformat") else v


@router.get("/export", summary="Выгрузить мои данные (zip: JSON и CSV)")
def export_data(request: Request, user: User = Depends(not_guest), db: Session = Depends(get_db)):
    out = io.BytesIO()
    now = datetime.now(UTC)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("account.json", json.dumps({"email": user.email, "role": user.role, "created_at": _iso(user.created_at),
                                               "consent_at": _iso(user.consent_at), "exported_at": now.isoformat()},
                                              ensure_ascii=False, indent=2))
        pref = db.get(NotificationPref, user.id)
        if pref is not None:
            z.writestr("notification_prefs.json", json.dumps(
                {"channels": pref.channels, "frequency": pref.frequency, "quiet_from": pref.quiet_from, "quiet_to": pref.quiet_to,
                 "tz_offset_min": pref.tz_offset_min, "kinds": pref.kinds, "telegram_linked": bool(pref.telegram_chat_id)},
                ensure_ascii=False, indent=2))
        bizs = db.scalars(select(Business).where(Business.user_id == user.id).order_by(Business.id)).all()
        z.writestr("businesses.json", json.dumps([
            {"id": b.id, "name": b.name, "description": b.description, "okved_main": b.okved_main, "okved_extra": b.okved_extra,
             "city_id": b.city_id, "legal_form": b.legal_form, "tax_regime": b.tax_regime, "employees": b.employees,
             "created_at": _iso(b.created_at)} for b in bizs], ensure_ascii=False, indent=2))
        for b in bizs:
            base = f"business_{b.id}/"
            p = db.get(BusinessProfile, b.id)
            if p is not None:
                z.writestr(base + "profile.json", json.dumps(
                    {"purchase_ccy": p.purchase_ccy, "import_share": _num(p.import_share), "cost_shares": p.cost_shares, "credit": p.credit,
                     "competitors_import_share": _num(p.competitors_import_share), "cash_balance": _num(p.cash_balance),
                     "cash_balance_at": _iso(p.cash_balance_at), "avg_check": _num(p.avg_check)}, ensure_ascii=False, indent=2))
            series = [{"metric": s.metric, "period": s.period.isoformat(), "value": _num(s.value)} for s in db.scalars(
                select(BusinessSeries).where(BusinessSeries.business_id == b.id).order_by(BusinessSeries.metric, BusinessSeries.period))]
            z.writestr(base + "series.csv", _csv(series, ["metric", "period", "value"]))
            ups = [{"id": u.id, "kind": u.kind, "filename": u.filename, "status": u.status, "rows": u.rows,
                    "uploaded_at": _iso(u.uploaded_at)} for u in db.scalars(select(Upload).where(Upload.business_id == b.id))]
            z.writestr(base + "uploads.csv", _csv(ups, ["id", "kind", "filename", "status", "rows", "uploaded_at"]))
            al = [{"id": a.id, "kind": a.kind, "severity": a.severity, "title": a.title, "body": a.body, "amount_rub": _num(a.amount_rub),
                   "created_at": _iso(a.created_at), "read_at": _iso(a.read_at)} for a in db.scalars(select(Alert).where(Alert.business_id == b.id))]
            z.writestr(base + "alerts.csv", _csv(al, ["id", "kind", "severity", "title", "body", "amount_rub", "created_at", "read_at"]))
            ac = [{"id": a.id, "rule_id": a.rule_id, "category": a.category, "title": a.title, "status": a.status,
                   "effect_rub": _num(a.effect_rub), "due": _iso(a.due), "created_at": _iso(a.created_at)}
                  for a in db.scalars(select(Action).where(Action.business_id == b.id))]
            z.writestr(base + "actions.csv", _csv(ac, ["id", "rule_id", "category", "title", "status", "effect_rub", "due", "created_at"]))
            rp = [{"id": r.id, "period": _iso(r.period), "status": r.status, "pages": r.pages, "created_at": _iso(r.created_at)}
                  for r in db.scalars(select(Report).where(Report.business_id == b.id))]
            z.writestr(base + "reports.csv", _csv(rp, ["id", "period", "status", "pages", "created_at"]))
        audit = [{"at": _iso(a.at), "action": a.action, "object": a.object} for a in db.scalars(
            select(AuditLog).where(AuditLog.user_id == user.id).order_by(AuditLog.at))]
        z.writestr("audit.csv", _csv(audit, ["at", "action", "object"]))
        z.writestr("README.txt", "Выгрузка данных CiVion (152-ФЗ). JSON и CSV в кодировке UTF-8. Загруженные вами исходные файлы "
                                 "(1С, ОФД, выписки) в выгрузку не входят: они у вас есть, а на сервере хранятся в зашифрованном виде.\n")
    from api.auth import _audit
    _audit(db, "data_export", client_ip(request), user.id, None)
    db.commit()
    return Response(out.getvalue(), media_type="application/zip", headers={
        "Content-Disposition": 'attachment; filename="civion_my_data.zip"', "Cache-Control": "no-store"})


def _num(v):
    return None if v is None else float(v)


class TourIn(BaseModel):
    done: bool = True


@router.post("/tour", summary="Отметить тур по приложению пройденным или сбросить", dependencies=[Depends(require_csrf)])
def tour(body: TourIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "guest":
        user.tour_done_at = datetime.now(UTC) if body.done else None
        db.commit()
    return {"ok": True, "tour_done": bool(body.done)}
