"""Этап 2: рамка коннекторов, проверки качества, хранилище рядов и разбор образцов каждого источника (без сети)."""

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pandas as pd
import pytest

from engine.sources import quality, registry, status, store
from engine.sources.base import Context, FetchResult, SeriesMeta, Source, SourceUnavailable, next_expected, resolve_lag, slug

FIX = Path(__file__).parent / "fixtures" / "sources"
ROOT = Path(__file__).resolve().parent.parent


def parsed(name: str, params: dict | None = None, lag=0, raw_dir: Path | None = None):
    """Разбор образцов tests/fixtures/sources/<имя> классом из configs/sources.yaml."""
    ent = registry.entries()[name]
    src = registry.build(ent, raw_dir=raw_dir or FIX / name)
    ctx = Context(name, src.raw_dir, {**ent.params, **(params or {})}, today=date(2026, 11, 18))
    df = src.parse(ctx)
    return src, df, {m.series_id: m for m in src.meta()}


def series(df: pd.DataFrame, sid: str) -> pd.Series:
    g = df[df["series_id"] == sid]
    assert len(g), f"нет ряда {sid}: есть {sorted(df['series_id'].unique())[:12]}"
    return g.set_index("period")["value"]


def check_contract(df: pd.DataFrame, metas: dict):
    """Общий контракт: long-формат, у каждого ряда есть meta, значения конечные, без дублей."""
    assert list(df.columns) == ["series_id", "period", "value"]
    assert len(df) and pd.api.types.is_datetime64_any_dtype(df["period"])
    assert set(df["series_id"]) <= set(metas)
    assert not df.duplicated(["series_id", "period"]).any()
    for m in metas.values():
        assert m.freq in ("D", "W", "M", "Q", "Y") and m.geo_level in ("country", "region", "city")
        assert m.source_url and m.license and m.name and m.unit
    assert quality.check(df, {k: m.freq for k, m in metas.items()}, stale=False) == {}


# ------------------------------------------------------------------ рамка
def test_slug_and_lag():
    assert slug("Бензин автомобильный марки АИ-92, л") == "benzin_avtomobilnyy_marki_ai_92_l"
    assert resolve_lag({"D": 1, "M": 15}, "M") == 15 and resolve_lag({"D": 1}, "Q") == 0 and resolve_lag(7, "W") == 7
    assert next_expected("2026-09-01", "M", 15) == pd.Timestamp("2026-11-16")
    assert next_expected("2026-11-17", "D", 1) == pd.Timestamp("2026-11-19")


def test_sources_yaml_matches_code_and_pipeline():
    ents = registry.entries()
    assert {"cbr", "moex", "fns_forms", "emiss", "rosstat", "trudvsem", "weather", "calendar", "news_rss", "telegram",
            "sberindex"} <= set(ents)
    assert ents["telegram"].enabled is False
    for e in ents.values():
        assert isinstance(registry.build(e), Source) and e.every_h > 0
    from worker import runner
    steps = {s["source"]: s for s in runner.load_pipeline()["steps"] if s.get("source")}
    assert set(steps) == set(ents), "у каждого источника должен быть шаг fetch_<имя> в pipeline.yaml"
    for name, s in steps.items():
        assert s["group"] == "fetch" and s["every_h"] == ents[name].every_h and s["disabled"] == (not ents[name].enabled)
    pub = next(s for s in runner.load_pipeline()["steps"] if s["name"] == "publish_series")
    assert pub["group"] == "data"


def test_disabled_source_is_skipped_by_worker():
    from worker import runner
    cfg = runner.load_pipeline()
    plan = {s["name"]: s for s in runner.plan(cfg, fetch=True)}
    assert plan["fetch_telegram"]["action"] == "skip" and "отключён" in plan["fetch_telegram"]["why"]


# ------------------------------------------------------------------ качество
def _frame(rows):
    return pd.DataFrame(rows, columns=["series_id", "period", "value"]).assign(period=lambda d: pd.to_datetime(d["period"]))


def test_quality_checks():
    months = pd.date_range("2025-01-01", periods=12, freq="MS")
    ok = [("ok", m, 100 + i) for i, m in enumerate(months)]
    jumpy = [("jumpy", m, 10 if i % 2 else 100) for i, m in enumerate(months)]
    seasonal = [("weather.precip.x", m, 10 if i % 2 else 100) for i, m in enumerate(months)]
    old = [("old", m, 5 + i) for i, m in enumerate(pd.date_range("2022-01-01", periods=12, freq="MS"))]
    dup = [("dup", "2026-01-01", 1), ("dup", "2026-01-01", 2)]
    bad = pd.concat([_frame(ok + jumpy + seasonal + old + dup),
                     pd.DataFrame({"series_id": ["nan"], "period": [pd.Timestamp("2026-01-01")], "value": [float("nan")]}),
                     pd.DataFrame({"series_id": ["txt"], "period": ["не дата"], "value": [1.0]})], ignore_index=True)
    freq = {s: "M" for s in bad["series_id"].unique()}
    cfg = {"max_jump_share": 0.05, "jump_skip": ["weather.*"]}
    res = quality.check(bad, freq, cfg, today="2026-02-15")
    assert "ok" not in res and "weather.precip.x" not in res
    assert any(r.startswith("jumps") for r in res["jumpy"])
    assert any(r.startswith("stale") for r in res["old"])
    assert any(r.startswith("dup") for r in res["dup"])
    assert any(r.startswith("numeric") for r in res["nan"])
    assert any(r.startswith("period") for r in res["txt"])
    # свои пределы источника
    res2 = quality.check(_frame(old), {"old": "M"}, {"stale_override": {"src": {"M": 2000}}}, today="2026-02-15", source_of={"old": "src"})
    assert res2 == {}


# ------------------------------------------------------------------ хранилище
@pytest.fixture()
def tmp_store(tmp_path, monkeypatch):
    s = tmp_path / "series"
    monkeypatch.setattr(store, "SERIES_DIR", s)
    monkeypatch.setattr(store, "BY_SOURCE", s / "by_source")
    monkeypatch.setattr(store, "STATUS_DIR", s / "status")
    monkeypatch.setattr(store, "SERIES_PARQUET", s / "series.parquet")
    monkeypatch.setattr(store, "META_PARQUET", s / "series_meta.parquet")
    monkeypatch.setattr(store, "REPORT_JSON", s / "publish_report.json")
    monkeypatch.setattr(store, "DUCKDB_FILE", tmp_path / "civion.duckdb")
    return tmp_path


def _meta(sid, freq="M"):
    return SeriesMeta(series_id=sid, name=sid, unit="u", freq=freq, geo_level="country", geo_code="RU", source="t",
                      source_url="http://x", license="l")


def test_vintages_and_never_lose_data(tmp_store):
    t1, t2 = pd.Timestamp("2026-10-01 10:00"), pd.Timestamp("2026-11-01 10:00")
    d1 = _frame([("a", "2026-01-01", 1.0), ("a", "2026-02-01", 2.0), ("b", "2026-01-01", 5.0)])
    i1 = store.ingest("t", d1, [_meta("a"), _meta("b")], lag_days=10, now=t1)
    assert i1["new_rows"] == 3
    # повтор того же – ничего не пишется
    f = store.BY_SOURCE / "t.parquet"
    mtime = f.stat().st_mtime_ns
    assert store.ingest("t", d1, [_meta("a"), _meta("b")], 10, now=t2)["new_rows"] == 0
    assert f.stat().st_mtime_ns == mtime
    # пересмотр значения и новая точка; ряд b в новой выгрузке пропал – старые данные остаются
    d2 = _frame([("a", "2026-02-01", 2.5), ("a", "2026-03-01", 3.0)])
    i2 = store.ingest("t", d2, [_meta("a")], 10, now=t2)
    assert i2["new_rows"] == 2
    s, m = store.load_source("t")
    assert len(s) == 5                                              # 3 старых + пересмотр + новая
    cur = store.latest(s).set_index(["series_id", "period"])["value"]
    assert cur[("a", pd.Timestamp("2026-02-01"))] == 2.5 and cur[("b", pd.Timestamp("2026-01-01"))] == 5.0
    old_vintage = s[(s.series_id == "a") & (s.period == "2026-02-01")].sort_values("vintage_at")
    assert list(old_vintage["value"]) == [2.0, 2.5] and list(old_vintage["vintage_at"]) == [t1, t2]
    nxt = m.set_index("series_id")["next_expected_at"]
    assert nxt["a"] == pd.Timestamp("2026-05-01") + pd.Timedelta(days=10)       # после марта ждём апрель (конец – 1 мая) + лаг


def test_publish_atomic_and_quality_exclusion(tmp_store, caplog):
    months = pd.date_range("2026-01-01", periods=10, freq="MS")
    good = [("good", m, 100.0 + i) for i, m in enumerate(months)]
    jumpy = [("jumpy", m, 10.0 if i % 2 else 100.0) for i, m in enumerate(months)]
    store.ingest("t", _frame(good + jumpy), [_meta("good"), _meta("jumpy")], 0, now=pd.Timestamp("2026-11-01"))
    rep = store.publish({"quality": {"max_jump_share": 0.05}}, today="2026-11-18")
    assert rep["series"] == 1 and "jumpy" in rep["excluded"]
    con = duckdb.connect(str(store.DUCKDB_FILE), read_only=True)
    assert con.execute("select count(*), count(distinct series_id) from series").fetchone() == (10, 1)
    assert con.execute("select count(*) from series_meta").fetchone()[0] == 1
    assert con.execute("select count(*) from series_latest").fetchone()[0] == 10
    con.close()
    meta = pd.read_parquet(store.META_PARQUET)
    assert {"series_id", "freq", "geo_level", "geo_code", "okved", "source_url", "license", "next_expected_at"} <= set(meta.columns)
    before = (store.SERIES_PARQUET.read_bytes(), store.DUCKDB_FILE.stat().st_size)

    # сбой публикации (рядов осталось слишком мало): прошлые файлы нетронуты
    store.ingest("t2", _frame([("x", "2020-01-01", 1.0)]), [_meta("x")], 0)
    with pytest.raises(RuntimeError):
        store.publish({"quality": {"min_publish_share": 2.0}}, today="2026-11-18")
    assert (store.SERIES_PARQUET.read_bytes(), store.DUCKDB_FILE.stat().st_size) == before
    assert not list(store.SERIES_DIR.glob("*.tmp")) and not list(tmp_store.glob("*.tmp"))


def test_source_unavailable_keeps_published_data(tmp_store, monkeypatch):
    """Источник недоступен: код выхода 3, статус failing, ранее полученные и опубликованные данные на месте."""
    from engine.jobs import run_source
    from engine.sources.cbr import CbrSource
    months = pd.date_range("2026-01-01", periods=10, freq="MS")
    store.ingest("cbr", _frame([("cbr.key_rate", m, 14.0 + i / 10) for i, m in enumerate(months)]), [_meta("cbr.key_rate")], 0,
                 now=pd.Timestamp("2026-11-01"))
    store.publish({"quality": {}}, today="2026-11-18")

    def boom(self, ctx):
        raise SourceUnavailable("нет сети (имитация)")
    monkeypatch.setattr(CbrSource, "fetch", boom)
    assert run_source.run("cbr") == run_source.UNAVAILABLE == 3
    st = store.read_status("cbr")
    assert st["state"] == "failed" and "нет сети" in st["error"]
    assert len(duckdb.connect(str(store.DUCKDB_FILE), read_only=True).execute("select * from series").fetchall()) == 10
    rows = {r["source"]: r for r in status.rows()}
    assert rows["cbr"]["status"] == "failing" and rows["cbr"]["rows"] == 10
    assert rows["telegram"]["status"] == "disabled"
    assert "cbr" in status.format_table(list(rows.values()))


def test_http_failure_is_source_unavailable():
    from engine.sources.base import Http
    h = Http(delay_s=0, retries=0, timeout=2)
    with pytest.raises(SourceUnavailable):
        h.get("http://127.0.0.1:9/x")


# ------------------------------------------------------------------ коннекторы: разбор образцов
def test_cbr():
    src, df, metas = parsed("cbr")
    check_contract(df, metas)
    assert series(df, "cbr.fx.usd").iloc[-1] > 50
    assert series(df, "cbr.key_rate").index.is_monotonic_increasing
    assert metas["cbr.key_rate"].freq == "D" and metas["cbr.infl_yoy"].freq == "M"
    infl = series(df, "cbr.infl_yoy")
    assert infl.index.max() == pd.Timestamp("2026-09-01")              # «9.2026» разобрано как месяц, а не число
    assert "cbr.ruonia" in metas and "cbr.ruonia_volume" in metas
    # проценты, а не «×100»: «14,00» не должно стать 1400
    for sid in ("cbr.key_rate", "cbr.infl_yoy", "cbr.infl_target", "cbr.ruonia"):
        v = series(df, sid)
        assert (v > 0).all() and (v < 30).all(), (sid, v.max())
    dep = [m for m in metas.values() if m.series_id.startswith("cbr.deposits_households")]
    assert {m.geo_code for m in dep} >= {"RU", "14", "45", "88"} and all(m.unit == "млн руб." for m in dep)


def test_moex():
    src, df, metas = parsed("moex")
    check_contract(df, metas)
    assert {"moex.zcyc.0_25y", "moex.zcyc.10y", "moex.brent_front", "moex.fx.usdrub_tom", "moex.cbrf.usd"} <= set(metas)
    assert metas["moex.zcyc.10y"].freq == "D" and "10" in metas["moex.zcyc.10y"].name
    # непрерывный Brent: на каждую дату ближайший действующий контракт (BRX6 до экспирации, потом BRZ6)
    b = series(df, "moex.brent_front")
    x6 = {r["TRADEDATE"]: r["SETTLEPRICE"] for r in json.loads(next(FIX.joinpath("moex").glob("brent_BRX6*.json")).read_text())["rows"]}
    z6 = {r["TRADEDATE"]: r["SETTLEPRICE"] for r in json.loads(next(FIX.joinpath("moex").glob("brent_BRZ6*.json")).read_text())["rows"]}
    for d, v in b.items():
        k = d.strftime("%Y-%m-%d")
        assert v == (x6[k] if k in x6 and x6[k] is not None else z6[k])
    assert len(b) == len(set(x6) | set(z6)) or len(b) >= len(x6)


def test_calendar_and_isdayoff_fallback():
    src, df, metas = parsed("calendar")
    check_contract(df, metas)
    wd = series(df, "calendar.workdays")
    assert wd[pd.Timestamp("2026-01-01")] == 15                          # январь 2026: 16 нерабочих дней из 31
    assert wd.sum() == 247 or 240 <= wd.sum() <= 255
    from engine.sources.calendar import isdayoff_to_calendar
    flags = "1" * 31 + "0" * 334
    cal = isdayoff_to_calendar(2026, flags)
    assert len(cal["months"]) == 12 and cal["months"][0]["days"].count(",") == 30


def test_weather():
    src, df, metas = parsed("weather")
    check_contract(df, metas)
    t = series(df, "weather.temp_mean.moscow")
    assert list(t.index) == [pd.Timestamp("2026-08-01"), pd.Timestamp("2026-09-01")]   # только полные месяцы
    assert series(df, "weather.precip.moscow").min() >= 0 and metas["weather.precip.moscow"].geo_level == "city"
    from engine.config import load_config
    cities = load_config("cities")["cities"]
    assert len(cities) == 13 and {c["name"] for c in cities} >= {"Москва", "Санкт-Петербург", "Воронеж"}
    assert all(c["region"] and -90 < c["lat"] < 90 for c in cities)


def test_news_rss(tmp_path):
    from engine.sources.news_rss import extract_items, merge_day
    raw = (FIX / "news_rss" / "interfax.xml").read_bytes()
    items = extract_items(raw, "interfax")
    assert len(items) == 3
    assert set(items[0]) == {"title", "link", "published", "source", "rubric"}       # только эти поля, без текста статьи
    assert items[0]["published"].endswith("+03:00") and items[0]["link"].startswith("http")
    assert len(merge_day(items, items)) == 3                                          # дедупликация по ссылке
    src, df, metas = parsed("news_rss")
    check_contract(df, metas)
    assert all(sid.startswith("news_rss.count.") for sid in metas)
    assert int(df["value"].sum()) == 4


def test_telegram_parse_fixture_messages():
    from engine.sources.telegram import MAX_TEXT, message_record
    msgs = [SimpleNamespace(id=m["id"], date=pd.Timestamp(m["date"]).to_pydatetime(), message=m["message"])
            for m in json.loads((FIX / "telegram" / "messages.json").read_text(encoding="utf-8"))]
    recs = [r for r in (message_record("centralbank_rus", m) for m in msgs) if r]
    assert len(recs) == 2                                                             # пустое сообщение пропущено
    assert len(recs[0]["text"]) == MAX_TEXT and "\n" not in recs[0]["text"]
    assert recs[0]["link"] == "https://t.me/centralbank_rus/101" and recs[0]["channel"] == "centralbank_rus"
    assert registry.entries()["telegram"].enabled is False


def test_telegram_needs_credentials_from_environment(monkeypatch):
    from engine.sources.telegram import TelegramSource
    for k in ("TELEGRAM_API_ID", "TELEGRAM_API_HASH", "TELEGRAM_SESSION"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(SourceUnavailable):
        TelegramSource.credentials()
    monkeypatch.setenv("TELEGRAM_API_ID", "12345")
    monkeypatch.setenv("TELEGRAM_API_HASH", "h")
    monkeypatch.setenv("TELEGRAM_SESSION", "s")
    assert TelegramSource.credentials() == (12345, "h", "s")


def test_telegram_series_from_saved_messages(tmp_path):
    (tmp_path / "centralbank_rus.jsonl").write_text(
        "\n".join(json.dumps({"date": d, "channel": "centralbank_rus", "text": "t", "link": f"https://t.me/centralbank_rus/{i}"})
                  for i, d in enumerate(["2026-11-17T09:00:00+00:00", "2026-11-17T10:00:00+00:00", "2026-11-18T10:00:00+00:00"])) + "\n",
        encoding="utf-8")
    src, df, metas = parsed("telegram", raw_dir=tmp_path)
    check_contract(df, metas)
    assert series(df, "telegram.count.centralbank_rus").tolist() == [2, 1]


def test_sberindex_drop_folder(tmp_path):
    src, df, metas = parsed("sberindex")
    check_contract(df, metas)
    nom = series(df, "sberindex.spending_growth_nominal.ru")
    assert nom.iloc[0] == pytest.approx(0.125) and len(nom) == 3 and "sberindex.spending_growth_real.ru" in metas
    assert "sberindex.spending_growth_nominal.92" in metas                            # регион распознан по названию
    # пустая папка – не ошибка: источник просто «ждёт файлов»
    src2 = registry.build(registry.entries()["sberindex"], raw_dir=tmp_path)
    ctx = Context("sberindex", tmp_path, {}, today=date(2026, 11, 18))
    res = src2.fetch(ctx)
    assert res.notes and "положите" in res.notes[0] and src2.parse(ctx).empty


def test_trudvsem():
    from engine.sources.trudvsem import offered_salary, summarize
    src, df, metas = parsed("trudvsem")
    check_contract(df, metas)
    assert series(df, "trudvsem.vacancies.45").tolist() == [3, 3]                     # Москва: 4 вакансии, одна удалена
    assert series(df, "trudvsem.vacancies.ru").iloc[0] == 6                           # «На модерации» не считается
    # вилка 100–140 тыс. -> 120, только «от» 80 (удалена), только «до» 90 -> 90; медиана по двум значениям
    assert series(df, "trudvsem.salary_median.45").iloc[0] == pytest.approx(105000)
    assert series(df, "trudvsem.work_places.45").iloc[0] == 4 and series(df, "trudvsem.work_places.45").iloc[1] == 7
    assert "trudvsem.vacancies.92" in metas and metas["trudvsem.vacancies.92"].freq == "W"
    assert offered_salary(pd.Series([0, 5]), pd.Series([0, None])).isna().tolist() == [True, False]
    assert not summarize(pd.read_parquet(FIX / "trudvsem" / "vacancies_2026-11-10.parquet")).empty


def test_emiss_manual_file_and_regions():
    src, df, metas = parsed("emiss")
    check_contract(df, metas)
    assert {"emiss.wage_nominal.ru", "emiss.wage_nominal.45", "emiss.wage_nominal.92"} <= set(metas)
    assert series(df, "emiss.wage_nominal.45").tolist() == [120000.0, 135000.5, 150100.0]
    assert metas["emiss.wage_nominal.45"].freq == "Y" and metas["emiss.wage_nominal.45"].geo_level == "region"
    assert series(df, "emiss.wage_nominal.ru").index[0] == pd.Timestamp("2022-01-01")


def test_emiss_indicators_titles_are_verified():
    """Показатели этапа 2 заведены только с названиями, сверенными на fedstat.ru (не угаданные)."""
    from engine.sources.emiss import specs
    s = {x["id"]: x for x in specs()}
    assert s[58701]["name"] == "wage_nominal" and "заработная плата" in s[58701]["title"]
    assert s[31074]["name"] == "cpi_mom" and "потребительских цен" in s[31074]["title"]


def test_fns_forms_pages_and_reports():
    from engine.sources.fns_forms import form_years, period_start, report_links
    idx = (FIX / "fns_forms" / "forms_index.html").read_text(encoding="utf-8")
    assert form_years(idx, "1-НМ") == {2024: "14969328/", 2025: "16031004/", 2026: "16619097/"}
    assert form_years(idx, "5-ТУР") == {2025: "16545824/", 2026: "16640148/"} and form_years(idx, "5-ПСН") == {}
    links = report_links((FIX / "fns_forms" / "year_page.html").read_text(encoding="utf-8"))
    assert links["2026-09-01"].endswith("1nm010926reg.zip")                          # региональный файл, а не общий .xlsx
    assert links["2025-04-01"].endswith("5tur_01042025reg.xlsx") and links["2018-11-01"].endswith("4nm011118reg.zip")
    assert links["2023-10-01"].endswith("1nm011023ut.zip")                          # запасной вариант без «reg»
    assert period_start("2026-07-01", "M") == pd.Timestamp("2026-06-01")
    assert period_start("2026-07-01", "Q") == pd.Timestamp("2026-04-01")
    assert period_start("2026-01-01", "Y") == pd.Timestamp("2025-01-01")


def test_fns_forms_parse_reports():
    src, df, metas = parsed("fns_forms")
    check_contract(df, metas)
    # 5-УСН за 2025 год: Москва, Россия, Чукотка, Белгородская область
    n = series(df, "fns.5usn.taxpayers_filed.45")
    assert n.index.tolist() == [pd.Timestamp("2025-01-01")] and n.iloc[0] > 100000
    assert {"fns.5usn.tax_calculated.ru", "fns.5usn.tax_calculated.77", "fns.5usn.tax_calculated.14"} <= set(metas)
    assert metas["fns.5usn.tax_calculated.45"].freq == "Y" and metas["fns.5usn.tax_calculated.45"].geo_level == "region"
    # 1-НМ: нарастающий итог «на 01.02» (январь) и «на 01.03» (январь–февраль) -> значения за месяц
    r = series(df, "fns.1nm.received_total.45")
    assert r.index.tolist() == [pd.Timestamp("2026-01-01"), pd.Timestamp("2026-02-01")]
    assert r.iloc[1] == pytest.approx(r.iloc[0] * 1.0, rel=1e-9) or r.iloc[1] > 0     # фикстура: итог2 = 2 × итог1 -> февраль = январь
    assert r.iloc[1] == pytest.approx(r.iloc[0])
    assert "тыс. руб. за месяц" == metas["fns.1nm.received_total.45"].unit
    # открытые данные 5-УСН: кодировка исправлена, «X» (скрытые данные) не превращаются в числа
    assert "fns.usn_od.taxpayers_ip.79" in metas                                      # Республика Адыгея
    assert series(df, "fns.usn_od.tax_base_org.79").index[0] == pd.Timestamp("2025-01-01")


def test_rosstat_tables():
    from engine.sources.rosstat import parse_cpi_monthly, parse_weekly
    w = parse_weekly(FIX / "rosstat" / "nedel_Ipc.xlsx")
    assert w["period"].min() >= pd.Timestamp("2025-01-01") and w["value"].between(90, 110).all()
    assert not w["item"].str.startswith(("…", "*")).any()
    m = parse_cpi_monthly(FIX / "rosstat" / "ipc_mes_09-2026.xlsx")
    assert m["total"].index.max() == pd.Timestamp("2026-09-01") and 95 < m["total"].iloc[-1] < 110 and "food" in m
    src, df, metas = parsed("rosstat")
    check_contract(df, metas)
    assert any(s.startswith("rosstat.cpi_week.") for s in metas) and any(s.startswith("rosstat.price_week.") for s in metas)
    assert "rosstat.cpi_mom.total" in metas and "rosstat.cpi_region_mom.ru" in metas
    assert metas["rosstat.cpi_week.govyadina_krome_beskostnogo_myasa_kg"].freq == "W"
    rt = series(df, "rosstat.retail_turnover.total")                                  # синтетический файл в формате разбора
    assert rt.index.tolist() == [pd.Timestamp("2026-01-01"), pd.Timestamp("2026-02-01"), pd.Timestamp("2026-03-01")]


def test_rosstat_regions_codes_for_autonomous_okrugs():
    src, df, metas = parsed("rosstat")
    assert all(not s.endswith(".nan") for s in metas)


def test_rosstat_scoped_trust(tmp_path):
    """Корневой сертификат Минцифры проверяется; пакет CA и клиент работают только для Росстата."""
    import certifi
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    from engine.sources.rosstat import ScopedHttp, build_ca_bundle, host_allowed, load_root_ca
    pem = ROOT / "reference" / "certs" / "russian_trusted_root_ca.pem"
    cert = x509.load_pem_x509_certificate(load_root_ca(pem))
    assert cert.subject.rfc4514_string().startswith("CN=Russian Trusted Root CA")
    bundle = build_ca_bundle(pem, tmp_path / "bundle.pem")
    text = bundle.read_text()
    assert Path(certifi.where()).read_text().strip()[:200] in text and pem.read_text().strip() in text
    assert host_allowed("https://rosstat.gov.ru/statistics/price") and host_allowed("https://www.gks.ru/x")
    assert host_allowed("https://02.rosstat.gov.ru") and not host_allowed("https://evilrosstat.gov.ru.example.com/")
    assert not host_allowed("https://cbr.ru/") and not host_allowed("https://notrosstat.gov.ru.evil.ru/")
    http = ScopedHttp(bundle, delay_s=0)
    with pytest.raises(ValueError):
        http.get("https://www.cbr.ru/")                                               # чужой хост – отказ, без запроса
    # чужой сертификат (самоподписанный, не УЦ «Russian Trusted Root CA») не принимается
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Evil CA")])
    evil = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(pd.Timestamp("2026-01-01").to_pydatetime())
            .not_valid_after(pd.Timestamp("2030-01-01").to_pydatetime())
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True).sign(key, hashes.SHA256()))
    (tmp_path / "evil.pem").write_bytes(evil.public_bytes(serialization.Encoding.PEM))
    with pytest.raises(SourceUnavailable):
        load_root_ca(tmp_path / "evil.pem")
    with pytest.raises(SourceUnavailable):
        load_root_ca(tmp_path / "missing.pem")


def test_fetch_result_requires_some():
    r = FetchResult(notes=["a: HTTP 500"])
    with pytest.raises(SourceUnavailable):
        r.require_some("тест")
    r.changed.append("x")
    assert r.require_some("тест") is r


def test_no_secrets_in_env_example():
    """В .env.example только заглушки: ключи Telegram пустые, сессия – путь внутри data/secrets (вне git)."""
    vals = {}
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if line.startswith("TELEGRAM_"):
            k, v = line.split("=", 1)
            vals[k] = v.strip()
    assert set(vals) == {"TELEGRAM_API_ID", "TELEGRAM_API_HASH", "TELEGRAM_SESSION", "TELEGRAM_BOT_TOKEN", "TELEGRAM_BOT_USERNAME"}
    assert vals["TELEGRAM_API_ID"] == "" and vals["TELEGRAM_API_HASH"] == "" and vals["TELEGRAM_SESSION"].startswith("data/secrets")
    assert vals["TELEGRAM_BOT_TOKEN"] == "" and vals["TELEGRAM_BOT_USERNAME"] == ""      # токен бота – только в локальном .env


def test_fixtures_are_small():
    assert sum(f.stat().st_size for f in FIX.rglob("*") if f.is_file()) < 400_000


def test_publish_series_step_is_not_gated_by_spending_panel_quality():
    """Публикация рядов не должна падать из-за проверки панели расходов (её нет на чистой машине)."""
    from worker import runner
    steps = {s["name"]: s for s in runner.load_pipeline()["steps"]}
    assert not runner._gated(steps["publish_series"]) and runner._gated(steps["build_mo_map"])
