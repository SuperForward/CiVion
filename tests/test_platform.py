"""Платформа этапа 1: схема базы, логирование, health."""

import json

from sqlalchemy import create_engine, inspect

TABLES = {"users", "businesses", "business_profile", "uploads", "business_series", "alerts", "actions", "jobs",
          "audit_log"}


def test_db_schema_creates_all_tables(tmp_path):
    from db.models import Base
    eng = create_engine(f"sqlite:///{tmp_path / 't.sqlite'}")
    Base.metadata.create_all(eng)
    assert TABLES <= set(inspect(eng).get_table_names())


def test_db_roundtrip(tmp_path):
    from sqlalchemy.orm import Session

    from db.models import Base, Business, User
    eng = create_engine(f"sqlite:///{tmp_path / 't.sqlite'}")
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        u = User(email="user@example.com", password_hash="x")
        u.businesses.append(Business(name="Пекарня", okved_extra=["56.10"]))
        s.add(u)
        s.commit()
        assert s.query(Business).one().okved_extra == ["56.10"]


def test_logging_writes_jsonl(tmp_path):
    import logging

    from engine import logs
    logs._configured = None
    try:
        logs.setup_logging("test", log_dir=tmp_path)
        logging.getLogger("worker").info("проверка %s", "лога", extra={"elapsed_ms": 1.5})
        for h in logging.getLogger().handlers:
            h.flush()
        rec = [json.loads(line) for line in (tmp_path / "test.jsonl").read_text(encoding="utf-8").splitlines()]
        assert any(r["event"] == "проверка лога" and r["elapsed_ms"] == 1.5 for r in rec)
    finally:
        for h in list(logging.getLogger().handlers):
            logging.getLogger().removeHandler(h)
            h.close()
        logs._configured = None
