"""Подготовка нагрузочного теста: N пользователей load<i>@example.com, у каждого свой бизнес с рядами, как у демо («Цветочный магазин»).
Запуск (на отдельной копии базы, не на рабочей!):
    DATABASE_URL=sqlite:///.../load.sqlite CIVION_BUSINESS_DB=.../business.duckdb python scripts/loadtest/seed.py 50
Пароль всех тестовых пользователей – из LOAD_PASSWORD (по умолчанию «load-test-password»); это тестовые данные."""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from argon2 import PasswordHasher  # noqa: E402
from sqlalchemy import select  # noqa: E402

from db.models import Business, BusinessProfile, BusinessSeries, User  # noqa: E402
from db.session import SessionLocal  # noqa: E402
from engine.business import demo, service  # noqa: E402


def main(n: int) -> None:
    pwd = os.environ.get("LOAD_PASSWORD", "load-test-password")
    db = SessionLocal()
    demo_biz = demo.find_demo(db)
    if demo_biz is None:
        demo.ensure_demo()
        demo_biz = demo.find_demo(db)
    series = db.scalars(select(BusinessSeries).where(BusinessSeries.business_id == demo_biz.id)).all()
    prof = db.get(BusinessProfile, demo_biz.id)
    h = PasswordHasher().hash(pwd)
    ids = []
    for i in range(n):
        email = f"load{i}@example.com"
        if db.scalar(select(User).where(User.email == email)):
            continue
        u = User(email=email, password_hash=h, role="user")
        db.add(u)
        db.flush()
        b = Business(user_id=u.id, name=f"Нагрузка {i}", city_id=demo_biz.city_id, region_code=demo_biz.region_code, legal_form="ООО",
                     tax_regime="УСН 6%", employees=6, okved_main=demo_biz.okved_main, onboarding={"step": 5, "skipped": [], "done": True})
        db.add(b)
        db.flush()
        db.add(BusinessProfile(business_id=b.id, purchase_ccy=prof.purchase_ccy, import_share=prof.import_share, cost_shares=prof.cost_shares,
                               credit=prof.credit, competitors_import_share=prof.competitors_import_share, cash_balance=600000,
                               cash_balance_at=prof.cash_balance_at))
        db.bulk_save_objects([BusinessSeries(business_id=b.id, metric=s.metric, period=s.period, value=s.value) for s in series])
        db.commit()
        ids.append(b.id)
    for bid in ids:
        service.recompute(db, bid)
    print(f"создано бизнесов: {len(ids)}; пароль тестовых пользователей – из LOAD_PASSWORD")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 50)
