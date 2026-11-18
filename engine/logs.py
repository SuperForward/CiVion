"""Единое логирование CiVion: structlog, JSON-строки в logs/<служба>.jsonl + читаемый вывод в консоль.

    from engine.logs import setup_logging
    setup_logging("api")        # logs/api.jsonl
    setup_logging("worker")     # logs/worker.jsonl

Все записи стандартного logging (в том числе журнал запусков engine/runlog.py и логгеры
«worker», «forecast», «cpd», «news») проходят через тот же конвейер, поэтому в файл они
попадают как JSON с полями timestamp, level, logger, event и дополнительными полями
(extra={"elapsed_ms": ...}). Контекст запроса (request_id) добавляется через
structlog.contextvars и виден в каждой записи, сделанной во время запроса.

Идемпотентно: повторный вызов в том же процессе ничего не меняет.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path

import structlog

from engine.config import LOGS_DIR

_MAX_BYTES = 10 * 1024 * 1024
_BACKUPS = 5

_configured: str | None = None


class _QuietDisconnect(logging.Filter):
    """asyncio на Windows пишет ERROR с traceback при закрытии соединения клиентом
    (_call_connection_lost, WinError 10022/10054). Данные не теряются – понижаем до DEBUG."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.ERROR:
            try:
                text = record.getMessage()
            except Exception:  # noqa: BLE001  кривые аргументы записи – пропускаем как есть
                return True
            if "_call_connection_lost" in text:
                record.levelno, record.levelname = logging.DEBUG, "DEBUG"
        return True


def setup_logging(service: str = "app", profile: bool = False, log_dir: Path | None = None,
                  console_level: int = logging.WARNING) -> Path:
    """Настраивает логирование службы. Возвращает папку логов."""
    global _configured
    log_dir = Path(log_dir) if log_dir else LOGS_DIR
    if _configured is not None:
        return log_dir
    log_dir.mkdir(parents=True, exist_ok=True)

    # поля, общие для записей structlog и обычного logging
    shared = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.stdlib.ExtraAdder(),
    ]
    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    def formatter(renderer) -> structlog.stdlib.ProcessorFormatter:
        return structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=shared,
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                structlog.processors.format_exc_info,
                renderer,
            ],
        )

    file_h = logging.handlers.RotatingFileHandler(
        log_dir / f"{service}.jsonl", maxBytes=_MAX_BYTES, backupCount=_BACKUPS, encoding="utf-8")
    file_h.setLevel(logging.DEBUG if profile else logging.INFO)
    file_h.setFormatter(formatter(structlog.processors.JSONRenderer(ensure_ascii=False)))

    console = logging.StreamHandler(stream=sys.stderr)
    console.setLevel(console_level)
    console.setFormatter(formatter(structlog.dev.ConsoleRenderer(colors=False)))
    # строки, перехваченные из stderr скрипта (engine/runlog.py), в консоли уже есть
    console.addFilter(lambda r: not getattr(r, "from_stream", False))

    root = logging.getLogger()
    root.setLevel(logging.DEBUG if profile else logging.INFO)
    for h in list(root.handlers):
        root.removeHandler(h)
    root.addHandler(file_h)
    root.addHandler(console)
    logging.getLogger("asyncio").addFilter(_QuietDisconnect())
    # доступ к API пишет наше middleware (с request_id), встроенный лог uvicorn дублировал бы его
    logging.getLogger("uvicorn.access").disabled = True

    _configured = service
    logging.getLogger(service).info("logging_initialised  service=%s dir=%s profile=%s", service, log_dir, profile)
    return log_dir


def get(name: str) -> structlog.stdlib.BoundLogger:
    """structlog-логгер: get("api").info("событие", поле=значение)."""
    return structlog.get_logger(name)
