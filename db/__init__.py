"""Операционная база CiVion (SQLAlchemy): пользователи, бизнесы, загрузки, уведомления, задачи.

Общая для api и worker. Работает и на SQLite (разработка), и на PostgreSQL (прод).
Аналитические данные (ряды, прогнозы) живут отдельно – в DuckDB/Parquet.
"""

from db.models import Base
from db.session import SessionLocal, get_engine, session_scope

__all__ = ["Base", "SessionLocal", "get_engine", "session_scope"]
