"""Отправка писем за интерфейсом.

Без SMTP_HOST (разработка) письмо записывается файлом в logs/outbox/ (папку можно сменить через CIVION_OUTBOX_DIR);
HTML-версия письма – рядом, файлом .html. С заданным SMTP_HOST письмо уходит по SMTP (STARTTLS на порту 587 или SSL
на 465): SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM берутся из окружения. Принудительно писать в файлы:
CIVION_MAIL=file."""

from __future__ import annotations

import logging
import os
import re
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from typing import Protocol

from engine.config import ROOT

log = logging.getLogger("api.mailer")


class Mailer(Protocol):
    def send(self, to: str, subject: str, body: str, html: str | None = None) -> Path | None: ...


def outbox_dir() -> Path:
    return Path(os.environ.get("CIVION_OUTBOX_DIR") or ROOT / "logs" / "outbox")


class FileOutboxMailer:
    """Dev-отправитель: кладёт письмо в logs/outbox/<время>_<адресат>.txt (и .html, если есть HTML-версия)."""

    def send(self, to: str, subject: str, body: str, html: str | None = None) -> Path:
        d = outbox_dir()
        d.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^a-z0-9._-]+", "_", to.lower())[:80]
        stem = f"{time.strftime('%Y%m%d-%H%M%S')}_{time.time_ns() % 1_000_000:06d}_{safe}"
        path = d / f"{stem}.txt"
        path.write_text(f"To: {to}\nSubject: {subject}\n\n{body}\n", encoding="utf-8")
        if html:
            (d / f"{stem}.html").write_text(html, encoding="utf-8")
        return path


class SmtpMailer:
    """Боевой отправитель по SMTP. Пароль берётся только из окружения."""

    def __init__(self) -> None:
        self.host = os.environ.get("SMTP_HOST", "").strip()
        self.port = int(os.environ.get("SMTP_PORT") or 587)
        self.user = os.environ.get("SMTP_USER", "").strip()
        self.password = os.environ.get("SMTP_PASSWORD", "")
        self.sender = os.environ.get("SMTP_FROM", "").strip() or self.user or "noreply@example.com"

    def send(self, to: str, subject: str, body: str, html: str | None = None) -> None:
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = self.sender, to, subject
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain=self.sender.rpartition("@")[2] or "civion.local")
        msg.set_content(body)
        if html:
            msg.add_alternative(html, subtype="html")
        ctx = ssl.create_default_context()
        if self.port == 465:
            with smtplib.SMTP_SSL(self.host, self.port, context=ctx, timeout=30) as s:
                self._login_send(s, msg)
        else:
            with smtplib.SMTP(self.host, self.port, timeout=30) as s:
                s.starttls(context=ctx)
                self._login_send(s, msg)

    def _login_send(self, s: smtplib.SMTP, msg: EmailMessage) -> None:
        if self.user:
            s.login(self.user, self.password)
        s.send_message(msg)


def get_mailer() -> Mailer:
    if os.environ.get("SMTP_HOST", "").strip() and os.environ.get("CIVION_MAIL", "").lower() != "file":
        return SmtpMailer()
    return FileOutboxMailer()
