"""Подготовка базы для Playwright-тестов (web/e2e): идемпотентно создаёт то, что ждут сценарии.

    python -m scripts.e2e_seed          (или: python scripts/e2e_seed.py)

Создаётся в базе из DATABASE_URL (и DuckDB из CIVION_BUSINESS_DB / CIVION_EVENTS_DB, если заданы):
- администратор e2e-admin@example.com (роль admin);
- пользователь e2e-notify@example.com с бизнесом «Кофейня (уведомления)» и четырьмя непрочитанными алертами
  (событие, налоговый порог, рекомендация, событие) – их ждёт тест уведомлений; настройки уведомлений и отчёты этого
  пользователя сбрасываются, поэтому сид можно запускать перед каждым прогоном;
- демо-бизнес «Цветочный магазин (демо)», если его ещё нет (его используют сценарии бизнеса, налогов, событий, плана).
Пароль тестовых пользователей – E2E_PASSWORD (по умолчанию e2e-password-123): это тестовое значение, не секрет.
При CIVION_ENV=prod скрипт отказывается работать."""

from __future__ import annotations

import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ADMIN_EMAIL = "e2e-admin@example.com"
NOTIFY_EMAIL = "e2e-notify@example.com"
NOTIFY_BUSINESS = "Кофейня (уведомления)"
ALERTS = [("event", "high", "Ключевая ставка выросла"), ("tax_threshold", "warn", "Порог УСН близко"),
          ("advice", "warn", "Повысьте цены на 5%"), ("event", "info", "Новые правила маркировки")]


def seed(with_demo: bool = True) -> dict:
    if os.environ.get("CIVION_ENV", "dev").lower() == "prod":
        raise SystemExit("e2e_seed: отказ – CIVION_ENV=prod. Тестовые пользователи в боевой базе не создаются.")
    from argon2 import PasswordHasher
    from sqlalchemy import delete, select

    from db.models import Alert, Base, Business, NotificationPref, Report, User
    from db.session import SessionLocal, get_engine

    Base.metadata.create_all(get_engine())          # для пустой базы; в рабочей (alembic upgrade head) ничего не меняет
    pwd = os.environ.get("E2E_PASSWORD", "e2e-password-123")
    ph = PasswordHasher()
    now = datetime.now(UTC)
    db = SessionLocal()
    try:
        def user(email: str, role: str) -> User:
            u = db.scalar(select(User).where(User.email == email))
            if u is None:
                u = User(email=email, password_hash=ph.hash(pwd), role=role, consent_at=now, tour_done_at=now)
                db.add(u)
            else:
                u.password_hash, u.role, u.is_active, u.tour_done_at = ph.hash(pwd), role, True, u.tour_done_at or now
            db.flush()
            return u

        admin = user(ADMIN_EMAIL, "admin")
        notify = user(NOTIFY_EMAIL, "user")
        biz = db.scalar(select(Business).where(Business.user_id == notify.id, Business.name == NOTIFY_BUSINESS))
        if biz is None:
            biz = Business(user_id=notify.id, name=NOTIFY_BUSINESS, city_id="kazan", region_code="92", okved_main="56.10",
                           legal_form="ИП", tax_regime="УСН 6%")
            db.add(biz)
            db.flush()
        have = {a.title: a for a in db.scalars(select(Alert).where(Alert.business_id == biz.id))}
        for i, (kind, sev, title) in enumerate(ALERTS):
            a = have.get(title)
            if a is None:
                a = Alert(business_id=biz.id, kind=kind, severity=sev, title=title, body="Что случится: тестовое уведомление.",
                          created_at=now - timedelta(hours=i + 1))
                db.add(a)
            a.read_at = None                              # каждый прогон начинается с четырёх непрочитанных
        db.execute(delete(NotificationPref).where(NotificationPref.user_id == notify.id))
        db.execute(delete(Report).where(Report.business_id == biz.id))
        db.commit()
        out = {"admin_id": admin.id, "notify_id": notify.id, "business_id": biz.id}
    finally:
        db.close()
    if with_demo:
        from engine.business import demo
        out["demo_id"] = demo.ensure_demo()
    return out


if __name__ == "__main__":
    print(seed())
