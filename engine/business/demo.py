"""Демо-бизнес «Цветочный магазин (демо)», Казань: 30 месяцев ЯВНО синтетических данных (пики 14.02 и 8.03, летний провал),
синтетическая выписка 1С за 3 месяца и анкета. Не принадлежит ни одному пользователю: читать его может любой вошедший
пользователь, менять нельзя (businesses.is_demo).

Запуск:  python -m engine.business.demo [--force]
Данные проходят тот же путь, что и загрузки клиента: шифрованный файл -> задача parse_upload -> business_series -> прогноз."""

from __future__ import annotations

import argparse
import logging
import secrets
from datetime import date
from decimal import Decimal

from argon2 import PasswordHasher
from sqlalchemy import select

from db.models import Business, BusinessProfile, BusinessSeries, Upload, User
from db.session import SessionLocal
from engine.business import ingest, jobs, service
from engine.business import synthetic as S
from engine.business.fx import make_lookup

log = logging.getLogger("business.demo")
DEMO_EMAIL = "demo@civion.invalid"
DEMO_NAME = "Цветочный магазин (демо)"
MONTHS = 30
CLOSING_BALANCE = 600_000.0


def _demo_user(db) -> User:
    u = db.scalar(select(User).where(User.email == DEMO_EMAIL))
    if u is None:
        # служебный владелец демо: пароль случайный и нигде не хранится, войти под ним нельзя
        u = User(email=DEMO_EMAIL, password_hash=PasswordHasher().hash(secrets.token_urlsafe(32)), role="user")
        db.add(u)
        db.commit()
    return u


def find_demo(db) -> Business | None:
    return db.scalar(select(Business).where(Business.is_demo.is_(True)).order_by(Business.id))


def ensure_demo(force: bool = False, today: date | None = None) -> int:
    """Создать демо-бизнес, если его нет (или пересоздать при force). -> id бизнеса."""
    today = today or date.today()
    db = SessionLocal()
    try:
        biz = find_demo(db)
        if biz is not None and not force:
            has = db.scalar(select(BusinessSeries.id).where(BusinessSeries.business_id == biz.id).limit(1))
            if has is not None:
                return biz.id
        if biz is not None:
            from engine.business import storage
            for up in db.scalars(select(Upload).where(Upload.business_id == biz.id)):
                storage.remove(biz.id, up.sha256, storage.ext_of(up.filename))
            db.delete(biz)
            db.commit()
            biz = None
        user = _demo_user(db)
        biz = Business(user_id=user.id, name=DEMO_NAME, is_demo=True, city_id="kazan", region_code="92", legal_form="ООО",
                       tax_regime="УСН 6%", employees=6, okved_main="47.76", okved_extra=["82.30"],
                       description="Синтетические данные для демонстрации: цветочный магазин в Казани, закупки в рублях, евро и юанях. "
                                   "Цифры придуманы и не относятся к реальной компании.",
                       onboarding={"step": 5, "skipped": [], "done": True})
        db.add(biz)
        db.commit()
        db.add(BusinessProfile(business_id=biz.id, purchase_ccy={"RUB": 0.34, "EUR": 0.50, "CNY": 0.16, "USD": 0.0},
                               import_share=Decimal("0.66"), competitors_import_share=Decimal("0.85"),
                               cost_shares={"purchases": 0.55, "logistics": 0.03, "rent": 0.13, "payroll": 0.21,
                                            "energy": 0.03, "other": 0.05},
                               credit={"amount": 1_200_000, "rate": 0.19, "floating": True}))
        db.commit()
        bid = biz.id

        last = date(today.year, today.month, 1)
        last = S.add_months(last, -1)                        # последний полный месяц
        months = S.month_list(last, MONTHS)
        daily = S.daily_sales(months)
        rev = S.monthly_totals(daily)
        exp = S.expenses_by_month(months, rev)
        fx = make_lookup()
        files = [
            ("demo_sales.xlsx", S.sales_xlsx(daily), "sales"),
            ("demo_purchases.xlsx", S.purchases_xlsx(months, rev, fx=fx), "purchases"),
            ("demo_expenses.xlsx", S.expenses_xlsx(months, exp), "expenses"),
            ("demo_staff.xlsx", S.staff_xlsx(months, exp), "staff"),
        ]
        for name, data, kind in files:
            ingest.create_upload(db, db.get(Business, bid), name, data, kind)
        jobs.run_pending()
        # выписка идёт последней: её значения за 3 мес. совпадают с остальными по смыслу и обновляют остаток
        bank = S.bank_statement(months[-3:], daily, exp, CLOSING_BALANCE, {m: rev[m] * 0.46 for m in months[-3:]})
        ingest.create_upload(db, db.get(Business, bid), "demo_vypiska_1c.txt", bank, "bank_statement")
        jobs.run_pending()
        service.recompute(db, bid)
        return bid
    finally:
        db.close()


def summary(business_id: int) -> dict:
    db = SessionLocal()
    try:
        biz = db.get(Business, business_id)
        fc = service.get_forecast(db, biz)
        cash = service.get_cashflow(db, biz)
        pts = fc["forecasts"]["revenue"]["points"]
        return {"business_id": business_id, "history_months": fc["history_months"], "method": fc["forecasts"]["revenue"]["method"],
                "p50_next_3m": [p["p50"] for p in pts[:3]], "p50_sum_3m": round(sum(p["p50"] for p in pts[:3]), 0),
                "p10_p90_3m": [(p["p10"], p["p90"]) for p in pts[:3]],
                "cash_gap_prob": cash.get("prob_gap"), "first_negative_p10": cash.get("first_negative_p10"),
                "first_negative_median": cash.get("first_negative_median"), "balance_start": cash.get("balance_start")}
    finally:
        db.close()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--force", action="store_true", help="пересоздать демо-бизнес")
    a = ap.parse_args()
    from engine.logs import setup_logging
    setup_logging("demo")
    bid = ensure_demo(force=a.force)
    import json
    print(json.dumps(summary(bid), ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
