"""Этап 9, рекомендации: безопасный вычислитель, каталог правил (у каждого правила положительный и отрицательный пример на
синтетических фактах), приоритет, повторы и отсрочки в actions, тревоги, справочник мер поддержки, аргументы для цены, API."""

import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.advice import engine as E  # noqa: E402
from engine.advice import expr, pricing, programs  # noqa: E402
from engine.advice import facts as F  # noqa: E402
from test_business_api import H, app_env  # noqa: E402,F401,F811

TODAY = date(2026, 11, 19)


# ---------------------------------------------------------------- вычислитель

@pytest.mark.parametrize("src", [
    "__import__('os').system('echo x')", "().__class__.__bases__", "open('x')", "(lambda: 1)()", "[x for x in range(3)]",
    "f'{1}'", "a.__dict__", "_a + 1", "str(1)", "abs(1).real", "x.y()", "exec('1')", "eval('1')", "1 if (yield) else 2",
    "a[b]", "a[1:2]", "{1: 2}", "{1}", "a := 1", "await x", "*a", "'a' * 1000000000", "2 ** 100000", "getattr(a, 'b')",
    "season.trough_in_days.__class__", "max(a, key=len)", "print(1)",
])
def test_evaluator_rejects_unsafe_expressions(src):
    with pytest.raises((expr.UnsafeExpression, expr.Unavailable)):
        expr.evaluate(src, {"a": 1, "x": 1, "b": 1})


def test_evaluator_arithmetic_comparisons_and_missing_facts():
    ns = expr.Ns({"a.x": 5, "a.y": 2.0, "season.trough_date": date(2026, 12, 1)})
    env = {"a": ns.a, "season": ns.season}
    assert expr.evaluate("a.x * 2 + a.y", env) == 12.0
    assert expr.evaluate("a.x > 3 and a.y < 3", env) is True
    assert expr.evaluate("a.zzz > 3", env) is False                      # нет факта – сравнение ложно
    assert expr.evaluate("a.zzz == None", env) is True
    assert expr.evaluate("between(a.x, 1, 9)", env) is True
    assert expr.evaluate("max(a.x, a.y, 7)", env) == 7
    assert expr.evaluate("min([a.x, a.y])", env) == 2.0
    assert expr.evaluate("3 if a.x > 4 else 4", env) == 3
    assert expr.evaluate("1 in [1, 2]", env) is True
    assert expr.evaluate("season.trough_date - days(0)", env, TODAY) == (date(2026, 12, 1) - TODAY).days
    assert expr.evaluate("add_days(season.trough_date, -10)", env, TODAY) == date(2026, 11, 21)
    assert expr.evaluate("days_until(season.trough_date)", env, TODAY) == 12
    assert expr.evaluate("month_date(2)", env, TODAY) == date(2027, 2, 1)
    with pytest.raises(expr.Unavailable):
        expr.evaluate("a.zzz * 2", env)                                  # арифметика без факта – правило неприменимо
    with pytest.raises(expr.Unavailable):
        expr.evaluate("a.x / 0", env)


def test_all_catalogue_expressions_are_safe():
    cat = E.load_catalogue()                                             # внутри – компиляция каждого выражения по белому списку
    assert len(cat["rules"]) >= 40


def test_catalogue_rejects_unsafe_rule(tmp_path):
    bad = tmp_path / "r.yaml"
    bad.write_text("defaults: {confidence: 0.7}\nrules:\n- id: x\n  category: цены\n  urgency: сейчас\n  when: \"__import__('os')\"\n"
                   "  title: t\n  text: t\n  sources: [a]\n", encoding="utf-8")
    with pytest.raises(E.RuleError):
        E.load_catalogue(bad)


# ---------------------------------------------------------------- синтетические факты

QUIET = {
    "now.date": TODAY, "now.year": 2026, "now.month": 11,
    "biz.id": 1, "biz.name": "Тест", "biz.employees": 4, "biz.is_retail": False, "biz.tax_regime": "УСН 6%", "biz.region_code": "92",
    "biz.is_priority_sector": False, "biz.okved": "47.76",
    "data.has_sales": True, "data.has_purchases": True, "data.has_bank": True, "data.has_costs": True, "data.has_profile_ccy": True,
    "data.has_tax_regime": True, "data.stale_days": 0, "data.history_months": 30,
    "rev.history_months": 30, "rev.m12_p50": 20_000_000.0, "rev.avg_month": 1_666_667.0, "rev.trend_pct": 5.0, "rev.last_month": date(2026, 10, 1),
    "margin.drop_pp": 0.0, "margin.gross_pct": 40.0,
    "cost.base_month": 1_400_000.0, "cost.ratio": 0.8, "cost.sh_purchases": 0.4, "cost.sh_rent": 0.1, "cost.sh_payroll": 0.2,
    "cost.sh_logistics": 0.03, "cost.sh_energy": 0.02, "cost.sh_other": 0.05, "cost.year_purchases": 6_700_000.0,
    "cost.year_rent": 1_700_000.0, "cost.year_payroll": 3_400_000.0, "cost.year_logistics": 500_000.0, "cost.year_energy": 340_000.0,
    "cost.year_other": 840_000.0,
    "prof.import_share": 0.1, "prof.comp_import_share": 0.1, "prof.cash_balance": 2_000_000.0,
    "macro.key_rate": 14.0, "macro.fx_growth_base": 1.0,
    "sens.fx.base12": 0.0, "sens.fx.high12": -20_000.0, "sens.brent.high12": -5_000.0, "sens.cpi.high12": -10_000.0,
    "sens.wage.high12": -20_000.0, "sens.key_rate.high12": -1_000.0, "sens.comp.base12": 0.0, "sens.comp.high12": 0.0,
    "cash.prob_gap6": 0.005, "cash.prob_gap12": 0.01, "cash.buffer_p10_months": 3.0, "cash.months_cover": 3.0,
    "cash.fixed_month": 700_000.0, "cash.outflow_month": 1_500_000.0, "cash.balance": 2_000_000.0, "cash.worst_p10_balance": 2_000_000.0,
    "tax.switch": False,
    "niche.demand": 50.0, "niche.margin_pressure": 40.0, "niche.competition": 40.0, "niche.pricing_window": 50.0,
    "price.cost_growth_pct": 2.0, "price.out_growth_pct": 3.0, "price.suggest_pct": 1.6,
    "events.n14": 0, "events.fx_n": 0, "events.tax_law_n": 0, "events.sme_support_n": 0, "events.neg_amount": 0.0,
    "support.n": 0, "support.credit_n": 0, "support.guarantee_n": 0, "support.microloan_n": 0, "support.grant_n": 0,
}


def mk(**over) -> F.Facts:
    """Факты: спокойный бизнес + переопределения (ключи с точками передаются через dict в _over)."""
    f = F.Facts(today=TODAY)
    vals = dict(QUIET)
    vals.update(over.pop("_over", {}))
    for k, v in vals.items():
        f.put(k, v, "тест", k)
    return f


TROUGH = {"season.trough_date": date(2026, 12, 19), "season.trough_months": ["январь"], "season.trough_depth_pct": 20.0,
          "season.trough_gap_rub": 300_000.0, "season.trough_factor": 0.8, "season.confidence": "high", "season.source": "тест"}
PEAK = {"season.peak_date": date(2027, 2, 1), "season.peak_months": ["февраль", "март"], "season.peak_depth_pct": 40.0,
        "season.peak_extra_rub": 600_000.0, "season.peak_event": "8 марта"}
ADJ = {"niche.adj_best_name": "Оптовая торговля цветами", "niche.adj_best_ideas": "оптовые поставки; букеты для офисов",
       "niche.adj_best_demand": 70.0, "niche.adj_best_score": 0.6, "niche.adj_best_reason": "те же закупочные цены",
       "niche.adj_names": "Оптовая торговля цветами; Питомник"}
SUPPORT = {"support.top_url": "https://corpmsp.ru/x", "support.top_title": "Мера", "support.top_terms": "условия",
           "support.checked_at": date(2026, 11, 19), "support.titles": "Мера"}
TAX = {"tax.switch": True, "tax.switch_rule_id": "tax_switch_ooo_usn6_ooo_usn15", "tax.saving": 400_000.0, "tax.alt_id": "ООО · УСН 15%",
       "tax.current_total": 2_600_000.0, "tax.alt_total": 2_200_000.0, "tax.deadline": date(2026, 12, 31),
       "tax.switch_steps": "Подать уведомление в ИФНС до 31 декабря."}
CREDIT = {"prof.credit_amount": 1_000_000.0, "prof.credit_rate_pct": 19.0}

# правило -> факты, при которых оно должно сработать (поверх спокойного бизнеса)
POSITIVE: dict[str, dict] = {
    "season_trough_soon": {**TROUGH, "season.trough_in_days": 30},
    "season_trough_quarter": {**TROUGH, "season.trough_in_days": 100},
    "season_peak_stock_now": {**PEAK, "season.peak_in_days": 5},
    "season_peak_stock": {**PEAK, "season.peak_in_days": 40},
    "season_peak_staff": {**PEAK, "season.peak_in_days": 30},
    "season_cash_reserve": {**TROUGH, "season.trough_in_days": 60, "cash.months_cover": 0.8},
    "fx_prepurchase": {"macro.fx_growth_base": 8.0, "prof.import_share": 0.5, "sens.fx.base12": -200_000.0},
    "fx_hedge_risk": {"prof.import_share": 0.5, "sens.fx.high12": -500_000.0, "sens.fx.base12": -10_000.0},
    "fx_news_signal": {"events.fx_n": 2, "prof.import_share": 0.5},
    "purchase_import_suppliers": {"prof.import_share": 0.6, "cost.sh_purchases": 0.5},
    "purchase_margin_drop": {"margin.drop_pp": 4.0},
    "purchase_price_lock": {"price.cost_growth_pct": 7.0, "cost.sh_purchases": 0.5},
    "purchase_logistics_brent": {"sens.brent.high12": -80_000.0},
    "price_window_raise": {"sens.comp.high12": 200_000.0, "prof.comp_import_share": 0.85},
    "price_raise_inflation": {"price.cost_growth_pct": 6.0, "price.out_growth_pct": 5.0, "price.suggest_pct": 4.0, "price.breakeven_loss_pct": 9.1,
                              "niche.competition": 60.0, "niche.pricing_window": 55.0},
    "price_peak_premium": {**PEAK, "season.peak_in_days": 20},
    "price_hold_competition": {"niche.pricing_window": 20.0, "niche.competition": 80.0},
    "price_margin_mix": {"biz.is_retail": True, "niche.margin_pressure": 60.0},
    "cost_rent_indexation": {"sens.cpi.high12": -100_000.0, "cost.sh_rent": 0.15},
    "cost_energy": {"cost.sh_energy": 0.04, "niche.margin_pressure": 60.0},
    "cost_payroll_wage_growth": {"sens.wage.high12": -300_000.0, "sens.wage.base12": -100_000.0},
    "cost_payroll_share": {"cost.sh_payroll": 0.4},
    "cost_logistics_share": {"cost.sh_logistics": 0.1},
    "cost_margin_pressure": {"niche.margin_pressure": 70.0},
    "cost_other_review": {"cost.sh_other": 0.15},
    "cost_event_negative": {"events.neg_amount": -100_000.0, "events.top_title": "Новость"},
    "tax_switch": TAX,
    "tax_vat_threshold": {"tax.vat_months": 5, "tax.vat_crossing": date(2027, 4, 1), "tax.vat_threshold": 20_000_000.0},
    "tax_regime_limit": {"tax.limit_months": 8, "tax.limit_crossing": date(2027, 7, 1), "tax.limit_threshold": 265_000_000.0,
                         "tax.limit_title": "Лимит доходов УСН"},
    "tax_payment_cash": {"tax.next_due_in_days": 5, "tax.next_due_date": date(2026, 11, 24), "tax.next_due_title": "Взносы", "cash.months_cover": 0.5},
    "tax_law_news": {"events.tax_law_n": 1, "events.tax_law_title": "Закон"},
    "cash_gap_high": {"cash.prob_gap6": 0.3, "cash.shortfall_p10": 500_000.0, "cash.first_negative_p10": date(2027, 2, 1)},
    "cash_gap_watch": {"cash.prob_gap12": 0.08},
    "cash_low_cover": {"cash.buffer_p10_months": 0.2, "cash.worst_p10_balance": 150_000.0},
    "credit_refinance": CREDIT,
    "credit_floating_risk": {**CREDIT, "prof.credit_floating": True, "sens.key_rate.high12": -60_000.0},
    "credit_prepay_excess": {**CREDIT, "cash.months_cover": 8.0, "prof.credit_rate_pct": 20.0, "prof.cash_balance": 5_000_000.0},
    "support_guarantee": {**SUPPORT, "support.guarantee_n": 1, **CREDIT},
    "support_credit": {**SUPPORT, "support.credit_n": 1, **CREDIT},
    "support_microloan": {**SUPPORT, "support.microloan_n": 1, "cash.months_cover": 1.0},
    "support_news": {"events.sme_support_n": 1, "events.sme_support_title": "Меры"},
    "adjacent_growing": ADJ,
    "adjacent_trough_ideas": {**TROUGH, **ADJ, "season.trough_in_days": 90, "niche.adj_best_demand": 50.0},
    "niche_competition_growth": {"niche.competition_yoy_pct": 15.0, "niche.competition": 70.0, "niche.competition_n": 900},
    "niche_demand_falling": {"niche.demand": 30.0, "rev.trend_pct": -5.0},
    "data_sales": {"data.has_sales": False},
    "data_purchases": {"data.has_purchases": False},
    "data_bank": {"data.has_bank": False},
    "data_costs": {"data.has_costs": False},
    "data_import_profile": {"data.has_profile_ccy": False},
    "data_stale": {"data.stale_days": 90},
    "data_tax_regime": {"data.has_tax_regime": False},
}


def test_every_rule_has_a_synthetic_example():
    ids = {r["id"] for r in E.rules()}
    assert ids == set(POSITIVE), (ids ^ set(POSITIVE))
    cats = E.rule_counts()
    assert sum(cats.values()) >= 40 and all(n >= 1 for n in cats.values()), cats


def test_quiet_business_triggers_no_rules():
    assert E.evaluate_all(mk()) == []


@pytest.mark.parametrize("rule", E.rules(), ids=lambda r: r["id"])
def test_rule_positive_and_negative(rule):
    pos = mk(_over=POSITIVE[rule["id"]])
    cand = E.evaluate_rule(rule, pos)
    assert cand is not None, f"{rule['id']} не сработало на положительных фактах"
    assert cand.category == rule["category"] and cand.urgency in E.URGENCIES
    assert cand.due >= TODAY and cand.priority > 0
    for txt in (cand.title, cand.text):
        assert "н/д" not in txt and "{" not in txt and "[[" not in txt and "None" not in txt, txt
    assert "Ситуация" in cand.text and ("Варианты" in cand.text or "Как устранить" in cand.text)
    if cand.effect_lo is not None:
        assert 0 < cand.effect_lo <= cand.effect_hi and "₽" in cand.text
    assert cand.explanation["facts"], "нет фактов с источниками для объяснения"
    assert all(f["source"] and f["label"] for f in cand.explanation["facts"])
    assert E.evaluate_rule(rule, mk()) is None                              # отрицательный пример: спокойный бизнес


def test_missing_facts_make_rules_silent_not_crash():
    f = F.Facts(today=TODAY)
    assert E.evaluate_all(f) == [] or all(c.category == "данные" for c in E.evaluate_all(f))


def test_priority_is_effect_times_urgency_times_confidence():
    f = mk(_over={**POSITIVE["fx_hedge_risk"]})
    c = E.evaluate_all(f)[0]
    w = E.catalogue()["defaults"]["urgency_weight"][c.urgency]
    assert c.priority == pytest.approx(c.effect_mid * w * c.confidence)
    short = mk(_over={**POSITIVE["fx_hedge_risk"], "rev.history_months": 4})
    c2 = E.evaluate_all(short)[0]
    assert c2.confidence < c.confidence and c2.priority < c.priority          # меньше истории – меньше доверия
    f2 = mk(_over={**POSITIVE["cash_gap_high"], **POSITIVE["fx_hedge_risk"]})
    order = [c.rule_id for c in E.evaluate_all(f2)]
    assert order == sorted(order, key=lambda r: -next(c.priority for c in E.evaluate_all(f2) if c.rule_id == r))


def test_effect_text_and_formats():
    assert E.effect_text(None, None) == "оценить в рублях нельзя"
    assert E.effect_text(100_000, 100_000) == "около 100 000 ₽"
    assert E.effect_text(100_000, 200_000) == "от 100 000 ₽ до 200 000 ₽"
    assert E.fmt(0.123, "frac") == "12%" and E.fmt(date(2027, 2, 1), "month_in") == "феврале 2027"
    assert E.fmt(None, "rub") == "н/д"


# ---------------------------------------------------------------- чистые расчёты фактов

def test_season_calc_finds_next_peak_and_trough():
    factors = [0.86, 1.35, 1.63, 0.91, 0.99, 0.84, 0.74, 0.82, 1.0, 0.93, 0.96, 0.97]
    s = F.season_calc(factors, TODAY, 1_700_000)
    assert s["peak_month"] == 2 and s["peak_months"] == [2, 3] and s["peak_date"] == date(2027, 2, 1)
    assert s["peak_in_days"] == (date(2027, 2, 1) - TODAY).days
    assert s["peak_extra_rub"] == pytest.approx(1_700_000 * (0.35 + 0.63))
    assert s["trough_month"] == 1 and s["trough_in_days"] == (date(2027, 1, 1) - TODAY).days
    assert s["trough_depth_pct"] == pytest.approx(14.0) and s["trough_gap_rub"] == pytest.approx(1_700_000 * 0.14)
    assert s["phase"] in ("rising", "falling", "flat")
    flat = F.season_calc([1.0] * 12, TODAY, 1_000_000)
    assert "peak_date" not in flat and "trough_date" not in flat
    in_peak = F.season_calc(factors, date(2027, 3, 10), 1_000_000)
    assert in_peak["in_peak_now"] and in_peak["peak_in_days"] == 0


def test_price_suggest_is_bounded_by_category_growth():
    assert F.price_suggest(5.8, 5.3, 0.81) == 4.7
    assert F.price_suggest(20, 30, 0.9) == 10.0                      # не больше 10%
    assert F.price_suggest(0.5, 2, 0.8) == 1.0                       # не меньше 1%
    assert F.price_suggest(None, 2, 0.8) is None


# ---------------------------------------------------------------- справочник мер

def test_support_programs_are_verified_and_matched_by_facts():
    st = programs.stats()
    assert st["unverified"] == 0 and st["verified"] >= 4 and st["total"] == st["verified"]
    assert all(p["url"].startswith("https://") and p["checked_at"] for p in programs.programs())
    kz = programs.match(mk())                                        # Татарстан (92)
    ids = {p["id"] for p in kz}
    assert {"fed_rgo_surety", "fed_gmfo_microloan", "tat_fpp_microfinance"} <= ids and "fed_psk_working_capital" not in ids
    other = programs.match(mk(_over={"biz.region_code": "45", "biz.is_priority_sector": True}))
    ids2 = {p["id"] for p in other}
    assert "tat_fpp_microfinance" not in ids2 and "fed_psk_working_capital" in ids2
    rostov = programs.match(mk(_over={"biz.region_code": "60"}))
    assert "fed_psk_working_capital" in {p["id"] for p in rostov}


# ---------------------------------------------------------------- аргументы для цены

def test_pricing_arguments_use_concrete_numbers_and_honest_fallback():
    f = mk(_over={"price.cost_growth_pct": 5.8, "price.out_growth_pct": 5.3, "price.suggest_pct": 4.7, "macro.fx_growth_base": 6.0,
                  "prof.import_share": 0.55})
    p = pricing.pricing_arguments(f)
    assert p["available"] and "4,7%" in p["customer_text"] and "5,8%" in p["customer_text"] and "55%" in p["customer_text"]
    assert "6%" in p["b2b_text"] and "предоплат" in p["b2b_text"] and p["numbers"]["cost_growth_pct"] == 5.8
    assert p["sources"] and date.fromisoformat(p["effective"]) > TODAY
    assert pricing.pricing_arguments(f, percent=3.0)["percent"] == 3.0
    empty = pricing.pricing_arguments(F.Facts(today=TODAY))
    assert not empty["available"] and "данных" in empty["reason"]


# ---------------------------------------------------------------- запись в actions

@pytest.fixture
def db_env(app_env):  # noqa: F811
    from db.models import Business, User
    from db.session import SessionLocal
    make, _ = app_env
    db = SessionLocal()
    u = User(email="adv@example.com", password_hash="x")
    db.add(u)
    db.commit()
    b = Business(user_id=u.id, name="Тест")
    db.add(b)
    db.commit()
    yield db, b.id
    db.close()


def _cands(*rids: str, **over) -> list:
    ids = set(rids)
    f = mk(_over={k: v for r in rids for k, v in POSITIVE[r].items()} | over)
    return E.evaluate_all(f, [r for r in E.rules() if r["id"] in ids])


def test_sync_creates_dedups_and_refreshes(db_env):
    from sqlalchemy import select

    from db.models import Action, Alert
    db, bid = db_env
    cs = _cands("season_trough_soon", "fx_hedge_risk", "support_news")
    r1 = E.sync(db, bid, cs, TODAY)
    assert r1["created"] == 3
    r2 = E.sync(db, bid, cs, TODAY)
    assert r2["created"] == 0 and r2["refreshed"] == 3
    rows = list(db.scalars(select(Action).where(Action.business_id == bid)))
    assert len(rows) == 3 and {a.status for a in rows} == {"open"}
    a = next(a for a in rows if a.rule_id == "fx_hedge_risk")
    assert a.category == "закупки" and a.effect_low < a.effect_rub < a.effect_high and a.explanation["facts"] and a.priority > 0
    alerts = list(db.scalars(select(Alert).where(Alert.business_id == bid, Alert.kind == "advice")))
    assert len(alerts) == 1 and any(s.get("rule_id") == "season_trough_soon" for s in alerts[0].sources)   # тревога только для «сейчас»
    E.sync(db, bid, cs, TODAY)
    assert len(list(db.scalars(select(Alert).where(Alert.business_id == bid, Alert.kind == "advice")))) == 1


def test_done_respects_cooldown_snooze_and_dismiss(db_env):
    from sqlalchemy import select

    from db.models import Action, Alert
    db, bid = db_env
    cs = _cands("season_trough_soon", "fx_hedge_risk", "support_news")
    E.sync(db, bid, cs, TODAY)
    acts = {a.rule_id: a for a in db.scalars(select(Action).where(Action.business_id == bid))}
    E.set_status(db, acts["season_trough_soon"], "done")
    assert db.scalars(select(Alert).where(Alert.business_id == bid, Alert.kind == "advice", Alert.done_at.is_(None))).first() is None
    E.set_status(db, acts["fx_hedge_risk"], "snoozed", TODAY + timedelta(days=10))
    E.set_status(db, acts["support_news"], "dismissed", reason="уже подали заявку")
    r = E.sync(db, bid, cs, TODAY)
    assert r["created"] == 0 and r["skipped"] == 3                                   # молчат: cooldown и отсрочка
    assert acts["support_news"].status_reason == "уже подали заявку" and acts["support_news"].status == "dismissed"
    r = E.sync(db, bid, cs, TODAY + timedelta(days=11))                              # отсрочка прошла – вернулось в план
    assert r["reopened"] == 1 and acts["fx_hedge_risk"].status == "open" and acts["fx_hedge_risk"].snoozed_until is None
    E.sync(db, bid, cs, TODAY + timedelta(days=11))
    old = datetime.now(UTC) - timedelta(days=400)                                    # давний «Сделано» – правило снова актуально
    acts["season_trough_soon"].closed_at = old
    db.commit()
    r = E.sync(db, bid, cs, TODAY + timedelta(days=11))
    assert r["created"] >= 1
    assert len(list(db.scalars(select(Action).where(Action.business_id == bid, Action.rule_id == "season_trough_soon")))) == 2


def test_open_action_becomes_obsolete_when_condition_disappears(db_env):
    from sqlalchemy import select

    from db.models import Action
    db, bid = db_env
    E.sync(db, bid, _cands("fx_hedge_risk", "support_news"), TODAY)
    r = E.sync(db, bid, _cands("support_news"), TODAY)
    assert r["obsolete"] == 1
    st = {a.rule_id: a.status for a in db.scalars(select(Action).where(Action.business_id == bid))}
    assert st == {"fx_hedge_risk": "obsolete", "support_news": "open"}
    assert [a.rule_id for a in E.list_actions(db, bid)] == ["support_news"]


def test_tax_signal_actions_are_continued_not_duplicated(db_env):
    from sqlalchemy import select

    from db.models import Action
    db, bid = db_env
    db.add(Action(business_id=bid, rule_id="tax_switch_ooo_usn6_ooo_usn15", title="Рассмотреть переход", effect_rub=393849, status="open"))
    db.commit()
    E.sync(db, bid, _cands("tax_switch"), TODAY)
    rows = list(db.scalars(select(Action).where(Action.business_id == bid)))
    assert len(rows) == 1 and rows[0].category == "налоги" and rows[0].explanation["facts"] and rows[0].effect_low is not None
    # закрыли – налоговый модуль новую запись не создаёт
    E.set_status(db, rows[0], "dismissed", reason="не подходит")
    from db.models import Business
    from engine.tax import signals
    signals._upsert_action(db, db.get(Business, bid), "tax_switch_ooo_usn6_ooo_usn15", "t", 1.0, None)
    db.commit()
    assert len(list(db.scalars(select(Action).where(Action.business_id == bid)))) == 1


def test_top_actions_and_listing_order(db_env):
    db, bid = db_env
    E.sync(db, bid, _cands("support_news", "fx_hedge_risk", "season_trough_soon", "data_stale"), TODAY)
    plan = E.list_actions(db, bid)
    assert [a.urgency for a in plan] == sorted([a.urgency for a in plan], key=E.URGENCIES.index)
    assert [a["rule_id"] for a in E.top_actions(db, bid, 2)] == [a.rule_id for a in sorted(plan, key=lambda a: -a.priority)[:2]]
    assert all(a.category == "данные" for a in E.list_actions(db, bid, category="данные"))


# ---------------------------------------------------------------- API

def test_actions_api_flow_access_and_validation(app_env):  # noqa: F811
    from db.models import Action
    from db.session import SessionLocal
    make, _ = app_env
    a = make("a@example.com")
    b = make("b@example.com")
    bid = a.post("/api/businesses", json={"name": "Моё"}, headers=H).json()["id"]
    db = SessionLocal()
    E.sync(db, bid, _cands("season_trough_soon", "fx_hedge_risk", "data_stale", "support_news"), TODAY)
    ids = {x.rule_id: x.id for x in db.query(Action).filter_by(business_id=bid)}
    r = a.get(f"/api/businesses/{bid}/actions").json()
    assert [i["urgency"] for i in r["items"]][0] == "сейчас" and r["counts"]["сезон"] == 1 and "support" in r
    assert all(i["effect_note"] for i in r["items"] if i["effect_rub"])
    assert a.get(f"/api/businesses/{bid}/actions", params={"category": "данные"}).json()["items"][0]["rule_id"] == "data_stale"
    assert a.get(f"/api/businesses/{bid}/actions", params={"category": "нет"}).status_code == 422
    assert b.get(f"/api/businesses/{bid}/actions").status_code == 404                      # чужой бизнес
    assert b.get(f"/api/actions/{ids['fx_hedge_risk']}/explain").status_code == 404
    assert b.patch(f"/api/actions/{ids['fx_hedge_risk']}", json={"status": "done"}, headers=H).status_code == 404
    ex = a.get(f"/api/actions/{ids['fx_hedge_risk']}/explain").json()
    assert ex["facts"] and ex["confidence"]["total"] > 0 and "Приоритет" in ex["how"] and "Оценка" in ex["effect_note"]
    assert a.patch(f"/api/actions/{ids['fx_hedge_risk']}", json={"status": "done"}).status_code == 403   # без CSRF-заголовка
    # сделано -> уходит из плана, попадает в историю
    d = a.patch(f"/api/actions/{ids['fx_hedge_risk']}", json={"status": "done"}, headers=H).json()
    assert d["status"] == "done" and d["closed_at"]
    assert ids["fx_hedge_risk"] not in [i["id"] for i in a.get(f"/api/businesses/{bid}/actions").json()["items"]]
    hist = a.get(f"/api/businesses/{bid}/actions", params={"view": "history"}).json()["items"]
    assert [i["id"] for i in hist] == [ids["fx_hedge_risk"]]
    # отложить: дата обязательна и в будущем
    p = f"/api/actions/{ids['data_stale']}"
    assert a.patch(p, json={"status": "snoozed"}, headers=H).status_code == 422
    assert a.patch(p, json={"status": "snoozed", "until": "2020-01-01"}, headers=H).status_code == 422
    until = (date.today() + timedelta(days=7)).isoformat()
    s = a.patch(p, json={"status": "snoozed", "until": until}, headers=H).json()
    assert s["status"] == "snoozed" and s["snoozed_until"] == until
    # не актуально: нужна причина
    p2 = f"/api/actions/{ids['support_news']}"
    assert a.patch(p2, json={"status": "dismissed"}, headers=H).status_code == 422
    dd = a.patch(p2, json={"status": "dismissed", "reason": "не наш регион"}, headers=H).json()
    assert dd["status"] == "dismissed" and dd["status_reason"] == "не наш регион"
    assert a.patch(p2, json={"status": "open"}, headers=H).json()["status"] == "open"          # вернуть в план
    assert a.patch(p2, json={"status": "bogus"}, headers=H).status_code == 422
    assert a.get("/api/actions/99999/explain").status_code == 404
    db.close()


def test_demo_actions_are_readable_but_not_editable_and_pricing_endpoint(app_env, monkeypatch):  # noqa: F811
    from db.models import Action
    from db.session import SessionLocal
    make, _ = app_env
    a = make("a@example.com")
    did = a.post("/api/demo", headers=H).json()["id"]
    db = SessionLocal()
    E.sync(db, did, _cands("fx_hedge_risk"), TODAY)
    aid = db.query(Action).filter_by(business_id=did).first().id
    assert a.get(f"/api/businesses/{did}/actions").status_code == 200
    assert a.patch(f"/api/actions/{aid}", json={"status": "done"}, headers=H).status_code == 403
    monkeypatch.setattr(F, "build", lambda db_, biz, today=None: mk(_over={"price.cost_growth_pct": 5.8, "price.out_growth_pct": 5.3,
                                                                          "price.suggest_pct": 4.7}))
    r = a.post(f"/api/businesses/{did}/pricing-arguments", json={}, headers=H).json()
    assert r["available"] and "4,7%" in r["customer_text"]
    assert a.post(f"/api/businesses/{did}/pricing-arguments", json={"percent": 99}, headers=H).status_code == 422
    assert a.post(f"/api/businesses/{did}/pricing-arguments", json={}).status_code == 403
    db.close()


def test_advice_job_is_queued_nightly_and_after_tax_and_events(app_env):  # noqa: F811
    from sqlalchemy import select

    from db.models import Business, Job
    from db.session import SessionLocal
    from engine.business import jobs
    make, _ = app_env
    a = make("a@example.com")
    bid = a.post("/api/businesses", json={"name": "Моё"}, headers=H).json()["id"]
    db = SessionLocal()
    jobs.enqueue_nightly(db)
    kinds = {j.kind for j in db.scalars(select(Job).where(Job.status == "queued"))}
    assert "advice_recompute" in kinds
    jobs.register_handlers()
    assert "advice_recompute" in jobs.HANDLERS
    assert db.get(Business, bid) is not None
    db.close()


# ---------------------------------------------------------------- группы альтернатив

def test_overlap_groups_are_declared_for_the_alternative_rules():
    g = {r["id"]: r.get("overlap_group") for r in E.rules()}
    assert {g[i] for i in ("fx_hedge_risk", "purchase_price_lock", "purchase_import_suppliers", "fx_prepurchase")} == {"fx_purchase"}
    assert {g[i] for i in ("price_raise_inflation", "price_window_raise", "price_margin_mix")} == {"pricing"}
    assert {g[i] for i in ("season_cash_reserve", "cash_gap_watch", "credit_refinance", "credit_floating_risk")} == {"cash_credit"}


def _fx_group_facts():
    return {**POSITIVE["fx_hedge_risk"], **POSITIVE["purchase_price_lock"], **POSITIVE["purchase_import_suppliers"],
            "prof.import_share": 0.6, "cost.sh_purchases": 0.5}


def test_group_keeps_primary_and_attaches_alternatives_with_max_not_sum(db_env):
    from sqlalchemy import select

    from db.models import Action
    db, bid = db_env
    f = mk(_over={**_fx_group_facts(), **POSITIVE["data_stale"], **POSITIVE["support_news"]})
    cands = E.evaluate_all(f)
    E.sync(db, bid, cands, TODAY)
    rows = [a for a in db.scalars(select(Action).where(Action.business_id == bid)) if a.status == "open"]
    fx = [c for c in cands if c.rule_id in ("fx_hedge_risk", "purchase_price_lock", "purchase_import_suppliers")]
    assert len(fx) == 3
    pv = E.plan_view(db, bid)
    prim = [d for d in pv["items"] if d["overlap_group"] == "fx_purchase"]
    assert len(prim) == 1                                                        # одно главное действие на группу
    p = prim[0]
    best = max(fx, key=lambda c: c.priority)
    assert p["rule_id"] == best.rule_id and {a["rule_id"] for a in p["alternatives"]} == {c.rule_id for c in fx} - {best.rule_id}
    assert all(a["status"] == "open" for a in p["alternatives"])                 # альтернативы остаются действиями
    assert p["group_effect_rub"] == max(c.effect_mid for c in fx) != sum(c.effect_mid for c in fx)
    # итог плана: по одному значению на группу, а не сумма всех действий
    singles = [d["effect_rub"] for d in pv["items"] if not d["overlap_group"] and d["effect_rub"] is not None]
    assert pv["total_effect_rub"] == pytest.approx(round(p["group_effect_rub"] + sum(singles), -2))
    assert pv["total_effect_rub"] < sum(a.effect_rub for a in rows if a.effect_rub is not None)
    assert "не прибавляются" in pv["total_note"]
    assert pv["counts"]["закупки"] == 1


def test_pulse_takes_one_action_per_group_and_prefers_urgent_with_comparable_effect(db_env):
    db, bid = db_env
    over = {**_fx_group_facts(), **POSITIVE["price_raise_inflation"], **POSITIVE["price_window_raise"], **POSITIVE["price_margin_mix"],
            **POSITIVE["cash_gap_watch"], **POSITIVE["credit_refinance"], **POSITIVE["cost_rent_indexation"]}
    E.sync(db, bid, E.evaluate_all(mk(_over=over)), TODAY)
    top = E.top_actions(db, bid, 3)
    groups = [t["overlap_group"] for t in top if t["overlap_group"]]
    assert len(groups) == len(set(groups)) and len(top) == 3                     # разнообразие: по одному из группы
    # «сейчас» с сопоставимым эффектом поднимается наверх
    from db.models import Action
    ref = max(d["effect_rub"] for d in E.group_open(list(db.query(Action).filter_by(business_id=bid, status="open"))))
    E.sync(db, bid, E.evaluate_all(mk(_over={**over, **POSITIVE["cash_gap_high"], "cash.shortfall_p10": ref * 2})), TODAY)
    assert E.top_actions(db, bid, 3)[0]["urgency"] == "сейчас"
    # а слабое «сейчас» (эффект меньше половины наибольшего) место не отнимает
    low = [d for d in E.group_open(list(db.query(Action).filter_by(business_id=bid, status="open"))) if d["urgency"] == "сейчас"]
    assert all(d["effect_rub"] is None or d["effect_rub"] >= 0.5 * ref for d in low[:1])
