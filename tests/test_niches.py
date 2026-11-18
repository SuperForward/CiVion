"""Этап 6: справочник ОКВЭД и связки, подбор кода по описанию, разбор реестра МСП (на синтетическом архиве), сезонность,
смежность, индексы, API ниш."""

import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.niches import adjacency, indices, links, match, okved, registry, season, store, trends  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "niches"


@pytest.fixture
def niches_db(tmp_path, monkeypatch):
    monkeypatch.setenv("CIVION_NICHES_DB", str(tmp_path / "niches.duckdb"))
    season.load_stored.cache_clear()
    yield tmp_path
    season.load_stored.cache_clear()


# ---------------------------------------------------------------- справочник и связки

def test_okved_reference_hierarchy():
    d = okved.load()
    assert set(d["level"]) == {"section", "class", "subclass", "group", "subgroup", "type"}
    assert set(d.loc[d["level"] == "section", "code"]) == set("ABCDEFGHIJKLMNOPQRSTU")
    assert len(d) > 2500
    idx = d.set_index("code")
    # у каждого кода есть родитель из справочника (или это раздел)
    orphans = [c for c, r in idx.iterrows() if r["level"] != "section" and r["parent"] not in idx.index]
    assert not orphans
    assert idx.loc["47.76", "parent"] == "47.7" and idx.loc["47.76", "section"] == "G"
    assert okved.niche_of("47.76.1") == "47.76" and okved.niche_of("62.01") == "62.01"
    assert okved.ancestors("47.76")[-1] == "G"


def test_links_cover_all_sections_and_sum_to_one():
    t = links.table()
    for c, lk in t.items():
        assert abs(sum(lk.costs.values()) - 1.0) < 1e-6, c
        assert lk.sber_category in links.SBER
        assert set(lk.cpi_output) <= set(links.CPI_GROUPS) and set(lk.cpi_input) <= set(links.CPI_GROUPS)
        assert 0 <= lk.import_intensity <= 1 and lk.justification
        assert okved.info(c) is not None, c
    d = okved.load()
    for cls in d.loc[d["level"] == "class", "code"]:
        assert links.link_for(cls) is not None, f"класс {cls} без связки"
    assert links.link_for("47.76.1").code == "47.76" and links.link_for("56.10").code == "56"


def test_synonyms_and_fixture_codes_valid():
    syn = pd.read_csv(ROOT / "reference" / "okved_synonyms.csv", dtype=str, keep_default_na=False)
    assert len(syn) >= 150 and not syn["okved"].map(okved.info).isna().any()
    niches = set(okved.niche_codes())
    desc = pd.read_csv(FIX / "descriptions.csv", dtype=str)
    assert len(desc) == 60
    for codes in desc["okved"]:
        assert all(c in niches for c in codes.split("|"))


# ---------------------------------------------------------------- подбор по описанию

def test_match_lexical_accuracy_on_60_descriptions():
    r = match.evaluate(FIX / "descriptions.csv", mode="lexical")
    assert r["mode"] == "lexical" and r["n"] == 60
    assert r["top3"] >= 0.90 and r["top1"] >= 0.70, (r["top1"], r["top3"])


@pytest.mark.skipif(not match.semantic_available()[0], reason="нет sentence-transformers или весов e5")
def test_match_hybrid_not_worse_than_lexical():
    lex = match.evaluate(FIX / "descriptions.csv", mode="lexical")
    hyb = match.evaluate(FIX / "descriptions.csv", mode="hybrid")
    assert hyb["mode"] == "hybrid" and hyb["top3"] >= 0.90 and hyb["top3"] >= lex["top3"] - 0.02


def test_match_returns_top5_with_names():
    r = match.match("продаю цветы и букеты", k=5, mode="lexical")
    assert len(r["items"]) == 5 and r["items"][0]["okved"] == "47.76" and r["items"][0]["name"]
    assert match.match("  ", mode="lexical")["items"] == []


# ---------------------------------------------------------------- реестр МСП

def _msp_xml(docs: list[tuple[str, str, str, list[str]]]) -> bytes:
    body = ""
    for region, cat, main, extras in docs:
        ex = "".join(f'<СвОКВЭДДоп КодОКВЭД="{c}" НаимОКВЭД="Имя {c}" ВерсОКВЭД="2014"/>' for c in extras)
        body += (f'<Документ ИдДок="x" ДатаСост="10.11.2026" ДатаВклМСП="01.06.2026" ВидСубМСП="2" КатСубМСП="{cat}">'
                 f'<ИПВклМСП ИННФЛ="000000000000" ОГРНИП="000"><ФИОИП Фамилия="СЕКРЕТ" Имя="СЕКРЕТ"/></ИПВклМСП>'
                 f'<СведМН КодРегион="{region}"/><СвОКВЭД><СвОКВЭДОсн КодОКВЭД="{main}" НаимОКВЭД="Имя {main}" ВерсОКВЭД="2014"/>{ex}</СвОКВЭД></Документ>')
    return f'<?xml version="1.0" encoding="UTF-8"?><Файл ИдФайл="f" ВерсФорм="4.06">{body}</Файл>'.encode()


def test_registry_stream_parse_and_aggregates(niches_db):
    docs = [("16", "1", "47.76.1", ["82.30", "47.76.2"]), ("16", "1", "47.76", ["82.30"]), ("77", "2", "47.76", []),
            ("16", "1", "47.76", [f"01.{i:02d}" for i in range(1, 15)])]          # «перечислитель»: 14 доп. видов
    zp = niches_db / "data-10112026.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("a.xml", _msp_xml(docs[:2]))
        z.writestr("b.xml", _msp_xml(docs[2:]))
    res = registry.parse_archive(zp, workers=1)
    assert res["entities"] == 4 and res["files"] == 2 and res["files_failed"] == 0 and res["snapshot"] == "2026-11"
    main = store.read("select region, okved, category, n from msp_main order by region, category")
    assert main[(main.region == "16") & (main.okved == "47.76")]["n"].sum() == 3        # 47.76.1 и 47.76 – одна ниша
    pairs = store.read("select main_code, extra_code, n from msp_pairs")
    assert pairs.empty or (pairs["n"] >= 3).all()                                        # шум (< 3 субъектов) отсечён
    codes = store.read("select code, n_main, n_main_ok from msp_codes where code = '47.76'").iloc[0]
    assert codes.n_main == 4 and codes.n_main_ok == 3                                     # перечислитель не попал в «ok»
    names = store.read("select code, name from msp_okved_names")
    assert "47.76" in set(names["code"])
    # личные данные не сохраняются
    for t in ("msp_main", "msp_pairs", "msp_codes", "msp_okved_names", "msp_snapshots"):
        assert "СЕКРЕТ" not in store.read(f"select * from {t}").to_csv()


def test_registry_damaged_file_does_not_stop(niches_db):
    zp = niches_db / "data-10112025.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("ok.xml", _msp_xml([("16", "1", "56.10", [])]))
        z.writestr("broken.xml", b"<?xml version='1.0'?><\xd0\x31 not xml")
    res = registry.parse_archive(zp, workers=1)
    assert res["entities"] >= 1 and res["snapshot"] == "2025-11"


# ---------------------------------------------------------------- сезонность

def test_events_prior_flowers_peak_in_march():
    v, txt = season.events_vector("47.76")
    assert abs(v.mean() - 1) < 1e-9 and int(np.argmax(v)) == 2 and "8 марта" in txt
    assert season.events_vector("99.00") is None and season.events_vector("47.76.1") is not None


def test_profile_blend_mean_one_and_sources():
    p = season.build_profile("47.76", "kazan", use_trends=False)
    assert abs(p.factors.mean() - 1) < 1e-9 and p.confidence == "low" and 3 in p.peak_months
    assert [s["kind"] for s in p.sources] == ["events"] and abs(sum(s["weight"] for s in p.sources) - 1) < 1e-6
    ice = season.build_profile("10.52", "moscow", use_trends=False)         # погодозависимая ниша: лето выше зимы
    if season.climate("moscow") is not None:
        assert {"events", "weather"} <= {s["kind"] for s in ice.sources} and ice.factors[6] > ice.factors[0]
    flat = season.build_profile("20.11", "kazan", use_trends=False)
    assert flat.is_flat and flat.source == season.FLAT_SOURCE and flat.confidence == "none"
    assert season.build_profile(None, None).is_flat


def test_own_history_shrinks_toward_niche_profile():
    months = pd.date_range("2024-01-01", periods=24, freq="MS")
    own = pd.Series([100 * (1.5 if m.month == 8 else 1.0) for m in months], index=months)    # у бизнеса пик в августе
    niche = season.build_profile("47.76", None, use_trends=False)
    mixed = season.build_profile("47.76", None, own=own, use_trends=False)
    vec, n = season.own_vector(own)
    z = n / (n + season.OWN_K)
    assert n == 24 and abs(z - 0.5) < 1e-9 and abs(mixed.own_weight - z) < 1e-9
    assert niche.factors[7] < mixed.factors[7] < vec[7] and mixed.confidence == "high"
    assert season.own_vector(own.iloc[:11]) is None                          # меньше 12 месяцев – своей сезонности нет
    assert [s["kind"] for s in mixed.sources][-1] == "own"


def test_trends_seasonal_index_and_stale_cache(niches_db, monkeypatch):
    months = pd.date_range("2021-01-01", periods=60, freq="MS")
    s = pd.Series([100 + 40 * (1 if m.month in (2, 3) else 0) for m in months], index=months, dtype=float)
    f = trends.seasonal_index(s)
    assert f is not None and abs(f.mean() - 1) < 1e-9 and f[2] > f[6] and trends.seasonal_index(s.iloc[:20]) is None
    monkeypatch.setattr(trends, "TRENDS_DIR", niches_db / "trends")
    (niches_db / "trends").mkdir()
    (niches_db / "trends" / "RU__47.76.json").write_text('{"keywords": ["старый список"], "points": [], "fetched_at": "2026-11-01T00:00:00"}', encoding="utf-8")
    assert trends.load_monthly("47.76") is None and not trends.is_fresh("RU", "47.76")


def test_trends_stops_on_429_without_retry(niches_db, monkeypatch):
    monkeypatch.setattr(trends, "TRENDS_DIR", niches_db / "trends")
    monkeypatch.setattr(trends, "STATUS", niches_db / "trends" / "_status.json")
    calls = []

    def fake(kws, geo):
        calls.append(geo)
        raise trends.RateLimited("429")
    monkeypatch.setattr(trends, "_fetch_one", fake)
    res = trends.collect(niches=["47.76", "56.10"], pause_s=0)
    assert res["rate_limited"] and len(calls) == 1 and res["fetched"] == 0 and res["remaining"][0] == "RU:47.76"
    assert (niches_db / "trends" / "_status.json").exists()


# ---------------------------------------------------------------- смежность и индексы

def test_adjacency_labels_and_times():
    assert adjacency._times(3) == "3 раза" and adjacency._times(11) == "11 раз" and adjacency._times(22.4) == "22 раза"
    assert adjacency.label("47.76").startswith("Цветы") and len(adjacency.label("56.10")) <= 80


def test_season_phase_and_demand_index():
    f = np.array([0.8, 0.9, 1.5, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.8])
    assert indices.season_phase(f, 3)[1] == "peak" and indices.season_phase(f, 12)[1] == "trough"
    assert indices.season_phase(np.ones(12), 5) == (50.0, "flat")
    hi, _ = indices.demand_index(f, 1, None, True)           # впереди (фев–апр) пик 8 марта
    lo, _ = indices.demand_index(f, 5, None, True)
    assert hi > 50 > lo - 1 and indices.demand_index(np.ones(12), 5, None, False)[0] == 50.0
    up, txt = indices.demand_index(np.ones(12), 5, 0.3, True)
    assert up > 50 and "поисковый интерес" in txt


def test_margin_pressure_and_pricing_window_directions():
    m = indices.Macro.__new__(indices.Macro)
    m.cum = {("food", "RU"): 0.10, ("nonfood", "RU"): 0.05, ("services", "RU"): 0.07, ("total", "RU"): 0.06}
    m.fx12, m.fx12_high, m.notes = 0.10, 0.20, []
    cafe = links.link_for("56.10")                                # закупка – продукты, цены продажи – услуги
    mp, _, det = indices.margin_pressure(cafe, m, None)
    assert mp > 50 and det["cost_growth"] > 0
    m.cum[("food", "RU")] = 0.02
    mp_low, _, _ = indices.margin_pressure(cafe, m, None)
    assert mp_low < mp
    pw, txt, _ = indices.pricing_window(cafe, m, None)
    assert 0 <= pw <= 100 and "цены категории" in txt
    assert indices.margin_pressure(None, m, None)[0] == 50.0


def test_adjacency_and_indices_pipeline_on_tiny_registry(niches_db, monkeypatch):
    docs = ([("16", "1", "47.76", ["82.30", "47.76"])] * 40 + [("16", "1", "47.76", [])] * 20 + [("16", "1", "82.30", ["47.76"])] * 40
            + [("16", "1", "56.10", [])] * 900)          # «фон»: чтобы 82.30 не встречался у всех подряд (lift > 2)
    zp = niches_db / "data-10112026.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("a.xml", _msp_xml(docs))
    registry.parse_archive(zp, workers=1)
    df = adjacency.compute()
    row = df[(df.okved == "47.76") & (df.adj_okved == "82.30")].iloc[0]
    assert row.pairs_n == 40 and abs(row.share - 40 / 60) < 1e-9 and "компаний ниши" in row.reason
    assert df.groupby("okved")["rank"].max().max() <= 5
    adjacency.run()
    assert adjacency.adjacent("47.76")[0]["okved"] == "82.30"


# ---------------------------------------------------------------- API

H = {"X-Requested-With": "civion"}


def test_niches_api(niches_db, monkeypatch):
    from test_business_api import PWD
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(niches_db / 'api.sqlite').as_posix()}")
    monkeypatch.setenv("CIVION_OUTBOX_DIR", str(niches_db / "outbox"))
    monkeypatch.setenv("CIVION_UPLOADS_DIR", str(niches_db / "uploads"))
    monkeypatch.setenv("CIVION_BUSINESS_DB", str(niches_db / "business.duckdb"))
    monkeypatch.setenv("CIVION_DEV_KEY_FILE", str(niches_db / "dev.key"))
    for k in ("CIVION_AUTH_RATE_IP", "CIVION_AUTH_RATE_EMAIL", "CIVION_ENV", "CIVION_INLINE_JOBS"):
        monkeypatch.delenv(k, raising=False)
    from fastapi.testclient import TestClient

    import api.app as srv
    from api import niches as api_niches
    from api.auth import limiter
    from db.models import Base
    from db.session import get_engine

    get_engine.cache_clear()
    Base.metadata.create_all(get_engine())
    limiter.reset()
    api_niches._map_cached.cache_clear()
    now = pd.Timestamp.now()
    store.replace_table("niche_index", pd.DataFrame(
        [("47.76", "kazan", i, v, f"поясн. {i}", "{}", now) for i, v in (("demand", 61.0), ("margin_pressure", 40.0), ("competition", 30.0),
                                                                          ("pricing_window", 55.0), ("season_phase", 70.0))],
        columns=["okved", "city_id", "index_id", "value", "explanation", "details", "computed_at"]))
    store.replace_table("niche_competition", pd.DataFrame(
        [("47.76", "kazan", 1049, 224, 2.6, 1000, 0.049, 30.0, 13, "2026-11", "2025-11")],
        columns=["okved", "city_id", "n", "n_new", "density", "n_prev", "yoy", "percentile", "n_regions", "snapshot", "prev_snapshot"]))
    with TestClient(srv.app) as c:
        assert c.post("/api/niches/match", json={"text": "цветы"}, headers=H).status_code == 401
        assert c.post("/api/auth/register", json={"email": "n@example.com", "password": PWD, "consent": True}, headers=H).status_code == 201
        assert c.post("/api/niches/match", json={"text": "цветы"}).status_code in (401, 403)                 # CSRF
        r = c.post("/api/niches/match", json={"text": "Продаю букеты и комнатные растения"}, headers=H)
        assert r.status_code == 200 and len(r.json()["items"]) == 5 and r.json()["items"][0]["okved"] == "47.76"
        assert c.post("/api/niches/match", json={"text": "я"}, headers=H).status_code == 422
        card = c.get("/api/niches/47.76?city=kazan")
        assert card.status_code == 200
        j = card.json()
        assert j["okved"] == "47.76" and [i["id"] for i in j["indices"]] == list(indices.INDEX_IDS) and j["competition"]["count"] == 1049
        assert len(j["seasonality"]["factors"]) == 12 and j["seasonality"]["events"] and j["links"]["sber_category"]
        assert c.get("/api/niches/00.00?city=kazan").status_code == 404 and c.get("/api/niches/47.76?city=nowhere").status_code == 422
        m = c.get("/api/niches/map?city=kazan").json()
        assert [i["okved"] for i in m["items"]] == ["47.76"] and not m["empty"]
        assert c.get("/api/niches/map?city=perm").json()["empty"] is True
        # анкета: сохранение ОКВЭД
        b = c.post("/api/businesses", json={"name": "Ромашка", "okved_main": "47.76", "okved_extra": ["82.30", "47.76", "82.30"]}, headers=H)
        assert b.status_code == 201 and b.json()["okved_main"] == "47.76" and b.json()["okved_extra"] == ["82.30"]
        assert c.patch(f"/api/businesses/{b.json()['id']}", json={"okved_main": "99.99.99"}, headers=H).status_code == 422
    get_engine().dispose()
    get_engine.cache_clear()


def test_eval_fixtures_are_valid_and_unseen_floor():
    niches = set(okved.niche_codes())
    for f, col in (("descriptions_unseen", "okved"), ("descriptions_hard", "okved"), ("adjacency_expected", "expected")):
        d = pd.read_csv(FIX / f"{f}.csv", dtype=str)
        assert len(d) >= 12
        assert all(c in niches for codes in d[col] for c in codes.split("|")), f
    assert len(pd.read_csv(FIX / "descriptions_unseen.csv")) >= 40
    r = match.evaluate(FIX / "descriptions_unseen.csv", mode="lexical")
    assert r["top3"] >= 0.6                         # честный пол для лексики на незнакомых формулировках


def test_pmi_shrinkage_damps_rare_pairs():
    lift_rare, _ = adjacency._pmi_score(30, 100, 0.0001)
    lift_big, _ = adjacency._pmi_score(3000, 10000, 0.0001)
    assert lift_rare < 30 / (100 * 0.0001) and lift_big > lift_rare * 0.5
