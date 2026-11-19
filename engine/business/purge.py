"""Полное удаление данных бизнеса вне операционной базы: файлы загрузок, сохранённые прогнозы, оценки событий, PDF-отчёты.
Строки операционной базы (ряды, загрузки, действия, алерты, отчёты) удаляются каскадом при удалении бизнеса."""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import Business, Upload

log = logging.getLogger("business.purge")


def purge_external(db: Session, biz: Business) -> None:
    """Удалить всё, что лежит в файлах и в DuckDB. Вызывать до удаления строки бизнеса."""
    from engine.business import storage, store
    from engine.events import store as events_store
    from engine.reports import service as reports_service
    for up in db.scalars(select(Upload).where(Upload.business_id == biz.id)):
        storage.remove(biz.id, up.sha256, storage.ext_of(up.filename))
    try:
        store.clear(biz.id)
    except Exception as e:      # noqa: BLE001  хранилище может быть недоступно – остальное всё равно удаляем
        log.warning("purge_forecasts_failed  business=%s %s", biz.id, e)
    try:
        events_store.replace_scores(biz.id, [])
    except Exception as e:      # noqa: BLE001
        log.warning("purge_event_scores_failed  business=%s %s", biz.id, e)
    reports_service.remove_files(biz.id)
    try:
        storage.uploads_dir().joinpath(str(biz.id)).rmdir()       # пустая папка бизнеса
    except OSError:
        pass
