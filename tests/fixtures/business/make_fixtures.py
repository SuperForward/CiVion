"""Пересоздать синтетические файлы для e2e и ручных проверок (запуск из корня: python tests/fixtures/business/make_fixtures.py).
Все данные придуманы: ООО Ромашка, счёт 40702810000000000001."""
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from engine.business import synthetic as S  # noqa: E402

OUT = Path(__file__).resolve().parent
months = S.month_list(date(2026, 10, 1), 8)          # март – октябрь 2026
daily = S.daily_sales(months)
rev = S.monthly_totals(daily)
exp = S.expenses_by_month(months, rev)
(OUT / "sales_template_filled.xlsx").write_bytes(S.sales_xlsx(daily))
(OUT / "sales_template_filled.csv").write_bytes(S.sales_csv(daily))
(OUT / "bank_1c_cp1251.txt").write_bytes(S.bank_statement(months[-3:], daily, exp, 640000.0, {m: rev[m] * 0.46 for m in months[-3:]}))
(OUT / "bank_1c_utf8.txt").write_bytes(S.bank_statement(months[-3:], daily, exp, 640000.0, {m: rev[m] * 0.46 for m in months[-3:]}, encoding="utf-8"))
print("ok", [p.name for p in sorted(OUT.glob("*")) if p.suffix in (".xlsx", ".csv", ".txt")])
