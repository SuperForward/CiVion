"""Этап 5, движок: разборщики файлов (шаблоны, выписка 1С, ОФД), очередь задач, прогноз бизнеса, чувствительность,
денежный поток. Все файлы синтетические (ООО Ромашка, счёт 40702810000000000001)."""

import io
import sys
import zipfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine.business import synthetic as S  # noqa: E402
from engine.business.cashflow import CashInputs, simulate  # noqa: E402
from engine.business.forecast import NotEnoughHistory, forecast_business, forecast_series, rule_sigma  # noqa: E402
from engine.business.macro_ctx import Factor, MacroCtx  # noqa: E402
from engine.business.parsers import ParseError, detect_kind, parse  # noqa: E402
from engine.business.parsers.common import parse_date, parse_month, parse_number  # noqa: E402
from engine.business.sensitivity import SensInputs, compute_sensitivity  # noqa: E402
from engine.business.templates_xlsx import SPECS, build_template  # noqa: E402

FX = lambda ccy, d: {"USD": 90.0, "EUR": 100.0, "CNY": 12.5}.get(ccy)  # noqa: E731


def _xlsx(headers, rows):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for r in rows:
        ws.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


# ---------------------------------------------------------------- числа и даты

def test_numbers_and_dates_russian_formats():
    assert parse_number("1 234,56") == 1234.56
    assert parse_number("1 234,5 ₽") == 1234.5
    assert parse_number("1,234.56") == 1234.56
    assert parse_number("(100)") == -100
    assert parse_number("") is None
    with pytest.raises(ValueError):
        parse_number("abc")
    assert parse_date("31.12.2025") == date(2025, 12, 31)
    assert parse_date("5.3.25") == date(2025, 3, 5)
    assert parse_date("2025-03-05 14:20:00") == date(2025, 3, 5)
    assert parse_date("14 февраля 2025") == date(2025, 2, 14)
    assert parse_date(datetime(2025, 3, 5, 10, 0)) == date(2025, 3, 5)
    with pytest.raises(ValueError):
        parse_date("31.02.2025")
    assert parse_month("01.2026") == date(2026, 1, 1)
    assert parse_month("январь 2026") == date(2026, 1, 1)
    assert parse_month("2026-02") == date(2026, 2, 1)


# ---------------------------------------------------------------- шаблоны

def test_sales_template_tolerant_headers_and_example_row_skipped():
    data = _xlsx(["  ДАТА ", "Выручка, руб.", "Кол-во чеков", "Прим"],
                 [["01.03.2026", "10 000,50", 8, "ПРИМЕР – удалите"], ["01.03.2026", "10 000,50", 8, None],
                  ["15.03.2026", 5000, 4, None], [date(2026, 4, 2), 7000, 5, None]])
    assert detect_kind(data, ".xlsx") == "sales"
    r = parse("sales", data, ".xlsx")
    assert r.rows == 3 and not r.errors
    assert r.series[("revenue", date(2026, 3, 1))] == 15000.5
    assert r.series[("checks", date(2026, 3, 1))] == 12
    assert r.series[("revenue", date(2026, 4, 1))] == 7000
    assert r.meta["date_from"] == "2026-03-01" and r.meta["date_to"] == "2026-04-02"


def test_sales_csv_semicolon_cp1251_row_errors_in_russian():
    text = "Дата;Сумма;Чеков\n01.03.2026;1 000,00;2\nвчера;500;1\n03.03.2026;много;1\n04.03.2026;;1\n05.03.2026;300;1\n"
    r = parse("sales", text.encode("cp1251"), ".csv")
    assert r.rows == 2
    assert r.series[("revenue", date(2026, 3, 1))] == 1300
    cols = {(e["row"], e["column"]) for e in r.errors}
    assert (3, "Дата") in cols and (4, "Сумма") in cols and (5, "Сумма") in cols
    assert all(e["message"] and any("а" <= ch.lower() <= "я" for ch in e["message"]) for e in r.errors)


def test_sales_missing_columns_is_parse_error():
    with pytest.raises(ParseError) as ei:
        parse("sales", "foo;bar\n1;2\n".encode(), ".csv")
    assert "заголовк" in str(ei.value)


def test_purchases_currency_converted_and_unknown_currency_reported():
    data = _xlsx(["Дата", "Поставщик", "Сумма", "Валюта"],
                 [["10.03.2026", "ООО Ромашка", 100000, "RUB"], ["11.03.2026", "Flora BV", 1000, "EUR"],
                  ["12.03.2026", "Yunnan", 2000, "юань"], ["13.03.2026", "X", 5, "GBP"], ["14.03.2026", "Y", 100, None]])
    r = parse("purchases", data, ".xlsx", fx=FX)
    assert r.series[("purchases", date(2026, 3, 1))] == 100000 + 1000 * 100 + 2000 * 12.5 + 100
    assert r.series[("purchases_foreign:EUR", date(2026, 3, 1))] == 1000
    assert [e["row"] for e in r.errors] == [5] and "GBP" in r.errors[0]["message"]
    r2 = parse("purchases", data, ".xlsx", fx=None)       # без курсов валютные строки пропускаются с ошибкой
    assert r2.rows == 2 and sum("курса" in e["message"] for e in r2.errors) == 2


def test_expenses_categories_and_staff():
    data = _xlsx(["Дата", "Статья расходов", "Сумма"],
                 [["01.03.2026", "Аренда помещения", 100], ["02.03.2026", "Зарплата", 200], ["03.03.2026", "Доставка товара", 30],
                  ["04.03.2026", "Электроэнергия", 10], ["05.03.2026", "Канцелярия", 5]])
    r = parse("expenses", data, ".xlsx")
    m = date(2026, 3, 1)
    assert r.series[("expense:rent", m)] == 100 and r.series[("expense:payroll", m)] == 200
    assert r.series[("expense:logistics", m)] == 30 and r.series[("expense:energy", m)] == 10
    assert r.series[("expense:other", m)] == 5
    st = parse("staff", _xlsx(["Месяц", "Численность", "ФОТ"], [["01.2026", 5, 300000], ["февраль 2026", 6, 320000]]), ".xlsx")
    assert st.series[("headcount", date(2026, 2, 1))] == 6 and st.series[("payroll", date(2026, 1, 1))] == 300000


@pytest.mark.parametrize("kind", list(SPECS))
def test_downloadable_templates_are_valid_xlsx_with_example_and_instructions(kind):
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(build_template(kind)))
    assert wb.sheetnames == ["Данные", "Инструкция"]
    ws = wb["Данные"]
    assert [c.value for c in ws[1]][:len(SPECS[kind]["headers"])] == SPECS[kind]["headers"]
    assert "ПРИМЕР" in str(ws[2][len(SPECS[kind]["headers"])].value)
    assert any("загрузить" in str(r[0].value) for r in wb["Инструкция"].iter_rows())
    r = parse(kind, build_template(kind), ".xlsx")     # пустой шаблон: только пример, он пропускается
    assert r.rows == 0 and r.errors


# ---------------------------------------------------------------- выписка 1С

def _bank(encoding="cp1251"):
    months = S.month_list(date(2026, 10, 1), 3)
    daily = S.daily_sales(months)
    rev = S.monthly_totals(daily)
    exp = S.expenses_by_month(months, rev)
    return S.bank_statement(months, daily, exp, 650000.0, {m: rev[m] * 0.46 for m in months}, encoding=encoding), rev, months


@pytest.mark.parametrize("enc", ["cp1251", "utf-8"])
def test_bank_statement_1c_encodings_and_classification(enc):
    data, rev, months = _bank(enc)
    assert detect_kind(data, ".txt") == "bank_statement"
    r = parse("bank_statement", data, ".txt")
    assert not r.errors
    assert r.cash == {"balance": 650000.0, "at": date(2026, 10, 31), "account": S.OWN_ACCOUNT}
    m = months[0]
    assert r.series[("bank_income", m)] == pytest.approx(rev[m], abs=0.5)
    for cat in ("rent", "payroll", "taxes", "purchases", "credit", "logistics", "telecom", "energy", "other"):
        assert ("expense:" + cat, m) in r.series, cat
    assert r.series[("expense:rent", m)] == 150000.0
    assert r.series[("expense:credit", m)] == 19000.0
    assert r.meta["date_to"] == "2026-10-31" and r.meta["account"] == S.OWN_ACCOUNT


def test_bank_statement_foreign_document_and_bad_rows_reported():
    data, _rev, _m = _bank()
    text = data.decode("cp1251").replace("КонецФайла", (
        "СекцияДокумент=Платежное поручение\r\nНомер=999\r\nДата=05.12.2026\r\nСумма=100.00\r\nПлательщикСчет=40702810000000000555\r\n"
        "ПолучательСчет=40702810000000000556\r\nНазначениеПлатежа=чужой\r\nКонецДокумента\r\n"
        "СекцияДокумент=Платежное поручение\r\nНомер=1000\r\nДата=05.12.2026\r\nСумма=abc\r\nПлательщикСчет=40702810000000000001\r\n"
        "ПолучательСчет=40702810000000000556\r\nКонецДокумента\r\nКонецФайла"))
    r = parse("bank_statement", text.encode("cp1251"), ".txt")
    assert len(r.errors) == 2 and all(e["row"] for e in r.errors)
    assert "не совпадают" in r.errors[0]["message"] and "Не число" in r.errors[1]["message"]


def test_bank_statement_not_1c_rejected_and_loan_income_excluded():
    with pytest.raises(ParseError):
        parse("bank_statement", "просто текст\r\n".encode("cp1251"), ".txt")
    base = ("1CClientBankExchange\r\nРасчСчет=40702810000000000001\r\nДатаНачала=01.03.2026\r\nДатаКонца=31.03.2026\r\n"
            "СекцияРасчСчет\r\nДатаНачала=01.03.2026\r\nДатаКонца=31.03.2026\r\nРасчСчет=40702810000000000001\r\n"
            "НачальныйОстаток=100.00\r\nКонечныйОстаток=1100.00\r\nКонецРасчСчет\r\n")
    doc = ("СекцияДокумент=Платежное поручение\r\nНомер=1\r\nДата=05.03.2026\r\nСумма={s}\r\nПлательщикСчет=40702810000000000999\r\n"
           "ПолучательСчет=40702810000000000001\r\nНазначениеПлатежа={p}\r\nКонецДокумента\r\n")
    text = base + doc.format(s="500.00", p="Оплата за товар") + doc.format(s="9000.00", p="Предоставление кредита по договору") + "КонецФайла\r\n"
    r = parse("bank_statement", text.encode("cp1251"), ".txt")
    assert r.series[("bank_income", date(2026, 3, 1))] == 500.0 and r.cash["balance"] == 1100.0


# ---------------------------------------------------------------- ОФД

def test_ofd_receipts_returns_subtract_and_average_check():
    rows = [(datetime(2026, 3, 1, 10, 0), 1000.0, "приход"), (datetime(2026, 3, 2, 11, 0), 500.0, "Приход"),
            (datetime(2026, 3, 3, 12, 0), 200.0, "возврат прихода"), (datetime(2026, 3, 4, 9, 0), 300.0, "расход"),
            (datetime(2026, 4, 1, 9, 0), 800.0, "приход")]
    data = S.ofd_csv(rows)
    assert detect_kind(data, ".csv") == "ofd"
    r = parse("ofd", data, ".csv")
    m = date(2026, 3, 1)
    assert r.series[("revenue", m)] == 1300.0           # 1000 + 500 − 200, расходный чек не входит
    assert r.series[("checks", m)] == 1                 # 2 прихода − 1 возврат
    assert r.series[("avg_check", m)] == 1300.0
    assert r.series[("revenue", date(2026, 4, 1))] == 800.0 and r.rows == 4
    bad = parse("ofd", S.ofd_csv([(datetime(2026, 3, 1), 10.0, "неведомо")]), ".csv")
    assert bad.rows == 0 and bad.errors[0]["column"] == "Признак расчёта"


# ---------------------------------------------------------------- прогноз

def _series(n, base=1_000_000.0, seasonal=False, seed=1, end=date(2026, 10, 1)):
    rng = np.random.default_rng(seed)
    idx = pd.date_range(end=pd.Timestamp(end), periods=n, freq="MS")
    vals = [base * (S.FLOWER_SEASON[ts.month] if seasonal else 1.0) * (1.01 ** i) * float(rng.normal(1, 0.04)) for i, ts in enumerate(idx)]
    return pd.Series(vals, index=idx)


def test_forecast_three_months_uses_level_and_wide_rule_interval():
    f = forecast_series(_series(3))
    assert f.history_months == 3 and f.interval_method == "rule" and "уровень" in f.method
    assert f.seasonality_source == "нет данных по нише"
    assert len(f.p50) == 12 and (f.p10 < f.p50).all() and (f.p50 < f.p90).all()
    assert any("всего на 3 мес" in n for n in f.notes) and any("плоский" in n for n in f.notes)
    assert f.periods[0] == date(2026, 11, 1)


def test_forecast_interval_narrows_with_more_history_and_uses_backtest_from_12():
    w3 = forecast_series(_series(3))
    w14 = forecast_series(_series(14))
    assert w14.interval_method == "backtest" and w14.backtest_errors >= 12
    rel = lambda f: float((f.p90[5] - f.p10[5]) / f.p50[5])  # noqa: E731
    assert rel(w3) > rel(w14)
    assert rule_sigma(3) > rule_sigma(8) > rule_sigma(12)


def test_forecast_ensemble_with_30_months_and_cpi_note():
    f = forecast_series(_series(30, seasonal=True))
    assert f.method.startswith("ансамбль") and f.history_months == 30 and f.interval_method == "backtest"
    assert (f.p10 < f.p50).all() and (f.p50 < f.p90).all() and (f.p50 > 0).all()
    f2 = forecast_series(_series(8), cpi_mom_pct=np.full(12, 0.5))
    assert f2.cpi_adjusted and f2.p50[-1] > forecast_series(_series(8)).p50[-1]


def test_forecast_needs_three_months_and_margin_from_purchases():
    with pytest.raises(NotEnoughHistory):
        forecast_series(_series(2))
    rev = _series(10)
    out = forecast_business(rev, rev * 0.4)
    assert set(out) == {"revenue", "gross_margin"}
    assert out["gross_margin"].p50[0] == pytest.approx(out["revenue"].p50[0] * 0.6, rel=1e-6)


# ---------------------------------------------------------------- чувствительность

def _ctx(usd=(80, 76, 80, 95), key=(14, 13, 14, 17)):
    def fac(name, cur, lo, base, hi):
        return Factor(name, "", cur, {"низкий": np.full(12, float(lo)), "базовый": np.full(12, float(base)), "высокий": np.full(12, float(hi))})
    return MacroCtx(
        fx={"USD": fac("usd", *usd), "CNY": fac("cny", 11, 11, 11, 11), "EUR": fac("eur", 90, 90, 90, 90)},
        key_rate=fac("key", *key), brent=fac("brent", 80, 75, 80, 100),
        cpi_cum={"низкий": np.linspace(0.002, 0.04, 12), "базовый": np.linspace(0.005, 0.07, 12), "высокий": np.linspace(0.008, 0.10, 12)},
        wage_yoy={"низкий": 0.05, "базовый": 0.10, "высокий": 0.15}, wage_source="тест")


def _inp(**kw):
    d = dict(revenue_month=np.full(12, 1_000_000.0), cost_base=850_000.0,
             cost_shares={"purchases": 0.55, "logistics": 0.05, "rent": 0.12, "payroll": 0.18, "energy": 0.03, "other": 0.07},
             purchase_ccy={"RUB": 0.4, "USD": 0.6}, import_share=0.6, comp_import_share=0.6, credit={})
    d.update(kw)
    return SensInputs(**d)


def _f(res, fid, h="12", s="высокий"):
    return next(f for f in res["factors"] if f["id"] == fid)["effects"][h][s]


def test_sensitivity_usd_rise_hurts_importer_and_formula_is_exact():
    res = compute_sensitivity(_inp(), _ctx())
    # высокий: USD 95 / 80 − 1 = 18,75%; закупка 55% × 0,6 USD × 850 000 × 1,0 × 18,75% × 12 мес.
    expected = -850_000 * 0.55 * 0.6 * (95 / 80 - 1) * 12
    assert _f(res, "usd") == pytest.approx(expected, abs=1)
    assert _f(res, "usd", "3") == pytest.approx(expected / 4, abs=1)
    assert _f(res, "usd", s="низкий") > 0                  # доллар дешевеет – маржа растёт
    assert _f(res, "cny") == 0                              # у юаня нет доли в закупках


def test_sensitivity_competitive_sign_depends_on_profile():
    ctx = _ctx()
    # свой товар (импорта нет), конкуренты импортируют – рост доллара даёт окно для повышения цены
    own = compute_sensitivity(_inp(purchase_ccy={"RUB": 1.0}, import_share=0.0, comp_import_share=0.7), ctx)
    assert own["competitive"]["available"] and "Окно для повышения цены" in own["competitive"]["label"]
    assert own["competitive"]["effects"]["12"]["высокий"] > 0
    assert own["competitive"]["effects"]["12"]["низкий"] < 0                  # валюта дешевеет – давление на цену вниз
    assert _f(own, "usd") == 0                                                # собственные закупки в рублях – прямого эффекта нет
    # вы импортируете больше конкурентов – знак обратный
    imp = compute_sensitivity(_inp(import_share=0.9, comp_import_share=0.2, purchase_ccy={"RUB": 0.1, "USD": 0.9}), ctx)
    assert imp["competitive"]["effects"]["12"]["высокий"] < 0 and "Риск" in imp["competitive"]["label"]
    assert _f(imp, "usd") < 0
    # одинаковый импорт – окна нет
    same = compute_sensitivity(_inp(import_share=0.5, comp_import_share=0.5), ctx)
    assert same["competitive"]["effects"]["12"]["высокий"] == 0
    # нет данных о конкурентах – честное сообщение, а не ноль
    none = compute_sensitivity(_inp(comp_import_share=None), ctx)
    assert not none["competitive"]["available"] and any("долю импорта" in n for n in none["notes"])


def test_sensitivity_key_rate_only_for_floating_credit():
    ctx = _ctx()
    fl = compute_sensitivity(_inp(credit={"amount": 2_400_000, "rate": 0.2, "floating": True}), ctx)
    assert _f(fl, "key_rate") == pytest.approx(-2_400_000 * (17 - 14) / 100, abs=1)    # +3 п.п. за год
    fixed = compute_sensitivity(_inp(credit={"amount": 2_400_000, "rate": 0.2, "floating": False}), ctx)
    assert _f(fixed, "key_rate") == 0
    assert _f(compute_sensitivity(_inp(), ctx), "key_rate") == 0


def test_sensitivity_other_factors_and_whatif_override():
    res = compute_sensitivity(_inp(), _ctx())
    assert _f(res, "brent") < 0 and _f(res, "cpi") < 0 and _f(res, "wage") < 0
    assert _f(res, "brent", s="низкий") > 0
    custom = compute_sensitivity(_inp(), _ctx(), {"usd": 100.0})
    assert "своё" in custom["scenarios"]
    assert _f(custom, "usd", s="своё") == pytest.approx(-850_000 * 0.55 * 0.6 * (100 / 80 - 1) * 12, abs=1)
    assert _f(custom, "usd", s="своё") < _f(custom, "usd", s="высокий")
    assert res["factors"][0]["headline"] and "₽" in res["factors"][0]["headline"]


# ---------------------------------------------------------------- денежный поток

def _cash(balance=500_000.0, **kw):
    n = 12
    d = dict(balance=balance, balance_at="2026-10-31", periods=[(date(2026, 11, 1) + pd.DateOffset(months=i)).date().isoformat() for i in range(n)],
             p10=np.full(n, 800_000.0), p50=np.full(n, 1_000_000.0), p90=np.full(n, 1_250_000.0), variable_ratio=0.5,
             fixed={"rent": 150_000.0, "payroll": 250_000.0, "energy": 20_000.0}, credit={"amount": 1_000_000, "rate": 0.2, "floating": True})
    d.update(kw)
    return CashInputs(**d)


def test_cashflow_reproducible_with_same_seed_and_changes_with_other():
    a = simulate(_cash(), _ctx(), seed=42)
    b = simulate(_cash(), _ctx(), seed=42)
    c = simulate(_cash(), _ctx(), seed=43)
    assert a == b
    assert a["fan"] != c["fan"] and a["paths"] == 2000
    assert set(a["prob_gap"]) == {"3", "6", "12"} and a["prob_gap"]["3"] <= a["prob_gap"]["6"] <= a["prob_gap"]["12"]
    assert all(lo <= mid <= hi for lo, mid, hi in zip(a["fan"]["p10"], a["fan"]["p50"], a["fan"]["p90"], strict=True))


def test_cashflow_gap_probability_depends_on_balance_and_costs():
    rich = simulate(_cash(balance=50_000_000.0), _ctx(), seed=1)
    poor = simulate(_cash(balance=0.0, fixed={"rent": 450_000.0, "payroll": 350_000.0}), _ctx(), seed=1)
    assert rich["prob_gap"]["12"] == 0 and rich["first_negative_median"] is None
    assert poor["prob_gap"]["3"] > 0.9 and poor["first_negative_median"] == poor["months"][0]
    assert simulate(_cash(balance=None), _ctx(), seed=1)["available"] is False


# ---------------------------------------------------------------- очередь задач

@pytest.fixture
def db_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'b.sqlite').as_posix()}")
    monkeypatch.setenv("CIVION_UPLOADS_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("CIVION_BUSINESS_DB", str(tmp_path / "business.duckdb"))
    monkeypatch.setenv("CIVION_DEV_KEY_FILE", str(tmp_path / "dev.key"))
    monkeypatch.delenv("UPLOAD_KEY", raising=False)
    monkeypatch.delenv("CIVION_ENV", raising=False)
    from db.models import Base
    from db.session import get_engine
    get_engine.cache_clear()
    Base.metadata.create_all(get_engine())
    yield tmp_path
    get_engine().dispose()
    get_engine.cache_clear()


def test_job_claim_is_exclusive_and_retries_with_backoff_then_fails(db_env):
    from db.models import Job
    from db.session import SessionLocal
    from engine.business import jobs
    calls = []

    @jobs.handler("flaky")
    def _flaky(db, payload):
        calls.append(payload)
        raise RuntimeError("сбой")

    db1, db2 = SessionLocal(), SessionLocal()
    j = jobs.enqueue(db1, "flaky", {"x": 1})
    got1 = jobs.claim_next(db1)
    got2 = jobs.claim_next(db2)                              # вторая сессия ту же задачу не получит
    assert got1 is not None and got1.id == j.id and got1.attempts == 1 and got1.status == "running"
    assert got2 is None
    now = datetime.now(UTC)
    assert jobs.run_job(db1, got1, now) is False
    j = db1.get(Job, j.id)
    assert j.status == "queued" and j.attempts == 1 and "RuntimeError" in j.error
    assert (jobs._aware(j.run_after) - now).total_seconds() == pytest.approx(30, abs=2)
    assert jobs.claim_next(db1, now) is None                 # run_after ещё не наступил
    for expected_backoff in (60,):
        job = jobs.claim_next(db1, now + timedelta(seconds=31))
        assert job.attempts == 2
        jobs.run_job(db1, job, now)
        j = db1.get(Job, j.id)
        assert (jobs._aware(j.run_after) - now).total_seconds() == pytest.approx(expected_backoff, abs=2)
    job = jobs.claim_next(db1, now + timedelta(seconds=300))
    assert job.attempts == 3
    jobs.run_job(db1, job, now)
    j = db1.get(Job, j.id)
    assert j.status == "failed" and j.finished_at is not None and len(calls) == 3
    db1.close()
    db2.close()


def test_job_runner_processes_queue_and_requeues_stale_running(db_env):
    from db.models import Job
    from db.session import SessionLocal
    from engine.business import jobs
    done = []
    jobs.HANDLERS["ok"] = lambda db, p: done.append(p["n"])
    db = SessionLocal()
    for n in range(3):
        jobs.enqueue(db, "ok", {"n": n})
    jobs.enqueue(db, "ok", {"n": 99}, dedupe=True)
    jobs.enqueue(db, "ok", {"n": 99}, dedupe=True)           # дубликат ожидающей задачи не создаётся
    assert db.query(Job).count() == 4
    assert jobs.run_pending() == 4 and sorted(done) == [0, 1, 2, 99]
    stale = Job(kind="ok", payload={"n": 7}, status="running", started_at=datetime.now(UTC) - timedelta(hours=1), attempts=1)
    db.add(stale)
    db.commit()
    assert jobs.claim_next(db) is not None and db.get(Job, stale.id).attempts == 2
    db.close()


def test_stored_file_is_encrypted_and_deduplicated(db_env):
    from db.models import Business, Upload, User
    from db.session import SessionLocal
    from engine.business import ingest, storage
    db = SessionLocal()
    u = User(email="a@example.com", password_hash="x")
    db.add(u)
    db.commit()
    b = Business(user_id=u.id, name="Ромашка")
    db.add(b)
    db.commit()
    data = _xlsx(["Дата", "Сумма"], [["01.03.2026", 100]])
    up, dup = ingest.create_upload(db, b, "продажи.xlsx", data)
    assert not dup and up.kind == "sales" and up.status == "new"
    raw = storage.file_path(b.id, up.sha256, ".xlsx").read_bytes()
    assert raw != data and not zipfile.is_zipfile(io.BytesIO(raw))             # на диске не xlsx
    with pytest.raises(Exception):  # noqa: B017
        from openpyxl import load_workbook
        load_workbook(io.BytesIO(raw))
    assert storage.load(b.id, up.sha256, ".xlsx") == data                      # а расшифровывается обратно
    up2, dup2 = ingest.create_upload(db, b, "другое-имя.xlsx", data)
    assert dup2 and up2.id == up.id and db.query(Upload).count() == 1
    assert (db_env / "dev.key").exists()
    db.close()
