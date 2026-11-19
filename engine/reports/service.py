"""Отчёты бизнеса: постановка задач, генерация PDF, список. Файлы: reports/business/<business_id>/<имя>.pdf (папку можно
сменить через CIVION_REPORTS_DIR). Скачивает файл только владелец бизнеса (см. api/reports.py), имя файла в запросе не принимается."""

from __future__ import annotations

import logging
import os
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import Business, BusinessSeries, Report
from engine.business import jobs
from engine.config import REPORTS_DIR

log = logging.getLogger("reports")


def reports_dir() -> Path:
    return Path(os.environ.get("CIVION_REPORTS_DIR") or (REPORTS_DIR / "business"))


def report_path(business_id: int, filename: str) -> Path:
    return reports_dir() / str(int(business_id)) / Path(filename).name


def _month_first(d: date) -> date:
    return date(d.year, d.month, 1)


def enqueue(db: Session, business_id: int, period: date | None = None) -> Report:
    """Создать запись «в очереди» и поставить задачу monthly_report. Повторный запрос, пока отчёт за месяц готовится, не плодит записи."""
    period = _month_first(period or date.today())
    rep = db.scalar(select(Report).where(Report.business_id == business_id, Report.period == period, Report.status == "queued"))
    if rep is None:
        rep = Report(business_id=business_id, period=period, status="queued")
        db.add(rep)
        db.commit()
    jobs.enqueue(db, "monthly_report", {"business_id": business_id, "report_id": rep.id}, dedupe=True)
    return rep


def generate(db: Session, report_id: int, today: date | None = None) -> Report:
    """Собрать данные, отрисовать шаблон, напечатать PDF. Ошибка записывается в отчёт (status=failed) и пробрасывается."""
    from engine.reports import data, pdf, render
    rep = db.get(Report, report_id)
    if rep is None:
        raise LookupError(f"отчёт {report_id} не найден")
    biz = db.get(Business, rep.business_id)
    if biz is None:
        raise LookupError("бизнес отчёта удалён")
    try:
        d = data.collect(db, biz, today)
        d["period"] = rep.period
        html = render.render_html(d)
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        name = f"civion_report_{rep.period:%Y-%m}_{stamp}.pdf"
        out = report_path(biz.id, name)
        with tempfile.TemporaryDirectory(prefix="civion-report-") as tmp:
            src = Path(tmp) / "report.html"
            src.write_text(html, encoding="utf-8")
            pages = pdf.html_to_pdf(src, out)
        rep.status, rep.filename, rep.size_bytes, rep.pages, rep.error = "ready", name, out.stat().st_size, pages, None
        rep.finished_at = datetime.now(UTC)
        db.commit()
        log.info("report_ready  business=%s id=%s pages=%s bytes=%s", biz.id, rep.id, pages, rep.size_bytes)
    except Exception as e:      # noqa: BLE001
        db.rollback()
        rep = db.get(Report, report_id)
        rep.status, rep.error, rep.finished_at = "failed", f"{type(e).__name__}: {e}"[:1000], datetime.now(UTC)
        db.commit()
        raise
    return rep


def remove_files(business_id: int) -> None:
    import shutil
    shutil.rmtree(reports_dir() / str(int(business_id)), ignore_errors=True)


def report_out(r: Report) -> dict:
    return {"id": r.id, "business_id": r.business_id, "period": r.period.isoformat(), "status": r.status, "pages": r.pages,
            "size_bytes": r.size_bytes, "error": r.error if r.status == "failed" else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "finished_at": r.finished_at.isoformat() if r.finished_at else None}


def enqueue_monthly(db: Session, today: date | None = None) -> int:
    """Ночной проход: в первые дни месяца поставить отчёт каждому бизнесу с данными, если за этот месяц отчёта ещё нет."""
    today = today or date.today()
    if today.day > 5:
        return 0
    period = _month_first(today)
    have = set(db.scalars(select(Report.business_id).where(Report.period == period)))
    n = 0
    for bid in db.scalars(select(Business.id).where(Business.is_demo.is_(False))):
        if bid in have:
            continue
        if db.scalar(select(BusinessSeries.id).where(BusinessSeries.business_id == bid).limit(1)) is None:
            continue
        enqueue(db, bid, period)
        n += 1
    return n


@jobs.handler("monthly_report")
def _job(db: Session, payload: dict) -> None:
    rid = payload.get("report_id")
    if rid is None:
        rep = enqueue(db, int(payload["business_id"]))
        rid = rep.id
    generate(db, int(rid))
