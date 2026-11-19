"""Очередь задач в таблице jobs: постановка, безопасный захват, повторы с задержкой, цикл воркера.

Статусы: queued -> running -> done | failed. Захват – условный UPDATE (status='queued' -> 'running'): два воркера
не возьмут одну задачу (выигрывает тот, у кого rowcount == 1). Ошибка обработчика: попытки < MAX_ATTEMPTS –
задача возвращается в queued с run_after = сейчас + 30 с × 2^(попытка−1) (30 с, 1 мин, 2 мин); иначе failed.
Задача, зависшая в running дольше STALE_AFTER (воркер упал), возвращается в очередь.
Запуск цикла: python -m worker jobs  (один проход: python -m worker jobs --once).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from db.models import Business, Job, Upload
from db.session import SessionLocal

log = logging.getLogger("business.jobs")

MAX_ATTEMPTS = 3
BACKOFF_BASE_S = 30
STALE_AFTER = timedelta(minutes=15)
NIGHTLY_EVERY = timedelta(hours=20)

Handler = Callable[[Session, dict], None]
HANDLERS: dict[str, Handler] = {}


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(dt: datetime | None) -> datetime | None:
    return None if dt is None else (dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt)


def handler(kind: str):
    def deco(fn: Handler) -> Handler:
        HANDLERS[kind] = fn
        return fn
    return deco


def enqueue(db: Session, kind: str, payload: dict, run_after: datetime | None = None, dedupe: bool = False) -> Job:
    """Поставить задачу. dedupe=True: если такая же (kind + payload) уже ждёт – вернуть её, а не создавать вторую."""
    if dedupe:
        for j in db.scalars(select(Job).where(Job.kind == kind, Job.status == "queued")):
            if j.payload == payload:
                return j
    j = Job(kind=kind, payload=payload, status="queued", run_after=run_after or _now())
    db.add(j)
    db.commit()
    return j


def claim_next(db: Session, now: datetime | None = None) -> Job | None:
    now = now or _now()
    db.execute(update(Job).where(Job.status == "running", Job.started_at < now - STALE_AFTER).values(status="queued"))
    db.commit()
    ids = db.scalars(select(Job.id).where(Job.status == "queued", Job.run_after <= now)
                     .order_by(Job.run_after, Job.id).limit(10)).all()
    for jid in ids:
        r = db.execute(update(Job).where(Job.id == jid, Job.status == "queued")
                       .values(status="running", started_at=now, attempts=Job.attempts + 1))
        db.commit()
        if r.rowcount == 1:
            db.expire_all()
            return db.get(Job, jid)
    return None


def _fail_side_effects(db: Session, job: Job) -> None:
    """Окончательный провал: загрузка не должна висеть в статусе «обрабатывается»."""
    if job.kind == "parse_upload":
        up = db.get(Upload, job.payload.get("upload_id"))
        if up is not None and up.status in ("new", "processing"):
            up.status = "failed"
            up.errors = [{"row": None, "column": None,
                          "message": "Не удалось обработать файл из-за внутренней ошибки. Попробуйте загрузить ещё раз."}]
            db.commit()


def run_job(db: Session, job: Job, now: datetime | None = None) -> bool:
    """Выполнить захваченную задачу; True – выполнена, False – ошибка (будет повтор или failed)."""
    now = now or _now()
    fn = HANDLERS.get(job.kind)
    try:
        if fn is None:
            raise LookupError(f"нет обработчика для задачи {job.kind}")
        fn(db, job.payload or {})
        db.commit()
        job.status, job.finished_at, job.error = "done", _now(), None
        db.commit()
        try:
            from engine.business import service
            service.clear_pulse_cache()        # задача изменила данные бизнеса (в том же процессе)
        except Exception:      # noqa: BLE001
            pass
        return True
    except Exception as e:      # noqa: BLE001  любая ошибка обработчика не должна убивать воркер
        db.rollback()
        log.exception("job_failed  id=%s kind=%s attempt=%s", job.id, job.kind, job.attempts)
        job = db.get(Job, job.id)
        job.error = f"{type(e).__name__}: {e}"[:2000]
        if job.attempts >= MAX_ATTEMPTS or fn is None:
            job.status, job.finished_at = "failed", _now()
            db.commit()
            _fail_side_effects(db, job)
        else:
            job.status = "queued"
            job.run_after = now + timedelta(seconds=BACKOFF_BASE_S * 2 ** (job.attempts - 1))
            db.commit()
        return False


def run_pending(max_jobs: int = 100, now: datetime | None = None) -> int:
    """Выполнить все готовые задачи (для тестов и одного прохода воркера). -> число выполненных попыток."""
    register_handlers()
    n = 0
    db = SessionLocal()
    try:
        while n < max_jobs:
            job = claim_next(db, now)
            if job is None:
                break
            run_job(db, job, now)
            n += 1
    finally:
        db.close()
    return n


def enqueue_nightly(db: Session, now: datetime | None = None) -> int:
    """Раз в сутки пересчитать прогноз каждого бизнеса, у которого есть данные (повтор не чаще NIGHTLY_EVERY)."""
    now = now or _now()
    recent = {j.payload.get("business_id") for j in db.scalars(
        select(Job).where(Job.kind == "business_forecast", Job.run_after > now - NIGHTLY_EVERY))}
    n = 0
    for bid in db.scalars(select(Business.id)):
        if bid not in recent:
            enqueue(db, "business_forecast", {"business_id": bid, "nightly": True}, dedupe=True)
            n += 1
    # налоги: пересчёт сигналов каждую ночь (правила или дата могли измениться) и проверка новых законов раз в сутки
    recent_tax = {j.payload.get("business_id") for j in db.scalars(
        select(Job).where(Job.kind == "tax_recompute", Job.run_after > now - NIGHTLY_EVERY))}
    for bid in db.scalars(select(Business.id)):
        if bid not in recent_tax:
            enqueue(db, "tax_recompute", {"business_id": bid, "nightly": True}, dedupe=True)
    recent_ev = {j.payload.get("business_id") for j in db.scalars(
        select(Job).where(Job.kind == "score_events", Job.run_after > now - timedelta(hours=2)))}
    for bid in db.scalars(select(Business.id)):
        if bid not in recent_ev:                       # лента событий обновляется каждый час: значимость пересчитываем не реже раза в 2 часа
            enqueue(db, "score_events", {"business_id": bid, "nightly": True}, dedupe=True)
    recent_adv = {j.payload.get("business_id") for j in db.scalars(
        select(Job).where(Job.kind == "advice_recompute", Job.run_after > now - NIGHTLY_EVERY))}
    for bid in db.scalars(select(Business.id)):
        if bid not in recent_adv:                      # рекомендации пересчитываются каждую ночь (сроки и сезон сдвигаются сами)
            enqueue(db, "advice_recompute", {"business_id": bid, "nightly": True}, dedupe=True)
    from engine.reports import service as reports_service
    reports_service.enqueue_monthly(db, now.date())          # ежемесячный PDF-отчёт: в первые дни месяца
    if db.scalar(select(Job.id).where(Job.kind == "admin_source_alert", Job.run_after > now - timedelta(hours=6)).limit(1)) is None:
        enqueue(db, "admin_source_alert", {}, dedupe=True)    # сообщение админу о сбоях источников (если настроен Telegram)
    if db.scalar(select(Job.id).where(Job.kind == "tax_law_watch", Job.run_after > now - NIGHTLY_EVERY).limit(1)) is None:
        enqueue(db, "tax_law_watch", {"months": 12}, dedupe=True)
    return n


def loop(poll: float = 2.0, stop: threading.Event | None = None, nightly: bool = True) -> None:
    stop = stop or threading.Event()
    last_nightly = last_notify = 0.0
    import time
    log.info("jobs_loop_start")
    while not stop.is_set():
        try:
            if nightly and time.time() - last_nightly > 3600:
                db = SessionLocal()
                try:
                    enqueue_nightly(db)
                finally:
                    db.close()
                last_nightly = time.time()
            if nightly and time.time() - last_notify > 300:
                db = SessionLocal()
                try:
                    enqueue(db, "notify_dispatch", {}, dedupe=True)        # рассылка уведомлений каждые 5 минут
                finally:
                    db.close()
                last_notify = time.time()
            done = run_pending(max_jobs=20)
        except Exception:       # noqa: BLE001
            log.exception("jobs_loop_error")
            done = 0
        if not done:
            stop.wait(poll)
    log.info("jobs_loop_stop")


def register_handlers() -> None:
    """Подключить обработчики (импорт нужен, чтобы декораторы сработали)."""
    from engine.business import service      # noqa: F401
    from engine.tax import service as tax_service      # noqa: F401  (tax_recompute, tax_law_watch)
    from engine.events import service as events_service      # noqa: F401  (score_events)
    from engine.advice import engine as advice_engine      # noqa: F401  (advice_recompute)
    from engine.notify import admin_alert, dispatch      # noqa: F401  (notify_dispatch, admin_source_alert)
    from engine.reports import service as reports_service      # noqa: F401  (monthly_report)
