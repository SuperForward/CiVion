"""Telegram-бот через обычный Bot API по HTTPS (requests). Токен – только из окружения TELEGRAM_BOT_TOKEN.

Без токена бот выключен: отправка молча пропускается, привязка недоступна, `python -m worker telegram` сообщает об этом и выходит.
Привязка: в настройках пользователь получает одноразовый код (15 минут) и отправляет боту `/start <код>`;
шаг воркера (long-poll getUpdates) находит код и сохраняет chat_id. Команда `/stop` отвязывает чат.
Токен входит в адрес запроса, поэтому в ошибки и логи он не попадает: исключения requests заменяются на TelegramError без адреса."""

from __future__ import annotations

import hashlib
import logging
import os
import secrets
import threading
from datetime import UTC, datetime, timedelta

import requests
from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import NotificationPref

log = logging.getLogger("notify.telegram")
CODE_TTL = timedelta(minutes=15)
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
OFFSET_KEY = "telegram_bot_offset"
MAX_TEXT = 4000


class TelegramError(RuntimeError):
    pass


def token() -> str:
    return os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()


def enabled() -> bool:
    return bool(token())


def bot_username() -> str | None:
    return os.environ.get("TELEGRAM_BOT_USERNAME", "").strip().lstrip("@") or None


def _base() -> str:
    return os.environ.get("TELEGRAM_API_BASE", "https://api.telegram.org").rstrip("/")


def _call(method: str, payload: dict, timeout: float = 15) -> dict:
    if not enabled():
        raise TelegramError("Telegram-бот не настроен (нет TELEGRAM_BOT_TOKEN).")
    try:
        r = requests.post(f"{_base()}/bot{token()}/{method}", json=payload, timeout=timeout)
        data = r.json()
    except requests.RequestException as e:
        raise TelegramError(f"Bot API недоступен ({type(e).__name__}).") from None
    except ValueError:
        raise TelegramError("Bot API вернул не JSON.") from None
    if not data.get("ok"):
        raise TelegramError(f"Bot API отказал: {str(data.get('description', 'неизвестная ошибка'))[:200]}")
    return data


def send_message(chat_id: str | int, text: str) -> None:
    _call("sendMessage", {"chat_id": chat_id, "text": text[:MAX_TEXT], "disable_web_page_preview": True})


def get_updates(offset: int | None, timeout: int = 25) -> list[dict]:
    payload: dict = {"timeout": timeout, "allowed_updates": ["message"]}
    if offset is not None:
        payload["offset"] = offset
    return _call("getUpdates", payload, timeout=timeout + 10).get("result", [])


# ---------------------------------------------------------------- привязка

def _hash(code: str) -> str:
    return hashlib.sha256(code.strip().upper().encode()).hexdigest()


def new_link_code(db: Session, p: NotificationPref, now: datetime | None = None) -> tuple[str, datetime]:
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    p.telegram_code_hash = _hash(code)
    p.telegram_code_expires = (now or datetime.now(UTC)) + CODE_TTL
    return code, p.telegram_code_expires


def _aware(dt: datetime | None) -> datetime | None:
    return None if dt is None else (dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt)


def unlink(p: NotificationPref) -> None:
    p.telegram_chat_id = None
    p.telegram_code_hash = None
    p.telegram_code_expires = None
    p.channels = {**(p.channels or {}), "telegram": False}


def _reply(chat_id: str, text: str) -> None:
    try:
        send_message(chat_id, text)
    except TelegramError as e:
        log.warning("telegram_reply_failed  %s", e)


def handle_update(db: Session, upd: dict, now: datetime | None = None) -> str | None:
    """Разобрать одно обновление. -> 'linked' / 'unlinked' / None."""
    now = now or datetime.now(UTC)
    msg = upd.get("message") or {}
    chat = msg.get("chat") or {}
    text = (msg.get("text") or "").strip()
    if chat.get("type") != "private" or not text.startswith("/"):
        return None
    chat_id = str(chat.get("id"))
    cmd, _, arg = text.partition(" ")
    cmd = cmd.split("@")[0].lower()
    if cmd == "/start":
        code = arg.strip()
        if not code:
            _reply(chat_id, "Это бот CiVion. Чтобы получать уведомления, откройте «Настройки» в приложении, нажмите "
                            "«Привязать Telegram» и отправьте сюда команду /start с кодом.")
            return None
        p = db.scalar(select(NotificationPref).where(NotificationPref.telegram_code_hash == _hash(code)))
        if p is None or _aware(p.telegram_code_expires) is None or _aware(p.telegram_code_expires) <= now:
            _reply(chat_id, "Код не подошёл или устарел. Получите новый код в настройках CiVion.")
            return None
        for other in db.scalars(select(NotificationPref).where(NotificationPref.telegram_chat_id == chat_id)):
            if other.user_id != p.user_id:
                unlink(other)               # один чат – один аккаунт
        p.telegram_chat_id = chat_id
        p.telegram_code_hash = None
        p.telegram_code_expires = None
        db.commit()
        _reply(chat_id, "Готово: Telegram привязан. Уведомления CiVion будут приходить сюда. Отвязать – команда /stop.")
        return "linked"
    if cmd == "/stop":
        p = db.scalar(select(NotificationPref).where(NotificationPref.telegram_chat_id == chat_id))
        if p is not None:
            unlink(p)
            db.commit()
            _reply(chat_id, "Telegram отвязан от аккаунта CiVion. Уведомления сюда больше не приходят.")
            return "unlinked"
    return None


def poll_once(db: Session, timeout: int = 0) -> dict:
    """Один запрос getUpdates и разбор обновлений. Смещение хранится в журнале воркера (meta)."""
    from engine import store
    raw = store.get_meta(OFFSET_KEY)
    offset = int(raw) if raw and raw.lstrip("-").isdigit() else None
    updates = get_updates(offset, timeout=timeout)
    linked = unlinked = 0
    for u in updates:
        r = handle_update(db, u)
        linked += r == "linked"
        unlinked += r == "unlinked"
    if updates:
        store.set_meta(OFFSET_KEY, str(max(int(u["update_id"]) for u in updates) + 1))
    return {"updates": len(updates), "linked": linked, "unlinked": unlinked}


def loop(stop: threading.Event | None = None, timeout: int = 25) -> None:
    """Long-poll цикл воркера: python -m worker telegram."""
    import time

    from db.session import SessionLocal
    stop = stop or threading.Event()
    if not enabled():
        log.warning("telegram_disabled  TELEGRAM_BOT_TOKEN не задан – бот выключен")
        return
    log.info("telegram_loop_start")
    while not stop.is_set():
        db = SessionLocal()
        try:
            poll_once(db, timeout=timeout)
        except TelegramError as e:
            log.warning("telegram_poll_failed  %s", e)
            stop.wait(10)
        except Exception:      # noqa: BLE001
            log.exception("telegram_loop_error")
            stop.wait(10)
        finally:
            db.close()
        time.sleep(0.2)
    log.info("telegram_loop_stop")
