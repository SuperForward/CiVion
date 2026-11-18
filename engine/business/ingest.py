"""Загрузка файла: проверки, шифрованное хранение, запись Upload и задачи parse_upload; разбор и запись рядов; удаление."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from engine.business import jobs, storage
from engine.business.parsers import KINDS, ParseError, detect_kind, parse
from db.models import Business, BusinessProfile, BusinessSeries, Upload

log = logging.getLogger("business.ingest")


class UploadRejected(Exception):
    """Файл отклонён: status – HTTP-код, message – объяснение по-русски."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def validate_file(filename: str, size: int) -> str:
    """Проверка типа и размера. -> расширение. Лимит 20 МБ, типы .xlsx / .csv / .txt."""
    ext = storage.ext_of(filename or "")
    if ext not in storage.ALLOWED_EXT:
        raise UploadRejected(415, "Неподходящий тип файла. Загрузите таблицу .xlsx, .csv или выписку 1С в .txt.")
    if size > storage.MAX_BYTES:
        raise UploadRejected(413, f"Файл слишком большой ({size / 1024 / 1024:.1f} МБ). Максимум 20 МБ.")
    if size == 0:
        raise UploadRejected(422, "Файл пустой.")
    return ext


def create_upload(db: Session, business: Business, filename: str, data: bytes, kind: str | None = None) -> tuple[Upload, bool]:
    """Сохранить файл и поставить разбор в очередь. -> (загрузка, это_повтор). Тот же sha256 у того же бизнеса –
    возвращается прежняя загрузка, повторной обработки нет."""
    ext = validate_file(filename, len(data))
    sha = storage.sha256_hex(data)
    existing = db.scalar(select(Upload).where(Upload.business_id == business.id, Upload.sha256 == sha))
    if existing is not None:
        return existing, True
    if kind in (None, "", "auto"):
        kind = detect_kind(data, ext)
        if kind is None:
            raise UploadRejected(422, "Не удалось определить тип файла. Используйте шаблон из раздела «Мои данные», "
                                      "выписку 1С (1CClientBankExchange) или выгрузку чеков ОФД.")
    elif kind not in KINDS:
        raise UploadRejected(422, f"Неизвестный тип файла «{kind}».")
    storage.save(business.id, sha, ext, data)
    up = Upload(business_id=business.id, kind=kind, filename=(filename or "файл")[:512], sha256=sha, status="new",
                rows=0, errors=[], meta={}, size_bytes=len(data))
    db.add(up)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        dup = db.scalar(select(Upload).where(Upload.business_id == business.id, Upload.sha256 == sha))
        if dup is not None:
            return dup, True
        raise
    jobs.enqueue(db, "parse_upload", {"upload_id": up.id})
    return up, False


def upsert_series(db: Session, business_id: int, upload_id: int, series: dict[tuple[str, date], float]) -> int:
    existing = {(r.metric, r.period): r for r in db.scalars(select(BusinessSeries).where(BusinessSeries.business_id == business_id))}
    n = 0
    for (metric, period), value in series.items():
        row = existing.get((metric, period))
        if row is None:
            db.add(BusinessSeries(business_id=business_id, metric=metric, period=period, value=Decimal(str(round(value, 2))),
                                  upload_id=upload_id))
        else:
            row.value = Decimal(str(round(value, 2)))
            row.upload_id = upload_id
        n += 1
    return n


def process_upload(db: Session, upload_id: int) -> None:
    """Разобрать файл: ряды – в business_series, остаток – в профиль, статус и ошибки – в uploads."""
    up = db.get(Upload, upload_id)
    if up is None:
        return
    up.status = "processing"
    db.commit()
    ext = storage.ext_of(up.filename) if storage.ext_of(up.filename) in storage.ALLOWED_EXT else ".csv"
    try:
        data = storage.load(up.business_id, up.sha256, ext)
    except storage.StorageError as e:
        up.status, up.errors = "failed", [{"row": None, "column": None, "message": str(e)}]
        db.commit()
        return
    from engine.business.fx import make_lookup
    try:
        res = parse(up.kind, data, ext, fx=make_lookup())
    except ParseError as e:
        up.status, up.errors = "failed", [{"row": None, "column": None, "message": str(e)}]
        db.commit()
        return
    up.errors, up.meta, up.rows = res.errors, res.meta, res.rows
    if res.rows == 0:
        up.status = "failed"
        db.commit()
        return
    # повторная загрузка того же типа за те же месяцы заменяет значения (ключ business_id + metric + period)
    upsert_series(db, up.business_id, up.id, res.series)
    if res.cash:
        prof = db.get(BusinessProfile, up.business_id)
        if prof is None:
            prof = BusinessProfile(business_id=up.business_id, purchase_ccy={}, cost_shares={}, credit={})
            db.add(prof)
        at = res.cash["at"]
        if prof.cash_balance_at is None or at >= prof.cash_balance_at:
            prof.cash_balance = Decimal(str(round(res.cash["balance"], 2)))
            prof.cash_balance_at = at
    up.status = "parsed"
    db.commit()
    jobs.enqueue(db, "business_forecast", {"business_id": up.business_id}, dedupe=True)


def delete_upload(db: Session, up: Upload) -> None:
    """Удалить загрузку: её ряды, файл и строку; прогноз пересчитывается."""
    bid, sha, ext = up.business_id, up.sha256, storage.ext_of(up.filename)
    db.execute(delete(BusinessSeries).where(BusinessSeries.business_id == bid, BusinessSeries.upload_id == up.id))
    db.delete(up)
    db.commit()
    storage.remove(bid, sha, ext)
    jobs.enqueue(db, "business_forecast", {"business_id": bid}, dedupe=True)


def utcnow() -> datetime:
    return datetime.now(UTC)
