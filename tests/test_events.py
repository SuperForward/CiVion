"""Этап 8, события и новости: сбор в единый формат, склейка дублей, регионы и ОКВЭД, правила знака и силы, классификатор на
отложенной разметке, оценка влияния в рублях, значимость и тревоги, API ленты."""

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.events import classify as C  # noqa: E402
from engine.events import collect, dedup, impact, kinds, okved, regions, service, store  # noqa: E402
from test_business_api import H, app_env  # noqa: E402,F401
from test_business_engine import _ctx, _inp  # noqa: E402

NOW = datetime(2026, 11, 19, 12, 0, tzinfo=UTC)


# ---------------------------------------------------------------- сбор

def test_collect_normalises_all_sources(tmp_path):
    rss = tmp_path / "rss"
    rss.mkdir()
    (rss / "2026-11-18.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in [
        {"title": "ЦБ снизил ключевую ставку // подзаголовок", "link": "https://x.ru/1", "published": "2026-11-18T10:00:00+03:00",
         "source": "rbc", "rubric": "Экономика"},
        {"title": "Без даты", "link": "https://x.ru/2", "published": "", "source": "rbc"}]) + "\n", encoding="utf-8")
    since = pd.Timestamp("2026-11-01", tz="UTC")
    df = collect.collect_rss(since, rss)
    assert list(df.columns) == collect.COLS and len(df) == 1
    assert df.iloc[0]["title"] == "ЦБ снизил ключевую ставку" and df.iloc[0]["kind_raw"] == "Экономика"
    assert str(df.iloc[0]["published_at"].tz) == "UTC"

    tg = tmp_path / "tg"
    tg.mkdir()
    (tg / "minfin.jsonl").write_text(json.dumps({"date": "2026-11-18T09:00:00+03:00", "link": "https://t.me/minfin/5",
                                                  "text": "Минфин сообщил о новых льготах. Подробности в канале."}, ensure_ascii=False) + "\n",
                                     encoding="utf-8")
    t = collect.collect_telegram(since, tg)
    assert t.iloc[0]["title"] == "Минфин сообщил о новых льготах" and t.iloc[0]["source"] == "tg:minfin"       # только первое предложение

    acts = tmp_path / "acts"
    acts.mkdir()
    (acts / "pravo_laws.json").write_text(json.dumps([{"eoNumber": "0001202611170001", "name": "О внесении изменений в Налоговый кодекс",
                                                       "publishDateShort": "2026-11-17T00:00:00"}], ensure_ascii=False), encoding="utf-8")
    a = collect.collect_acts(since, acts)
    assert a.iloc[0]["source"] == "pravo.gov.ru" and a.iloc[0]["url"].endswith("0001202611170001") and a.iloc[0]["kind_raw"] == "law"

    gd = tmp_path / "gdelt.parquet"
    pd.DataFrame([{"root_code": "18", "geo_name": "Kazan, Tatarstan, Russia", "date_added": "2026-11-18 08:00:00", "url": "https://g.ru/a"},
                  {"root_code": "04", "geo_name": "Moscow", "date_added": "2026-11-18 08:00:00", "url": "https://g.ru/b"}]).to_parquet(gd)
    g = collect.collect_gdelt(since, gd)
    assert len(g) == 1 and g.iloc[0]["title"] == "Нападения: Kazan"                       # разговоры (корень 04) не берём
    assert collect.collect_gdelt(since, tmp_path / "нет.parquet").empty                  # нет файла – пустой источник, не ошибка


def test_collect_taxwatch_from_review_queue(app_env):  # noqa: F811
    from datetime import date

    from db.models import TaxRuleReview
    from db.session import SessionLocal
    db = SessionLocal()
    db.add(TaxRuleReview(kind="law", ref="1", number="425-ФЗ", title="О внесении изменений в НК РФ", published_on=date(2026, 11, 10),
                         url="http://publication.pravo.gov.ru/document/1"))
    db.commit()
    df = collect.collect_taxwatch(pd.Timestamp("2026-11-01", tz="UTC"), db)
    db.close()
    assert len(df) == 1 and df.iloc[0]["title"].startswith("Закон 425-ФЗ") and df.iloc[0]["kind_raw"] == "tax_law"


# ---------------------------------------------------------------- дедупликация

def _items(rows):
    return pd.DataFrame([{"id": f"e{i}", "published_at": pd.Timestamp(t, tz="UTC"), "source": s, "title": ti, "url": f"https://{s}/{i}",
                          "kind_raw": ""} for i, (t, s, ti) in enumerate(rows)])


def test_dedup_merges_one_story_from_five_sources_keeps_earliest():
    df = _items([
        ("2026-11-18 10:00", "tass", "Госдума приняла закон о повышении штрафов за экономические преступления"),
        ("2026-11-18 10:20", "rbc", "ГД приняла закон о повышении штрафов за экономические преступления"),
        ("2026-11-18 11:00", "interfax", "Госдума приняла закон о повышении штрафов за экономические преступления."),
        ("2026-11-18 12:00", "lenta", "Госдума приняла закон о повышении штрафов за экономические преступления"),
        ("2026-11-19 08:00", "kommersant", "Госдума приняла закон о повышении штрафов за экономические преступления"),
        ("2026-11-18 10:30", "tass", "ЦБ оставил ключевую ставку без изменений"),
    ])
    m = dedup.merge(df)
    assert len(m) == 2
    story = m[m["title"].str.contains("штрафов")].iloc[0]
    assert story["source"] == "tass" and story["published_at"] == pd.Timestamp("2026-11-18 10:00", tz="UTC")      # самый ранний
    assert {a["source"] for a in story["also_in"]} == {"rbc", "interfax", "lenta", "kommersant"} and story["n_sources"] == 5


def test_dedup_respects_window_and_numbers():
    far = _items([("2026-11-10 10:00", "tass", "Банк России понизил курс доллара на 5 копеек"),
                  ("2026-11-14 10:00", "rbc", "Банк России понизил курс доллара на 5 копеек")])
    assert len(dedup.merge(far)) == 2                                                  # дальше 48 часов – разные сообщения
    nums = _items([("2026-11-18 10:00", "tass", "Вблизи Москвы сбиты еще 20 БПЛА"), ("2026-11-18 11:00", "rbc", "Вблизи Москвы сбиты еще 70 БПЛА")])
    assert len(dedup.merge(nums)) == 2                                                 # числа разные – разные сообщения
    short = _items([("2026-11-18 10:00", "tass", "Путин прибыл"), ("2026-11-18 11:00", "rbc", "Путин прибыл на торжественный прием в Шэньчжэне")])
    assert len(dedup.merge(short)) == 2                                                # короткий заголовок – подмножество слов, но склейки нет


def test_pair_rule_uses_cosine_for_paraphrase():
    a, b = "Сборную России не допустили до жеребьевки отбора к Евро-2028", "Сборную России по футболу не включили в жеребьевку отбора на Евро-2028"
    assert not dedup.pair_is_duplicate(a, b, None)
    assert dedup.pair_is_duplicate(a, b, 0.98)
    assert not dedup.pair_is_duplicate(a, b, 0.90)


# ---------------------------------------------------------------- регионы, ОКВЭД, правила

def test_regions_gazetteer():
    assert regions.find_regions("В Казани открыли завод") == ["92"]
    assert regions.find_regions("Москва и Московская область вошли в рейтинг") == ["45", "46"]       # разные регионы
    assert regions.find_regions("Владимир Путин и Владимир Зеленский") == []                         # имя – не город
    assert regions.find_regions("Режим ЧС в Ямало-Ненецком округе") == ["71140"]
    assert regions.find_regions("Курс доллара вырос") == []                                          # «курс» – не Курск
    assert regions.find_regions("На Кубани и в Крыму") == ["03", "35"]
    names = regions.names()
    assert all(c in names for c in regions.PATTERNS)                                                 # все коды есть в справочнике


def test_okved_keywords_and_prefix_matching():
    assert "47.25" in okved.by_keywords("Продажи слабоалкогольных напитков упали вдвое")
    assert "47.76" in okved.by_keywords("Цветы подорожали перед 8 марта")
    assert okved.matches("47", "47.76") and okved.matches("47.7", "47.76") and not okved.matches("47.2", "47.76")
    assert not okved.matches("56", None)


def test_rules_sign_strength_magnitude():
    assert kinds.direction("ЦБ повысил ключевую ставку на 1 п.п.") == "up"
    assert kinds.magnitude("ЦБ повысил ключевую ставку на 1,5 п.п.")["pp"] == 1.5
    m = kinds.magnitude("Инфляция выросла на 7%")
    assert m["pct"] == 7 and m["pct_is_change"] is True
    assert kinds.magnitude("Ставка снижена до 14%")["pct_is_change"] is False
    assert kinds.sign("key_rate", "ЦБ повысил ключевую ставку") == -1 and kinds.sign("key_rate", "ЦБ снизил ключевую ставку") == 1
    assert kinds.sign("fx", "Банк России понизил курс доллара") == 1                                    # импортёрам легче
    assert kinds.sign("fx", "Реальный эффективный курс рубля вырос на 2,6%") == 1                       # рубль крепнет
    assert kinds.fx_direction("Рубль укрепился к доллару") == "down" and kinds.fx_direction("Курс евро вырос") == "up"
    assert kinds.sign("tax_law", "Минфин защитит бизнес от уголовных дел при реструктуризации налоговых долгов") == 1
    assert kinds.sign("emergency", "Число пострадавших при ударе БПЛА выросло до девяти") == -1
    assert kinds.sign("emergency", "Синоптик пообещал москвичам дождь после снега") == 0
    assert kinds.strength("other", "что угодно", 0) == 0
    assert kinds.strength("key_rate", "ЦБ повысил ключевую ставку", -1) >= 2
    assert kinds.strength("emergency", "Режим ЧС введен в регионе, есть пострадавшие", -1) >= 2


# ---------------------------------------------------------------- классификатор

def test_labels_file_is_wellformed():
    d = C.load_labels()
    assert set(d["labeled_by"]) == {"manual"} and (d["split"] == "test").sum() == 150
    assert set(d["kind"]) <= set(kinds.kind_ids())
    assert d["title_clean"].is_unique and d.shape[0] >= 400
    assert set(d["strength"]) <= {0, 1, 2, 3} and set(d["sign"]) <= {-1, 0, 1}
    assert not (set(C.load_seeds()["title_clean"]) & set(d["title_clean"]))                          # учебные примеры не пересекаются с разметкой


def test_classifier_heldout_accuracy_and_region_precision():
    from engine.news import model as M
    ok, why = M.available()
    if not ok:
        pytest.skip(why)
    from engine.events import evaluate
    r = evaluate.evaluate(write=False)
    assert r["n_test"] == 150
    assert r["accuracy"] >= 0.80, r["accuracy"]
    assert r["regions"]["precision"] >= 0.90


def test_fallback_without_e5_uses_lexicons():
    p = C.fallback_predict(["Тарифы ЖКХ вырастут на 9%", "Футболисты вернулись домой"])
    assert p[0].kind == "tariffs" and p[1].kind == "other"


# ---------------------------------------------------------------- влияние в рублях

def _bctx(credit=1_200_000.0, floating=True):
    inp = _inp(credit={"amount": credit, "rate": 0.19, "floating": floating}, purchase_ccy={"RUB": 0.5, "EUR": 0.5}, import_share=0.5)
    return impact.BizCtx(business_id=1, okved_main="47.76", okved_extra=[], region_code="92", region_name="Республика Татарстан",
                         inp=inp, macro=_ctx(), annual_revenue=12_000_000.0, floating_credit=credit if floating else 0.0)


def _ev(kind, title, **kw):
    mag = kinds.magnitude(title)
    d = kinds.direction(title)
    if d:
        mag["direction"] = d
    from engine.events.build import factor_of
    return {"id": "ev_t", "title": title, "kind": kind, "magnitude": mag, "sign": kinds.sign(kind, title), "factor": factor_of(kind, title),
            "strength": 2, "regions": [], "okveds": [], "okveds_sim": [], "published_at": NOW.replace(tzinfo=None).isoformat() + "Z",
            "url": "https://x/1", "source": "tass", "also_in": [], **kw}


def test_estimate_key_rate_uses_floating_credit_and_title_number():
    ctx = _bctx()
    e = impact.estimate(ctx, _ev("key_rate", "ЦБ повысил ключевую ставку на 1 п.п."))
    assert e["applies"] and e["amount_rub"] == pytest.approx(-1_200_000 / 100.0, rel=0.02)        # −1 п.п. × 1,2 млн ₽ за 12 мес.
    assert "из заголовка" in e["assumption"]
    typical = impact.estimate(ctx, _ev("key_rate", "ЦБ повысил ключевую ставку"))
    assert "типовой сдвиг" in typical["assumption"]
    low = impact.estimate(ctx, _ev("key_rate", "ЦБ снизил ключевую ставку на 1 п.п."))
    assert low["amount_rub"] > 0                                                                   # ставка вниз – маржа растёт
    fixed = impact.estimate(_bctx(floating=False), _ev("key_rate", "ЦБ повысил ключевую ставку на 1 п.п."))
    assert not fixed["applies"]
    txt = impact.build_text(ctx, _ev("key_rate", "ЦБ повысил ключевую ставку на 1 п.п."), e, {})
    assert txt["quantified"] and "потеряете" in txt["text"] and "порядок величины" in txt["text"] and "тыс." in txt["text"]
    assert impact.build_text(_bctx(floating=False), _ev("key_rate", "ЦБ повысил ключевую ставку"), fixed, {})["amount_rub"] == 0.0


def test_estimate_fx_follows_currency_exposure_and_ruble_direction():
    ctx = _bctx()
    up = impact.estimate(ctx, _ev("fx", "Курс евро вырос на 5%"))
    assert up["factor"] == "fx:usd" or up["factor"].startswith("fx")
    eur = impact.estimate(ctx, _ev("fx", "Курс евро вырос на 5%", factor="fx:eur"))
    assert eur["amount_rub"] < 0 and eur["applies"]
    assert eur["amount_rub"] == pytest.approx(-850_000 * 0.55 * 0.5 * 0.05 * 12, rel=0.02)          # закупки в EUR × 5% × 12 мес.
    down = impact.estimate(ctx, _ev("fx", "Рубль укрепился к евро", factor="fx:eur"))
    assert down["amount_rub"] > 0                                                                  # рубль крепнет – закупки дешевеют
    cny = impact.estimate(ctx, _ev("fx", "Курс юаня вырос на 3%", factor="fx:cny"))
    assert not cny["applies"] and impact.build_text(ctx, _ev("fx", "Курс юаня вырос", factor="fx:cny"), cny, {})["amount_rub"] == 0.0


def test_estimate_cpi_wage_and_qualitative():
    ctx = _bctx()
    c = impact.estimate(ctx, _ev("inflation", "Годовая инфляция ускорилась до 7,08%"))
    assert c["amount_rub"] < 0 and "типовой" not in (c["assumption"] or "") or c["amount_rub"] < 0
    assert impact.estimate(ctx, _ev("inflation", "Годовая инфляция снизилась"))["amount_rub"] > 0
    assert impact.estimate(ctx, _ev("inflation", "Замороженная красная рыба подорожала на 21%")) is None      # цена товара – не ИПЦ: factor пуст
    w = impact.estimate(ctx, _ev("labor", "Средняя зарплата в регионе выросла на 12%"))
    assert w["amount_rub"] < 0
    assert impact.estimate(ctx, _ev("labor", "Disney сократит сотрудников")) is None                   # без слов о зарплате не считаем
    q = impact.build_text(ctx, _ev("tax_law", "Минфин защитит бизнес от уголовных дел при реструктуризации налоговых долгов"), None,
                          {"region_match": False, "okved_match": None})
    assert not q["quantified"] and q["amount_rub"] is None and "налогов" in q["text"].lower()
    ctx2 = impact.BizCtx(business_id=1, okved_main="47.76", okved_extra=[], region_code="92")            # нет истории: рубли не считаются
    assert impact.estimate(ctx2, _ev("key_rate", "ЦБ повысил ключевую ставку на 1 п.п.")) is None
    assert impact.fmt_rub(12_345) == "12 тыс." and impact.fmt_rub(1_234_567) == "1,2 млн"


# ---------------------------------------------------------------- значимость

def test_relevance_region_okved_factor_and_recency():
    cfg = {"weights": {"region": 0.25, "okved": 0.3, "factor": 0.25, "strength": 0.1, "recency": 0.1}, "recency_half_life_days": 3.0,
           "country_region_credit": 0.35, "adjacent_credit": 0.5}
    ctx = _bctx()
    ctx.adjacent = [{"okved": "46.22"}]
    base = _ev("emergency", "Режим ЧС в Казани", regions=["92"], strength=3)
    other_region = dict(base, regions=["45"])
    s_here, p_here = service.score_event(ctx, base, cfg, NOW.replace(tzinfo=None))
    s_there, _ = service.score_event(ctx, other_region, cfg, NOW.replace(tzinfo=None))
    assert p_here["region_match"] and s_here > 0.5 and s_there == 0.0                                  # чужой регион у региональных видов гасит значимость
    flowers = _ev("demand", "Цветы подорожали", okveds=["47.76"], strength=2)
    s_main, p = service.score_event(ctx, flowers, cfg, NOW.replace(tzinfo=None))
    s_adj, pa = service.score_event(ctx, _ev("demand", "Оптовые цветы подорожали", okveds=["46.22"]), cfg, NOW.replace(tzinfo=None))
    s_none, _ = service.score_event(ctx, _ev("demand", "Продажи шин упали", okveds=["22.11"]), cfg, NOW.replace(tzinfo=None))
    assert p["okved_match"] == "main" and pa["okved_match"] == "adjacent" and s_main > s_adj > s_none
    old = dict(flowers, published_at=(NOW - timedelta(days=9)).replace(tzinfo=None).isoformat() + "Z")
    assert service.score_event(ctx, old, cfg, NOW.replace(tzinfo=None))[0] < s_main                    # старое событие значимее не станет


# ---------------------------------------------------------------- API и тревоги

def _events_frame(rows):
    out = []
    for i, r in enumerate(rows):
        out.append({"id": r.get("id", f"ev_{i:02d}"), "published_at": r["at"], "source": r.get("source", "tass"), "title": r["title"],
                    "url": f"https://news.example/{i}", "kind_raw": "", "kind": r["kind"], "kind_prob": 0.9, "regions": r.get("regions", []),
                    "okveds": r.get("okveds", []), "okveds_sim": [], "sign": r.get("sign", -1), "strength": r.get("strength", 2),
                    "confidence": 0.9, "factor": r.get("factor"), "magnitude": r.get("magnitude", {}), "also_in": r.get("also_in", []),
                    "n_sources": 1 + len(r.get("also_in", []))})
    return pd.DataFrame(out)


@pytest.fixture
def ev_env(app_env, monkeypatch):  # noqa: F811
    make, tmp = app_env
    monkeypatch.setenv("CIVION_EVENTS_DB", str(tmp / "events.duckdb"))
    return make, tmp


def _seed_events():
    now = datetime.now(UTC).replace(tzinfo=None)
    rows = [
        {"at": now - timedelta(hours=2), "title": "ЦБ повысил ключевую ставку на 1 п.п.", "kind": "key_rate", "factor": "key_rate",
         "magnitude": {"pp": 1.0, "direction": "up"}, "strength": 3,
         "also_in": [{"source": "rbc", "url": "https://rbc.example/1", "title": "Банк России повысил ключевую ставку на 1 п.п.", "published_at": "x"}]},
        {"at": now - timedelta(hours=5), "title": "Режим ЧС введен в Казани из-за паводка", "kind": "emergency", "regions": ["92"], "strength": 3},
        {"at": now - timedelta(hours=8), "title": "Режим ЧС введен в Самаре из-за паводка", "kind": "emergency", "regions": ["36"], "strength": 3},
        {"at": now - timedelta(hours=9), "title": "Цветы подорожали к 8 марта", "kind": "inflation", "okveds": ["47.76"], "strength": 2},
        {"at": now - timedelta(hours=10), "title": "Футбольный матч прошёл в Москве", "kind": "other", "strength": 0, "sign": 0},
        {"at": now - timedelta(days=30), "title": "Старая новость про налоги", "kind": "tax_law", "strength": 2},
    ]
    store.save_events(_events_frame(rows))


def test_events_api_feed_filters_cursor_and_auth(ev_env):
    make, _ = ev_env
    a = make("a@example.com")
    _seed_events()
    assert a.get("/api/events").status_code == 200
    anon = make("b@example.com")
    r = anon.get("/api/events", params={"kind": "нет-такого"})
    assert r.status_code == 422
    did = a.post("/api/demo", headers=H).json()["id"]
    r = a.get("/api/events", params={"business_id": did}).json()
    titles = [x["title"] for x in r["items"]]
    assert "ЦБ повысил ключевую ставку на 1 п.п." in titles and "Режим ЧС введен в Казани из-за паводка" in titles
    assert "Футбольный матч прошёл в Москве" not in titles and "Режим ЧС введен в Самаре из-за паводка" not in titles
    assert "Старая новость про налоги" not in titles                                                  # старше окна ленты
    key = next(x for x in r["items"] if x["kind"] == "key_rate")
    assert key["impact"]["quantified"] and key["impact"]["amount_rub"] < 0 and "₽" in key["impact"]["text"]
    assert [s["source"] for s in key["sources"]] == ["tass", "rbc"]                                    # одна история из двух источников
    assert r["facets"]["kinds"] and r["total"] == len(r["items"])
    # фильтры
    only = a.get("/api/events", params={"business_id": did, "kind": "emergency"}).json()
    assert {x["kind"] for x in only["items"]} == {"emergency"}
    reg = a.get("/api/events", params={"business_id": did, "region": "92"}).json()
    assert [x["title"] for x in reg["items"]] == ["Режим ЧС введен в Казани из-за паводка"]
    assert a.get("/api/events", params={"business_id": did, "q": "ставк"}).json()["total"] == 1
    # курсор: по одному на страницу, без повторов и пропусков
    seen, cur = [], None
    for _ in range(10):
        p = a.get("/api/events", params={"business_id": did, "limit": 1, **({"cursor": cur} if cur else {})}).json()
        seen += [x["id"] for x in p["items"]]
        cur = p["next_cursor"]
        if not cur:
            break
    assert len(seen) == len(set(seen)) == r["total"]
    assert a.get("/api/events", params={"business_id": did, "cursor": "%%%"}).status_code in (200, 422)
    # одно событие
    one = a.get(f"/api/events/{key['id']}", params={"business_id": did}).json()
    assert one["id"] == key["id"] and one["also_in"][0]["source"] == "rbc" and one["impact"]["quantified"]
    assert a.get("/api/events/ev_нет").status_code == 404
    # чужой бизнес недоступен
    mine = a.post("/api/businesses", json={"name": "Моё"}, headers=H).json()["id"]
    assert anon.get("/api/events", params={"business_id": mine}).status_code == 404


def test_alert_created_once_per_story_and_pulse_gets_top_events(ev_env):
    from sqlalchemy import select

    from db.models import Alert
    from db.session import SessionLocal
    make, _ = ev_env
    a = make("a@example.com")
    _seed_events()
    did = a.post("/api/demo", headers=H).json()["id"]
    db = SessionLocal()
    from engine.business import jobs
    jobs.run_pending()                                                                                 # прогноз демо -> задача score_events
    ev_alerts = list(db.scalars(select(Alert).where(Alert.business_id == did, Alert.kind == "event")))
    assert len(ev_alerts) >= 1
    res, res2 = service.score_business(db, did), service.score_business(db, did)                       # повторный пересчёт
    assert res["alerts"] == res2["alerts"] == 0                                                        # одна тревога на историю
    assert len(list(db.scalars(select(Alert).where(Alert.business_id == did, Alert.kind == "event")))) == len(ev_alerts)
    assert any("Казан" in x.title for x in ev_alerts)                                                  # региональная ЧС с силой 3
    assert all(x.sources and x.sources[0]["url"] for x in ev_alerts)
    db.close()
    pulse = a.get(f"/api/businesses/{did}/pulse").json()
    assert 1 <= len(pulse["events"]) <= 3
    assert pulse["events"] == sorted(pulse["events"], key=lambda e: -e["relevance"])


def test_build_with_no_sources_is_not_an_error(tmp_path, monkeypatch):
    monkeypatch.setenv("CIVION_EVENTS_DB", str(tmp_path / "e.duckdb"))
    monkeypatch.setattr(collect, "collect_all", lambda days, now=None: (collect.frame([]), {s: {"n": 0} for s in collect.SOURCES}))
    from engine.events import build
    r = build.build(write=False)
    assert r["raw_items"] == 0 and r["events"] == 0


def test_national_events_need_a_link_to_the_business():
    cfg = {"weights": {"region": 0.25, "okved": 0.3, "factor": 0.25, "strength": 0.1, "recency": 0.1}, "recency_half_life_days": 3.0,
           "country_region_credit": 0.35, "adjacent_credit": 0.5}
    ctx = _bctx()
    ctx.tax_regime, ctx.input_cat = "УСН 6%", ("nonfood",)
    ctx.adjacent = []
    now = NOW.replace(tzinfo=None)

    def sc(kind, title, **kw):
        return service.score_event(ctx, _ev(kind, title, **kw), cfg, now)[0]
    shown = 0.30
    assert sc("tax_law", "Минпромторг подготовил проект сбора для поддержки российских самолетов") < shown          # чужая отрасль
    assert sc("tax_law", "Минфин не поддержал налог на сверхдоходы для банков и игорного бизнеса") < shown
    assert sc("tax_law", "Госдума рассмотрит проект бюджета на 3 года") < shown                                      # общее, без связи с режимом
    assert sc("tax_law", "Для плательщиков УСН изменят порядок уплаты НДС") >= shown                                 # свой режим
    assert sc("tax_law", "Страховые взносы ИП за себя вырастут") >= shown                                           # общие для малого бизнеса
    assert sc("tax_law", "Кабмин продлил налоговые каникулы для малого бизнеса") >= shown
    ctx.tax_regime = "ПСН"
    assert sc("tax_law", "Для плательщиков УСН изменят порядок уплаты НДС") < shown                                  # режим другой
    assert sc("tax_law", "Стоимость патента вырастет") >= shown
    assert sc("sme_support", "Производители электроники попросили не ужесточать порядок получения льгот") < shown
    assert sc("sme_support", "Субъекты МСП получат гранты") >= shown
    assert sc("sme_support", "Банки расширят льготы", okveds=["47.76"]) >= shown                                      # ваш ОКВЭД
    fish = sc("inflation", "Красная рыба подорожала на 21%", okveds=["10", "47.11"], factor=None)
    assert fish < shown                                                                                              # еда – не закупки цветочного магазина
    ctx.input_cat = ("food",)
    assert sc("inflation", "Красная рыба подорожала на 21%", okveds=["10", "47.11"], factor=None) >= shown           # закупки – продукты
    assert sc("inflation", "Котяков: соцвыплаты увеличатся по фактической инфляции", factor="cpi") == 0.0
