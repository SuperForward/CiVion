"""Этап 7, налоги: календарь, пороги, сигналы, наблюдение за законами, API (калькулятор, бизнес, админ-очередь)."""

import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.tax import calc, lawwatch, signals, timeline  # noqa: E402
from engine.tax import calendar as cal  # noqa: E402
from test_business_api import H, app_env  # noqa: E402,F401


def test_calendar_weekend_shift_and_filters():
    ev = cal.upcoming(date(2026, 11, 19), 3, form="ООО", regime="УСН 6%")
    assert any(e["date"] == "2026-11-30" and e["moved"] and e["nominal"] == "2026-11-28" for e in ev)      # 28.11.2026 – суббота
    ip = cal.build(2026, "ИП", "УСН 6%", has_employees=False)
    titles = [e["title"] for e in ip]
    assert any("Фиксированные взносы ИП" in t for t in titles) and not any("работников" in t for t in titles)
    assert not any("НДС" in t for t in titles)                                   # УСН без НДС – платежей по НДС нет
    assert any("НДС" in e["title"] for e in cal.build(2026, "ИП", "УСН 6%", vat_payer=True))
    ooo = cal.build(2026, "ООО", "ОСНО")
    assert any("налогу на прибыль" in e["title"] for e in ooo) and not any("3-НДФЛ" in e["title"] for e in ooo)
    assert all(e["norm"] and e["source_url"].startswith("https://") for e in ip)


def _series(monthly, start=date(2026, 1, 1)):
    out, d = [], start
    for v in monthly:
        out.append((d, float(v)))
        d = date(d.year + d.month // 12, d.month % 12 + 1, 1)
    return out


def test_timeline_vat_threshold_crossing_month():
    s = _series([2_000_000] * 14)                       # 10 месяцев = ровно 20 млн (не больше), 11-й месяц превышает
    th = {t["id"]: t for t in timeline.build(s, "УСН 6%", date(2026, 3, 10))}
    assert th["vat_exempt"]["crossing_month"] == "2026-11-01"
    assert th["vat_exempt"]["months_from_now"] == 8 and not th["vat_exempt"]["already"]
    assert "с 1-го числа следующего месяца (12.2026)" in th["vat_exempt"]["consequence"]
    assert th["usn_limit"]["crossing_month"] is None
    assert all(t["crossing_month"] is None for t in timeline.build(_series([100_000] * 12), "УСН 6%", date(2026, 1, 1)))
    assert timeline.build(s, "ОСНО", date(2026, 3, 10)) == []
    # уже превышено до текущего месяца
    t2 = {t["id"]: t for t in timeline.build(s, "УСН 6%", date(2026, 12, 15))}
    assert t2["vat_exempt"]["already"] is True


def test_timeline_resets_each_january():
    s = _series([1_000_000] * 24)                       # 12 млн в год: порог 20 млн не достигается ни в одном году
    th = {t["id"]: t for t in timeline.build(s, "УСН 6%", date(2026, 1, 1))}
    assert th["vat_exempt"]["crossing_month"] is None


def test_signal_thresholds_30k_and_5_percent():
    biz = SimpleNamespace(legal_form="ООО", tax_regime="УСН 6%")
    inp = calc.TaxInput(year=2027, revenue=10_000_000, expenses=8_000_000).clean()
    d = signals.decision(None, biz, inp, date(2026, 11, 19))
    assert d["signal"] and d["rule_id"].startswith("tax_switch_ooo_usn6_") and d["saving"] >= 30_000
    assert d["saving_share"] >= 0.05 and d["disclaimer"] and d["plan"]["steps"]
    inp2 = calc.TaxInput(year=2027, revenue=3_000_000, expenses=0).clean()
    biz2 = SimpleNamespace(legal_form="ИП", tax_regime="УСН 6%")
    d2 = signals.decision(None, biz2, inp2, date(2026, 11, 19))
    assert not d2["signal"] or (d2["saving"] >= 30_000 and d2["saving_share"] >= 0.05)
    assert signals.rule_id(("ООО", "УСН 6%"), ("ИП", "ПСН")) == "tax_switch_ooo_usn6_ip_psn"
    assert signals.decision(None, SimpleNamespace(legal_form=None, tax_regime=None), inp, date(2026, 11, 19)) is None
    assert signals.switch_plan(("ИП", "УСН 6%"), ("ИП", "ОСНО"), date(2026, 11, 19))["deadline"] == "2027-01-15"
    assert signals.switch_plan(("ИП", "ОСНО"), ("ИП", "УСН 15%"), date(2026, 11, 19))["deadline"] == "2026-12-31"


def test_lawwatch_filters_and_parses():
    from engine.news.acts import is_tax_code_amendment as f
    assert f("О внесении изменений в часть вторую Налогового кодекса Российской Федерации")
    assert f("О внесении изменения в статью 346-17 части второй Налогового кодекса Российской Федерации")
    assert not f("О ратификации Договора между Российской Федерацией и Республикой Никарагуа о выдаче")
    assert not f("О внесении изменений в Бюджетный кодекс Российской Федерации")
    page = ('<div class="o_top" data-law_number="37773-9"><a href="/bill/37773-9">37773-9</a></div><div class="o_txt">'
            '<div class="fw500">О внесении изменений в Налоговый кодекс Российской Федерации &quot;X&quot;</div></div></td>'
            '<td class="">\n 18.11.2026\n </td>')
    rows = lawwatch.parse_bills(page)
    assert rows == [{"kind": "bill", "ref": "37773-9", "number": "37773-9", "title": 'О внесении изменений в Налоговый кодекс Российской Федерации "X"',
                     "published_on": date(2026, 11, 18), "url": "https://sozd.duma.gov.ru/bill/37773-9"}]


def test_tax_calc_anonymous_validation_and_rate_limit(app_env, monkeypatch):  # noqa: F811
    make, _ = app_env
    from fastapi.testclient import TestClient

    import api.app as srv
    monkeypatch.setenv("CIVION_TAX_CALC_RATE", "2")
    with TestClient(srv.app) as anon:
        body = {"year": 2026, "revenue": 3_000_000, "current_form": "ИП", "current_regime": "УСН 6%"}
        r = anon.post("/api/tax/calc", json=body, headers=H)
        assert r.status_code == 200
        j = r.json()
        assert len(j["rows"]) == 12 and j["best"] and j["disclaimer"]
        row = next(x for x in j["rows"] if x["id"] == "ИП|УСН 6%")
        assert row["total"] == 180_000                      # тот же эталон, что usn6_ip_no_staff_mid
        assert anon.post("/api/tax/calc", json={"revenue": -5}, headers=H).status_code == 422
        assert anon.post("/api/tax/calc", json=body, headers=H).status_code == 200          # лимит 2 запроса в минуту (422 не считается)
        assert anon.post("/api/tax/calc", json=body, headers=H).status_code == 429
        assert anon.post("/api/tax/calc", json=body).status_code == 403                    # без заголовка CSRF
        monkeypatch.setenv("CIVION_TAX_CALC_RATE", "100")
        assert anon.post("/api/tax/calc", json={**body, "activity": "космос"}, headers=H).status_code == 422
        assert anon.post("/api/tax/calc", json={**body, "year": 2031}, headers=H).status_code == 422
        assert anon.post("/api/tax/calc", json={**body, "current_regime": "Х"}, headers=H).status_code == 422
        cal_r = anon.get("/api/tax/calendar?year=2026&form=ИП&regime=УСН 6%")
        assert cal_r.status_code == 200 and cal_r.json()["items"]
        assert anon.get("/api/tax/calendar?regime=Х").status_code == 422
        rules = anon.get("/api/tax/rules?year=2026").json()
        assert rules["total"] == len(rules["items"]) and 0 < rules["verified"] < rules["total"]
        assert all("source_url" in p and "norm" in p for p in rules["items"])


def test_business_taxes_access_and_demo_signals(app_env):  # noqa: F811
    make, _ = app_env
    a, b = make("a@example.com"), make("b@example.com")
    bid = a.post("/api/businesses", json={"name": "Ромашка", "city_id": "kazan", "legal_form": "ООО", "tax_regime": "УСН 6%",
                                           "employees": 3}, headers=H).json()["id"]
    r0 = a.get(f"/api/businesses/{bid}/taxes").json()
    assert r0["available"] is False and "выручка" in r0["reason"]
    assert b.get(f"/api/businesses/{bid}/taxes").status_code == 404
    from fastapi.testclient import TestClient

    import api.app as srv
    with TestClient(srv.app) as anon:
        assert anon.get(f"/api/businesses/{bid}/taxes").status_code == 401
    d = a.post("/api/demo", headers=H).json()
    t = b.get(f"/api/businesses/{d['id']}/taxes").json()
    assert t["available"] and len(t["comparison"]) == 12 and t["recommendation"]
    assert t["thresholds"] and t["calendar"] is not None and t["disclaimer"]
    assert any(r["id"] == "ИП|ПСН" and (r["needs_input"] or not r["eligible"]) for r in t["comparison"])
    # сигналы: пересчёт создаёт действие и уведомление, повтор их не дублирует
    from db.models import Action, Alert
    from db.session import SessionLocal
    from engine.business import demo as demo_mod
    db = SessionLocal()
    biz = demo_mod.find_demo(db)
    res = signals.refresh(db, biz, today=date(2026, 11, 19))
    res2 = signals.refresh(db, biz, today=date(2026, 11, 19))
    assert res == res2
    acts = db.query(Action).filter(Action.business_id == biz.id, Action.rule_id.like("tax_switch_%"), Action.status == "open").all()
    alerts = db.query(Alert).filter(Alert.business_id == biz.id, Alert.kind == "tax_switch", Alert.done_at.is_(None)).all()
    if res["switch"]:
        assert len(acts) == 1 == len(alerts) and acts[0].rule_id == res["switch"] and float(acts[0].effect_rub) >= 30_000
        assert "Ориентир" in alerts[0].body and alerts[0].action
    db.close()


def test_admin_tax_reviews_queue(app_env):  # noqa: F811
    make, _ = app_env
    a, adm = make("a@example.com"), make("boss@example.com")
    from db.models import User
    from db.session import SessionLocal
    db = SessionLocal()
    db.query(User).filter(User.email == "boss@example.com").update({"role": "admin"})
    db.commit()
    first = {"kind": "law", "ref": "0001202511280017", "number": "425-ФЗ", "published_on": date(2025, 11, 28),
             "title": "О внесении изменений в части первую и вторую Налогового кодекса",
             "url": "http://publication.pravo.gov.ru/document/0001202511280017"}
    second = {"kind": "bill", "ref": "37773-9", "number": "37773-9", "title": "О внесении изменений в Налоговый кодекс",
              "published_on": date(2026, 11, 18), "url": "https://sozd.duma.gov.ru/bill/37773-9"}
    assert lawwatch.upsert(db, [first, second]) == 2
    assert lawwatch.upsert(db, [{**first, "title": "t"}]) == 0
    db.close()
    assert a.get("/api/admin/tax-reviews").status_code == 403
    assert a.patch("/api/admin/tax-reviews/1", json={"status": "applied"}, headers=H).status_code == 403
    lst = adm.get("/api/admin/tax-reviews").json()
    assert lst["counts"]["new"] == 2 and [i["number"] for i in lst["items"]] == ["37773-9", "425-ФЗ"]
    rid = lst["items"][1]["id"]
    assert adm.patch(f"/api/admin/tax-reviews/{rid}", json={"status": "bogus"}, headers=H).status_code == 422
    p = adm.patch(f"/api/admin/tax-reviews/{rid}", json={"status": "applied", "note": "учтено в 2026.yaml"}, headers=H).json()
    assert p["status"] == "applied" and p["reviewer"] == "boss@example.com" and p["note"] == "учтено в 2026.yaml" and p["reviewed_at"]
    assert adm.get("/api/admin/tax-reviews?status=new").json()["counts"] == {"new": 1, "reviewed": 0, "applied": 1, "ignored": 0}
    assert adm.post("/api/admin/tax-reviews/sync", headers=H).json()["queued"] is True
