"""Рассылка уведомлений по алертам (таблица alerts): письма и Telegram, мгновенно или сводкой раз в день / неделю.

Правила:
- алерт уходит в канал не больше одного раза (notification_deliveries: alert_id + user + channel);
- одинаковый по виду и заголовку алерт в тот же канал в течение 24 часов считается повтором (status = dup, не отправляется);
- ограничение частоты: не больше N мгновенных сообщений на пользователя в канал за час (остальные ждут следующего прохода,
  алерты старше 3 суток не рассылаются);
- тихие часы: мгновенные сообщения и сводки откладываются до их конца;
- сводка (HTML + текст): раз в день после 9:00 по местному времени пользователя, раз в неделю – по понедельникам;
- алерты демо-бизнеса не рассылаются.
Запуск: задача очереди notify_dispatch (каждые 5 минут), вручную – `python -m worker notify`."""

from __future__ import annotations

import hashlib
import logging
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.mailer import Mailer, get_mailer
from db.models import Alert, Business, NotificationDelivery, NotificationPref, User
from engine.business import jobs
from engine.notify import prefs as P
from engine.notify import telegram as TG

log = logging.getLogger("notify.dispatch")
MAX_AGE = timedelta(days=3)
DEDUPE_WINDOW = timedelta(hours=24)
SEVERITY_RU = {"high": "важно", "warn": "внимание", "info": "к сведению"}
KIND_RU = {"advice": "Рекомендация", "event": "Событие", "tax": "Налоги"}

_env = Environment(loader=FileSystemLoader(Path(__file__).parent / "templates"), autoescape=select_autoescape(["html", "j2"]),
                   trim_blocks=True, lstrip_blocks=True)


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(dt: datetime | None) -> datetime | None:
    return None if dt is None else (dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt)


def _rate_limit(channel: str) -> int:
    default = {"email": 5, "telegram": 10}.get(channel, 5)
    try:
        return int(os.environ.get(f"CIVION_NOTIFY_RATE_{channel.upper()}", default))
    except ValueError:
        return default


def _public_url() -> str:
    return os.environ.get("CIVION_PUBLIC_URL", "http://localhost:3000").rstrip("/")


def _rub(v) -> str:
    return f"{abs(float(v)):,.0f}".replace(",", " ") + " ₽"


def _item(a: Alert, biz_name: str) -> dict:
    g = P.kind_group(a.kind)
    return {"id": a.id, "kind": KIND_RU.get(g, "Сигнал"), "severity": SEVERITY_RU.get(a.severity, a.severity), "title": a.title,
            "body": a.body or "", "amount": _rub(a.amount_rub) if a.amount_rub else "", "action": a.action or "", "business": biz_name}


def _dedupe_key(user_id: int, channel: str, a: Alert) -> str:
    return hashlib.sha1(f"{user_id}|{channel}|{a.kind}|{a.title}".encode()).hexdigest()


# ---------------------------------------------------------------- тексты

def instant_message(item: dict) -> tuple[str, str]:
    """-> (тема письма, текст). Тот же текст идёт в Telegram."""
    lines = [f"{item['kind']} ({item['severity']}): {item['title']}"]
    if item["body"]:
        lines += ["", item["body"]]
    if item["amount"]:
        lines.append(f"Оценка эффекта: около {item['amount']}.")
    if item["action"]:
        lines.append(item["action"])
    lines += ["", f"Бизнес: {item['business']}", f"Открыть: {_public_url()}/app/notifications",
              f"Настроить уведомления: {_public_url()}/app/settings"]
    return f"CiVion: {item['title']}"[:150], "\n".join(lines)


def render_digest(items: list[dict], period: str, user_email: str) -> tuple[str, str, str]:
    """-> (тема, текст, html) сводки."""
    ctx = {"items": items, "period": period, "email": user_email, "app_url": _public_url(), "n": len(items)}
    subject = f"CiVion: сводка {period} – {len(items)} {_plural(len(items))}"
    return subject, _env.get_template("digest.txt.j2").render(**ctx), _env.get_template("digest.html.j2").render(**ctx)


def _plural(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "сигнал"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "сигнала"
    return "сигналов"


# ---------------------------------------------------------------- проход

def _digest_due(p: NotificationPref, now: datetime) -> bool:
    loc = P.local_time(p, now)
    if loc.hour < P.DIGEST_HOUR:
        return False
    last = _aware(p.last_digest_at)
    if p.frequency == "weekly":
        return loc.weekday() == 0 and (last is None or now - last > timedelta(days=6))
    return last is None or P.local_time(p, last).date() < loc.date()


def _pending(db: Session, user: User, p: NotificationPref, channel: str, now: datetime) -> list[tuple[Alert, str]]:
    sent = set(db.scalars(select(NotificationDelivery.alert_id).where(
        NotificationDelivery.user_id == user.id, NotificationDelivery.channel == channel)))
    q = (select(Alert, Business.name).join(Business, Business.id == Alert.business_id)
         .where(Business.user_id == user.id, Business.is_demo.is_(False), Alert.done_at.is_(None),
                Alert.created_at >= now - MAX_AGE).order_by(Alert.created_at, Alert.id))
    return [(a, n) for a, n in db.execute(q).all() if a.id not in sent and P.kind_enabled(p, a.kind)]


def _is_dup(db: Session, user_id: int, key: str, now: datetime) -> bool:
    return db.scalar(select(NotificationDelivery.id).where(
        NotificationDelivery.user_id == user_id, NotificationDelivery.dedupe_key == key, NotificationDelivery.status == "sent",
        NotificationDelivery.at >= now - DEDUPE_WINDOW).limit(1)) is not None


def _record(db: Session, user_id: int, a: Alert, channel: str, status: str, mode: str, key: str, now: datetime) -> None:
    db.add(NotificationDelivery(user_id=user_id, alert_id=a.id, channel=channel, status=status, mode=mode, dedupe_key=key, at=now))


def _sent_last_hour(db: Session, user_id: int, channel: str, now: datetime) -> int:
    return len(db.scalars(select(NotificationDelivery.id).where(
        NotificationDelivery.user_id == user_id, NotificationDelivery.channel == channel, NotificationDelivery.status == "sent",
        NotificationDelivery.at >= now - timedelta(hours=1))).all())


def _deliver(channel: str, user: User, p: NotificationPref, subject: str, text: str, html: str | None, mailer: Mailer) -> None:
    if channel == "email":
        mailer.send(user.email, subject, text, html)
    else:
        TG.send_message(p.telegram_chat_id, text)


def _usable(p: NotificationPref, channel: str) -> bool:
    if not (p.channels or {}).get(channel):
        return False
    return bool(p.telegram_chat_id) and TG.enabled() if channel == "telegram" else True


def run(db: Session, now: datetime | None = None, mailer: Mailer | None = None) -> dict:
    """Один проход по всем пользователям. -> счётчики."""
    now = now or _now()
    mailer = mailer or get_mailer()
    stats = {"instant": 0, "digests": 0, "dup": 0, "failed": 0, "deferred_quiet": 0, "deferred_rate": 0}
    for p in db.scalars(select(NotificationPref)):
        user = db.get(User, p.user_id)
        if user is None or not user.is_active or user.role == "guest":
            continue
        channels = [c for c in ("email", "telegram") if _usable(p, c)]
        if not channels:
            continue
        quiet = P.in_quiet(p, now)
        digest_mode = p.frequency in ("daily", "weekly")
        due = digest_mode and not quiet and _digest_due(p, now)
        failed_before = stats["failed"]
        for ch in channels:
            pend = _pending(db, user, p, ch, now)
            if not pend:
                continue
            if quiet:
                stats["deferred_quiet"] += len(pend)
                continue
            if digest_mode:
                if due:
                    _send_digest(db, user, p, ch, pend, now, mailer, stats)
            else:
                _send_instant(db, user, p, ch, pend, now, mailer, stats)
        if due and stats["failed"] == failed_before:     # при сбое канала сводку повторим на следующем проходе
            p.last_digest_at = now
        db.commit()
    return stats


def _send_instant(db, user, p, ch, pend, now, mailer, stats) -> None:
    budget = _rate_limit(ch) - _sent_last_hour(db, user.id, ch, now)
    for a, biz_name in pend:
        key = _dedupe_key(user.id, ch, a)
        if _is_dup(db, user.id, key, now):
            _record(db, user.id, a, ch, "dup", "instant", key, now)
            stats["dup"] += 1
            continue
        if budget <= 0:
            stats["deferred_rate"] += 1
            continue
        subject, text = instant_message(_item(a, biz_name))
        try:
            _deliver(ch, user, p, subject, text, None, mailer)
        except Exception as e:      # noqa: BLE001  сбой канала не должен ронять остальных пользователей
            log.warning("notify_failed  user=%s channel=%s %s", user.id, ch, type(e).__name__)
            stats["failed"] += 1
            break
        _record(db, user.id, a, ch, "sent", "instant", key, now)
        db.commit()
        budget -= 1
        stats["instant"] += 1


def _send_digest(db, user, p, ch, pend, now, mailer, stats) -> None:
    seen: set[str] = set()
    items, rows = [], []
    for a, biz_name in pend:
        key = _dedupe_key(user.id, ch, a)
        if key in seen or _is_dup(db, user.id, key, now):
            _record(db, user.id, a, ch, "dup", "digest", key, now)
            stats["dup"] += 1
            continue
        seen.add(key)
        items.append(_item(a, biz_name))
        rows.append((a, key))
    if not items:
        db.commit()
        return
    period = P.local_time(p, now).strftime("%d.%m.%Y")
    subject, text, html = render_digest(items, period, user.email)
    try:
        _deliver(ch, user, p, subject, text, html, mailer)
    except Exception as e:      # noqa: BLE001
        log.warning("notify_digest_failed  user=%s channel=%s %s", user.id, ch, type(e).__name__)
        stats["failed"] += 1
        return
    for a, key in rows:
        _record(db, user.id, a, ch, "sent", "digest", key, now)
    db.commit()
    stats["digests"] += 1


@jobs.handler("notify_dispatch")
def _job(db: Session, payload: dict) -> None:
    log.info("notify_dispatch  %s", run(db))
