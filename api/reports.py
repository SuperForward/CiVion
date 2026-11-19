"""Ежемесячные PDF-отчёты (этап 10). Доступ – только владельцу бизнеса и администратору (демо-бизнес отчётов не отдаёт).

GET  /api/businesses/{id}/reports          список отчётов бизнеса
POST /api/businesses/{id}/reports          заказать отчёт за текущий месяц (готовит воркер, не больше 5 в сутки на бизнес)
GET  /api/reports/{report_id}/download     скачать PDF"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.auth import _audit, client_ip, current_user, get_db
from api.businesses import csrf_unsafe
from db.models import Business, Report, User
from engine.reports import service

router = APIRouter(prefix="/api", tags=["отчёты"], dependencies=[Depends(csrf_unsafe)])
DAILY_LIMIT = 5


def _own(db: Session, user: User, business_id: int) -> Business:
    biz = db.get(Business, business_id)
    if biz is None or (user.role != "admin" and biz.user_id != user.id) or (biz.is_demo and user.role != "admin"):
        raise HTTPException(404, "Бизнес не найден.")
    return biz


@router.get("/businesses/{business_id}/reports", summary="Отчёты бизнеса")
def list_reports(business_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    biz = _own(db, user, business_id)
    rows = db.scalars(select(Report).where(Report.business_id == biz.id).order_by(Report.id.desc()).limit(60)).all()
    return {"items": [service.report_out(r) for r in rows]}


@router.post("/businesses/{business_id}/reports", status_code=202, summary="Заказать PDF-отчёт за текущий месяц")
def create_report(business_id: int, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    biz = _own(db, user, business_id)
    since = datetime.now(UTC) - timedelta(days=1)
    n = db.scalar(select(func.count()).select_from(Report).where(Report.business_id == biz.id, Report.created_at >= since)) or 0
    if n >= DAILY_LIMIT:
        raise HTTPException(429, f"Не больше {DAILY_LIMIT} отчётов в сутки на один бизнес. Попробуйте завтра.")
    rep = service.enqueue(db, biz.id)
    _audit(db, "report_request", client_ip(request), user.id, f"{biz.id}:{rep.id}")
    db.commit()
    return service.report_out(rep)


@router.get("/reports/{report_id}/download", summary="Скачать PDF-отчёт")
def download(report_id: int, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    rep = db.get(Report, report_id)
    if rep is None:
        raise HTTPException(404, "Отчёт не найден.")
    biz = _own(db, user, rep.business_id)
    if rep.status != "ready" or not rep.filename:
        raise HTTPException(409, "Отчёт ещё не готов.")
    path = service.report_path(biz.id, rep.filename)
    if not path.exists():
        raise HTTPException(404, "Файл отчёта не найден. Закажите отчёт заново.")
    _audit(db, "report_download", client_ip(request), user.id, f"{biz.id}:{rep.id}")
    db.commit()
    return FileResponse(path, media_type="application/pdf", filename=f"CiVion_report_{rep.period:%Y-%m}.pdf",
                        headers={"Cache-Control": "no-store"})
