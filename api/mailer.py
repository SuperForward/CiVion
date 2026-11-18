"""Отправка писем за интерфейсом. На этом этапе настоящая почта не отправляется:
письмо записывается файлом в logs/outbox/ (папку можно сменить через CIVION_OUTBOX_DIR).
Настройки SMTP появятся вместе с боевым отправителем (заглушки – в .env.example)."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Protocol

from engine.config import ROOT


class Mailer(Protocol):
    def send(self, to: str, subject: str, body: str) -> Path | None: ...


def outbox_dir() -> Path:
    return Path(os.environ.get("CIVION_OUTBOX_DIR") or ROOT / "logs" / "outbox")


class FileOutboxMailer:
    """Dev-отправитель: кладёт письмо в logs/outbox/<время>_<адресат>.txt."""

    def send(self, to: str, subject: str, body: str) -> Path:
        d = outbox_dir()
        d.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^a-z0-9._-]+", "_", to.lower())[:80]
        path = d / f"{time.strftime('%Y%m%d-%H%M%S')}_{time.time_ns() % 1_000_000:06d}_{safe}.txt"
        path.write_text(f"To: {to}\nSubject: {subject}\n\n{body}\n", encoding="utf-8")
        return path


def get_mailer() -> Mailer:
    return FileOutboxMailer()
