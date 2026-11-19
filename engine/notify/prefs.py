"""Настройки уведомлений: значения по умолчанию, проверка, тихие часы."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from db.models import NotificationPref

KINDS = {"advice": "Рекомендации и план действий", "event": "События и новости", "tax": "Налоги и законы"}
CHANNELS = ("in_app", "email", "telegram")
FREQUENCIES = {"instant": "сразу", "daily": "раз в день (сводка)", "weekly": "раз в неделю (сводка)"}
DIGEST_HOUR = 9               # сводка уходит не раньше 9:00 по местному времени пользователя
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def kind_group(kind: str) -> str:
    """Вид сообщения для настроек: все налоговые сигналы (tax_switch, tax_threshold…) – «tax»."""
    return "tax" if kind.startswith("tax") else kind


def defaults() -> dict:
    return {"channels": {"in_app": True, "email": False, "telegram": False}, "frequency": "daily",
            "quiet_from": None, "quiet_to": None, "tz_offset_min": 180, "kinds": list(KINDS)}


def get_or_create(db: Session, user_id: int) -> NotificationPref:
    p = db.get(NotificationPref, user_id)
    if p is None:
        d = defaults()
        p = NotificationPref(user_id=user_id, channels=d["channels"], frequency=d["frequency"], tz_offset_min=d["tz_offset_min"],
                             kinds=d["kinds"])
        db.add(p)
        db.flush()
    return p


class PrefError(ValueError):
    pass


def apply(p: NotificationPref, data: dict) -> None:
    """Применить поля из запроса (только переданные); неверное значение – PrefError с текстом для пользователя."""
    if "channels" in data and data["channels"] is not None:
        ch = data["channels"]
        if not isinstance(ch, dict) or set(ch) - set(CHANNELS):
            raise PrefError("Каналы: допустимы in_app, email, telegram.")
        cur = dict(p.channels or {})
        for k, v in ch.items():
            cur[k] = bool(v)
        if cur.get("telegram") and not p.telegram_chat_id:
            raise PrefError("Сначала привяжите Telegram: получите код и отправьте его боту.")
        p.channels = cur
    if "frequency" in data and data["frequency"] is not None:
        if data["frequency"] not in FREQUENCIES:
            raise PrefError("Частота: сразу, раз в день или раз в неделю.")
        p.frequency = data["frequency"]
    for key in ("quiet_from", "quiet_to"):
        if key in data:
            v = (data[key] or "").strip() or None
            if v is not None and not HHMM.match(v):
                raise PrefError("Тихие часы: время в формате ЧЧ:ММ, например 22:00.")
            setattr(p, key, v)
    if "tz_offset_min" in data and data["tz_offset_min"] is not None:
        v = data["tz_offset_min"]
        if not isinstance(v, int) or isinstance(v, bool) or not -720 <= v <= 840:
            raise PrefError("Часовой пояс: смещение от UTC в минутах, от -720 до 840.")
        p.tz_offset_min = v
    if "kinds" in data and data["kinds"] is not None:
        ks = data["kinds"]
        if not isinstance(ks, list) or set(ks) - set(KINDS):
            raise PrefError("Виды уведомлений: advice, event, tax.")
        p.kinds = [k for k in KINDS if k in ks]
    p.updated_at = datetime.now(UTC)


def local_time(p: NotificationPref, now: datetime) -> datetime:
    return now + timedelta(minutes=p.tz_offset_min or 0)


def in_quiet(p: NotificationPref, now: datetime) -> bool:
    """Сейчас тихие часы пользователя (интервал может переходить через полночь, например 22:00–08:00)."""
    if not p.quiet_from or not p.quiet_to or p.quiet_from == p.quiet_to:
        return False
    t = local_time(p, now).strftime("%H:%M")
    a, b = p.quiet_from, p.quiet_to
    return (a <= t < b) if a < b else (t >= a or t < b)


def kind_enabled(p: NotificationPref, kind: str) -> bool:
    g = kind_group(kind)
    return g not in KINDS or g in (p.kinds or [])


def public(p: NotificationPref, bot_enabled: bool, bot_username: str | None) -> dict:
    return {"channels": {c: bool((p.channels or {}).get(c, c == "in_app")) for c in CHANNELS}, "frequency": p.frequency,
            "quiet_from": p.quiet_from, "quiet_to": p.quiet_to, "tz_offset_min": p.tz_offset_min, "kinds": list(p.kinds or []),
            "available_kinds": KINDS, "frequencies": FREQUENCIES,
            "telegram": {"bot_enabled": bot_enabled, "linked": bool(p.telegram_chat_id), "bot_username": bot_username}}
