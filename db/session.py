"""Подключение к базе: DATABASE_URL из окружения (или .env), по умолчанию SQLite в data/civion.sqlite."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from dotenv import load_dotenv
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from engine.config import ROOT

DEFAULT_URL = "sqlite:///data/civion.sqlite"


def database_url() -> str:
    load_dotenv()
    return os.environ.get("DATABASE_URL") or DEFAULT_URL


def _prepare_sqlite(url: str) -> str:
    """Относительный путь SQLite считаем от корня проекта; папку data/ создаём."""
    prefix = "sqlite:///"
    if not url.startswith(prefix) or url == "sqlite:///:memory:":
        return url
    path = url[len(prefix):]
    if path and not os.path.isabs(path) and not (len(path) > 1 and path[1] == ":"):
        path = str(ROOT / path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    return prefix + path


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    url = _prepare_sqlite(database_url())
    # пул соединений: запросов одновременно до 40 (пул потоков FastAPI), поэтому пул больше стандартного 5 + 10 (иначе под нагрузкой
    # запросы ждут соединение до 30 с). Меняется переменными CIVION_DB_POOL и CIVION_DB_OVERFLOW.
    kw: dict = {}
    if not url.startswith("sqlite:///:memory:"):
        kw = {"pool_size": int(os.environ.get("CIVION_DB_POOL", 20)), "max_overflow": int(os.environ.get("CIVION_DB_OVERFLOW", 40)),
              "pool_timeout": 30}
    engine = create_engine(url, future=True, pool_pre_ping=True, **kw)
    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _fk_on(dbapi_conn, _record):      # в SQLite внешние ключи по умолчанию выключены
            dbapi_conn.execute("PRAGMA foreign_keys=ON")
            dbapi_conn.execute("PRAGMA busy_timeout=15000")     # несколько процессов API пишут в один файл: ждём, а не падаем
            try:
                dbapi_conn.execute("PRAGMA journal_mode=WAL")   # читатели не блокируют писателя
            except Exception:      # noqa: BLE001  (например, сетевой диск)
                pass
    return engine


def SessionLocal() -> Session:  # noqa: N802  привычное имя фабрики сессий
    return sessionmaker(bind=get_engine(), expire_on_commit=False)()


@contextmanager
def session_scope() -> Iterator[Session]:
    """Сессия с коммитом в конце и откатом при ошибке."""
    s = SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
