"""Telegram-каналы (Telethon). Выключен по умолчанию: нужны ключи приложения Telegram.

Ключи – только из окружения (см. .env.example): TELEGRAM_API_ID, TELEGRAM_API_HASH и TELEGRAM_SESSION (путь к
файлу уже авторизованной сессии Telethon). Интерактивный вход здесь не выполняется: нет сессии или она не
авторизована – SourceUnavailable. Сохраняется дата сообщения, канал, текст, обрезанный до 500 символов, и ссылка:
data/raw/telegram/<канал>.jsonl (без дублей по ссылке). Ряд для мониторинга свежести: telegram.count.<канал> –
число сообщений в день.
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import timezone
from pathlib import Path

import pandas as pd

from engine.sources.base import Context, FetchResult, Source, SourceUnavailable

LICENSE = "публичные каналы Telegram; сохраняются дата, ссылка и первые 500 символов текста для ссылки на источник"
MAX_TEXT = 500


def message_record(channel: str, msg) -> dict | None:
    """Сообщение Telethon (или любой объект с полями id, date, message) -> запись. Пустые и служебные пропускаются."""
    text = getattr(msg, "message", None) or getattr(msg, "text", None)
    when = getattr(msg, "date", None)
    mid = getattr(msg, "id", None)
    if not text or when is None or mid is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return {"date": when.astimezone(timezone.utc).isoformat(), "channel": channel,
            "text": " ".join(str(text).split())[:MAX_TEXT], "link": f"https://t.me/{channel}/{mid}"}


class TelegramSource(Source):
    name = "telegram"

    @staticmethod
    def credentials() -> tuple[int, str, str]:
        api_id, api_hash, session = (os.environ.get(k, "") for k in ("TELEGRAM_API_ID", "TELEGRAM_API_HASH",
                                                                      "TELEGRAM_SESSION"))
        if not (api_id.isdigit() and api_hash and session):
            raise SourceUnavailable("нет TELEGRAM_API_ID / TELEGRAM_API_HASH / TELEGRAM_SESSION в окружении")
        return int(api_id), api_hash, session

    def fetch(self, ctx: Context) -> FetchResult:
        api_id, api_hash, session = self.credentials()
        if not Path(session + ".session").exists() and not Path(session).exists():
            raise SourceUnavailable(f"файл сессии Telethon не найден: {session}")
        try:
            msgs = asyncio.run(self._download(api_id, api_hash, session, ctx))
        except SourceUnavailable:
            raise
        except Exception as e:  # noqa: BLE001  сеть, авторизация, ограничения Telegram – всё «отложено»
            raise SourceUnavailable(f"Telegram: {type(e).__name__}: {str(e)[:200]}") from e
        res = FetchResult()
        for channel, recs in msgs.items():
            f = ctx.raw_dir / f"{channel}.jsonl"
            old = [json.loads(ln) for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip()] if f.exists() else []
            merged = {r["link"]: r for r in old + recs}
            data = "\n".join(json.dumps(r, ensure_ascii=False)
                             for r in sorted(merged.values(), key=lambda r: r["date"])) + "\n"
            ctx.save(f.name, data.encode(), res)
        return res

    async def _download(self, api_id, api_hash, session, ctx) -> dict[str, list[dict]]:
        from telethon import TelegramClient
        client = TelegramClient(session, api_id, api_hash)
        await client.connect()
        try:
            if not await client.is_user_authorized():
                raise SourceUnavailable("сессия Telethon не авторизована (войдите один раз вручную)")
            out = {}
            for channel in ctx.params.get("channels", []):
                recs = []
                async for m in client.iter_messages(channel, limit=int(ctx.params.get("limit", 200))):
                    r = message_record(channel, m)
                    if r:
                        recs.append(r)
                out[channel] = recs
            return out
        finally:
            await client.disconnect()

    def parse(self, ctx: Context) -> pd.DataFrame:
        self._meta.clear()
        rows = []
        for f in sorted(ctx.raw_dir.glob("*.jsonl")):
            recs = [json.loads(ln) for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip()]
            if not recs:
                continue
            days = pd.Series([r["date"][:10] for r in recs]).value_counts()
            sid = f"telegram.count.{f.stem}"
            rows += [(sid, d, n) for d, n in days.items()]
            self.add_meta(sid, name=f"Сообщений в день в канале {f.stem}", unit="шт.", freq="D", geo_level="country",
                          geo_code="RU", source_url=f"https://t.me/{f.stem}", license=LICENSE)
        return self.frame(rows)
