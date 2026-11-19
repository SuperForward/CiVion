"""Сообщение администратору в Telegram: источник данных не обновляется дольше двух ожидаемых интервалов.

Работает, только если заданы TELEGRAM_BOT_TOKEN и ADMIN_TELEGRAM_CHAT_ID (оба из окружения). Об одном источнике
сообщаем не чаще раза в сутки (отметка в журнале воркера, meta)."""

from __future__ import annotations

import logging
import os
from datetime import datetime

import pandas as pd
from sqlalchemy.orm import Session

from engine.business import jobs
from engine.notify import telegram as TG

log = logging.getLogger("notify.admin")


def failing_sources(now: pd.Timestamp | None = None) -> list[dict]:
    """Источники в статусе failing/late, у которых последний удачный сбор был дольше 2 интервалов опроса назад."""
    from engine.sources import registry, status
    now = now or pd.Timestamp.now()
    every = {n: e.every_h for n, e in registry.entries().items()}
    out = []
    for r in status.rows(now):
        if r["status"] not in ("failing", "late"):
            continue
        ok = pd.Timestamp(r["last_success"]) if r["last_success"] else None
        limit = pd.Timedelta(hours=2 * every.get(r["source"], 24))
        if ok is None or now - ok > limit:
            out.append({"source": r["source"], "status": r["status"], "last_success": r["last_success"], "error": r["error"]})
    return out


def check_sources(now: pd.Timestamp | None = None, send=None) -> int:
    """-> число отправленных сообщений."""
    chat = os.environ.get("ADMIN_TELEGRAM_CHAT_ID", "").strip()
    if not chat or not TG.enabled():
        return 0
    from engine import store
    send = send or TG.send_message
    n = 0
    today = datetime.now().strftime("%Y-%m-%d")
    for s in failing_sources(now):
        key = f"admin_alert:{s['source']}"
        if store.get_meta(key) == today:
            continue
        text = (f"CiVion: источник {s['source']} не обновляется ({s['status']}). Последний успех: {s['last_success'] or 'не было'}."
                + (f" Ошибка: {s['error'][:200]}" if s["error"] else ""))
        try:
            send(chat, text)
        except TG.TelegramError as e:
            log.warning("admin_alert_failed  %s", e)
            continue
        store.set_meta(key, today)
        n += 1
    return n


@jobs.handler("admin_source_alert")
def _job(db: Session, payload: dict) -> None:
    log.info("admin_source_alert  sent=%s", check_sources())
