"""Этап 3: реестр целей, панель и vintage_at, преобразования, модели, конформные интервалы, сценарии, откат воркера и API
(на крошечной DuckDB в памяти, без обращения к data/civion.duckdb)."""

import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.macro import intervals as iv  # noqa: E402
from engine.macro import panel as P  # noqa: E402
from engine.macro import registry as R  # noqa: E402
from engine.macro import scenarios, serve, store, varblock  # noqa: E402
from engine.macro.core import predict  # noqa: E402


# ------------------------------------------------------------------ реестр
def test_registry_loads_and_disabled_have_reasons():
    cfg, ts = R.load()
    ids = {t.id for t in ts}
    assert {"cpi_yoy_ru", "cpi_mom_ru", "cpi_mom_region", "key_rate", "usd", "cny", "brent"} <= ids
    assert all(t.reason for t in ts if not t.enabled)
    assert all(t.horizons == [1, 3, 6, 12] for t in ts)
    assert {t.id for t in ts if t.kind == "scenario"} == {"key_rate", "usd", "cny", "eur", "brent"}
    for t in ts:
        if t.enabled and t.kind == "forecast":
            assert t.models and t.series


def test_registry_rejects_disabled_without_reason():
    with pytest.raises(ValueError, match="reason"):
        R.load({"targets": [{"id": "x", "name": "x", "enabled": False}]})


# ------------------------------------------------------------------ данные в памяти
class Keep:
    """Соединение, которое API / serve «закрывают», а тест – нет."""

    def __init__(self, con):
        self.con = con

    def execute(self, *a, **k):
        return self.con.execute(*a, **k)

    def close(self):
        pass


def _meta(sid, name, freq, level, code, **kw):
    return {"series_id": sid, "name": name, "unit": "ед.", "freq": freq, "geo_level": level, "geo_code": code, "okved": None,
            "source": "rosstat", "source_url": "u", "license": "l", "updated_at": pd.Timestamp("2026-11-18"),
            "next_expected_at": pd.Timestamp(kw.get("next", "2026-12-16"))}


@pytest.fixture
def con():
    c = duckdb.connect(":memory:")
    months = pd.date_range("2018-01-01", "2026-09-01", freq="MS")
    rng = np.random.default_rng(1)
    seas = 0.3 * np.sin(2 * np.pi * months.month / 12)
    cpi = 100.4 + seas + rng.normal(0, 0.1, len(months))
    rows = [("rosstat.cpi_mom.total", p, v, pd.Timestamp("2026-11-18 16:00")) for p, v in zip(months, cpi, strict=True)]
    metas = [_meta("rosstat.cpi_mom.total", "ИПЦ", "M", "country", "RU")]
    for code in ("45", "46"):
        sid = f"rosstat.cpi_region_mom.{code}"
        metas.append(_meta(sid, f"ИПЦ {code}", "M", "region", code))
        rows += [(sid, p, 100.3 + s + rng.normal(0, 0.1), pd.Timestamp("2026-11-18 16:00")) for p, s in zip(months, seas, strict=True)]
    days = pd.date_range("2026-01-01", "2026-11-18")
    rows += [("cbr.fx.usd", d, 80 + 0.01 * i, pd.Timestamp("2026-11-18 16:00")) for i, d in enumerate(days)]
    metas.append(_meta("cbr.fx.usd", "USD", "D", "country", "RU", next="2026-11-19"))
    c.execute("create table series (series_id varchar, period timestamp, value double, vintage_at timestamp)")
    c.execute("create table series_meta (series_id varchar, name varchar, unit varchar, freq varchar, geo_level varchar, "
              "geo_code varchar, okved varchar, source varchar, source_url varchar, license varchar, updated_at timestamp, "
              "next_expected_at timestamp)")
    c.register("_s", pd.DataFrame(rows, columns=["series_id", "period", "value", "vintage_at"]))
    c.execute("insert into series select * from _s")
    c.register("_m", pd.DataFrame(metas))
    c.execute("insert into series_meta select * from _m")
    store.ensure_tables(c)
    for h in range(1, 13):
        per = pd.Timestamp("2026-09-01") + pd.DateOffset(months=h)
        for model in ("mean_all", "ets"):
            c.execute("insert into forecasts values ('cpi_mom_ru','RU',?,?,?,?,100.1,100.4,100.7,'r1')",
                      [model, pd.Timestamp("2026-09-01"), h, per])
    c.execute("insert into model_metrics values ('cpi_mom_ru','mean_all',1,0.3,0.003,0.8,0.8,40,'origin a…b',0.9,30,'cal',-0.4,0.4,'r1')")
    for s, k in (("низкий", -1), ("базовый", 0), ("высокий", 1)):
        for h in range(1, 13):
            c.execute("insert into scenarios values ('usd',?,?,?,'метод','r1')",
                      [s, pd.Timestamp("2026-11-01") + pd.DateOffset(months=h), 82.0 + k * h])
    return c


# ------------------------------------------------------------------ панель, vintage, утечки
def test_target_panel_and_monthly_aggregation(con):
    _, ts = R.load()
    t = next(x for x in ts if x.id == "cpi_mom_region")
    td = P.load_target(t, con)
    p = td.panel()
    assert sorted(td.entities) == ["45", "46"] and set(p.columns) == {"entity", "date", "value"}
    assert p["date"].max() == pd.Timestamp("2026-09-01")
    # дневной ряд -> месяц: неполный текущий месяц (ноябрь, данные до 18-го) не попадает
    t2 = R.Target(id="usd_m", name="usd", series=["cbr.fx.usd"], agg="mean", freq="D")
    pm = P.load_target(t2, con).panel()
    assert pm["date"].max() == pd.Timestamp("2026-10-01") and len(pm) == 10


def test_no_leakage_future_values_do_not_change_past_panel(con):
    _, ts = R.load()
    t = next(x for x in ts if x.id == "cpi_mom_ru")
    origin = pd.Timestamp("2025-06-01")
    before = P.load_target(t, con).panel(origin=origin)
    con.execute("update series set value = value + 50 where series_id = 'rosstat.cpi_mom.total' and period > ?", [origin])
    after = P.load_target(t, con).panel(origin=origin)
    pd.testing.assert_frame_equal(before, after)
    assert after["date"].max() == origin


def test_vintage_cutoff_uses_known_version():
    raw = pd.DataFrame({
        "series_id": ["a"] * 4, "period": pd.to_datetime(["2026-01-01", "2026-02-01", "2026-02-01", "2026-03-01"]),
        "value": [1.0, 2.0, 2.5, 3.0],
        "vintage_at": pd.to_datetime(["2026-03-05", "2026-03-05", "2026-04-20", "2026-04-20"])})
    # на 10 апреля: февраль – исходная версия 2.0, мартовской публикации ещё нет
    got = P.as_of(raw, pd.Timestamp("2026-04-10")).set_index("period")["value"]
    assert got.to_dict() == {pd.Timestamp("2026-01-01"): 1.0, pd.Timestamp("2026-02-01"): 2.0}
    full = P.as_of(raw, None).set_index("period")["value"]
    assert full[pd.Timestamp("2026-02-01")] == 2.5 and len(full) == 3


# ------------------------------------------------------------------ преобразования и модели
@pytest.mark.parametrize("tr", ["level", "log", "yoy", "mom"])
def test_transform_roundtrip(tr):
    idx = pd.date_range("2020-01-01", periods=40, freq="MS")
    y = pd.Series(100 + np.arange(40) * 0.5 + np.sin(np.arange(40)), index=idx)
    truth = y.iloc[-6:].to_numpy()
    base = y.iloc[:-6]
    z = P.forward(y, tr)
    fc = z.iloc[-6:].to_numpy()
    back = P.inverse(base, fc, tr)
    assert np.allclose(back, truth, rtol=1e-9)


def test_baselines_and_ets_run(con):
    _, ts = R.load()
    t = next(x for x in ts if x.id == "cpi_mom_ru")
    td = P.load_target(t, con)
    origin = pd.Timestamp("2026-09-01")
    out, rep = predict(t, ["naive", "seasonal_naive", "seasonal_naive_drift", "ets", "theta", "chronos"],
                       {origin: td.panel(origin)}, None, 12, {}, n_jobs=1)
    assert set(out["model"]) == {"naive", "seasonal_naive", "seasonal_naive_drift", "ets", "theta"}
    assert "chronos" in rep["skipped"]                       # весов нет – модель пропущена, расчёт не упал
    assert (out.groupby("model")["h"].nunique() == 12).all() and np.isfinite(out["yhat"]).all()
    sn = out[out["model"] == "seasonal_naive"].sort_values("h")["yhat"].to_numpy()
    hist = td.panel(origin).set_index("date")["value"]
    assert np.isclose(sn[0], hist[pd.Timestamp("2025-10-01")])


def test_bvar_shrinkage_and_close_to_var_on_ar1():
    rng = np.random.default_rng(0)
    n = 200
    y = np.zeros((n, 2))
    for t in range(1, n):
        y[t] = 0.6 * y[t - 1] + rng.normal(0, 1, 2)
    mu = y.mean(axis=0)
    tight = varblock.bvar_forecast(y, 6, lags=1, lam=1e-4, theta=1e-2)        # почти приор: ряд = константа
    loose = varblock.bvar_forecast(y, 6, lags=1, lam=10.0, theta=1.0)         # приор слабый: почти OLS
    ols = varblock.var_forecast(y, 6, max_lags=1)
    assert np.allclose(tight, mu, atol=0.05)
    assert np.allclose(loose, ols, atol=0.05)


def test_gbm_global_runs_on_small_panel():
    from engine.macro import gbm
    rng = np.random.default_rng(3)
    months = pd.date_range("2021-01-01", periods=48, freq="MS")
    rows = [{"entity": f"r{i}", "date": d, "value": 100 + 0.3 * np.sin(2 * np.pi * d.month / 12) + rng.normal(0, 0.1)}
            for i in range(8) for d in months]
    out = gbm.forecast_panel(pd.DataFrame(rows), 6, None, {"n_estimators": 30, "min_child_samples": 5, "lags": [1, 2, 3]})
    assert set(out["h"]) == set(range(1, 7)) and out["entity"].nunique() == 8
    assert out["yhat"].between(99, 101).all()


# ------------------------------------------------------------------ интервалы
def test_conformal_offsets_cover_nominal_on_iid_errors():
    rng = np.random.default_rng(0)
    n = 400
    pts = pd.DataFrame({"entity": "RU", "origin": pd.date_range("2000-01-01", periods=n, freq="MS"), "h": 1})
    pts["date"] = pts["origin"] + pd.DateOffset(months=1)
    pts["yhat"] = 100.0
    pts["y"] = 100 + rng.normal(0, 1, n)
    cov = iv.rolling_coverage(pts, "abs", min_cal=20)
    assert 0.74 <= cov["coverage80"].iloc[0] <= 0.86
    o = iv.offsets(pts["y"] - pts["yhat"], 20)
    assert o[0] < 0 < o[1] and abs(o[0] + o[1]) < 0.5
    assert iv.offsets(np.array([1.0, 2.0]), 8) is None
    lo, hi = iv.apply(np.array([100.0]), -0.1, 0.1, "rel")
    assert lo[0] < 100 < hi[0]


def test_calibration_window_is_reported():
    p = pd.DataFrame({"entity": "RU", "origin": pd.date_range("2024-01-01", periods=20, freq="MS"), "h": 3})
    p["date"] = p["origin"] + pd.DateOffset(months=3)
    p["yhat"], p["y"] = 1.0, 1.0 + np.linspace(-1, 1, 20)
    cal = iv.calibrate(p, "abs", 8)
    assert cal[3]["n"] == 20 and "2024-01" in cal[3]["window"]
    filled = iv.fill_horizons(cal, [1, 2, 3, 4])
    assert filled[4]["filled"] is False or filled[4]["lo"] == cal[3]["lo"]


# ------------------------------------------------------------------ сценарии
def test_forward_path_flat_and_sloped():
    assert np.allclose(scenarios.forward_path({0.25: 10, 1: 10, 3: 10}, 12), 10)
    up = scenarios.forward_path({0.25: 10, 1: 12, 3: 14}, 12)
    assert up[-1] > up[0] > 9.9


def test_scenarios_ordering(con):
    rows = [("cbr.key_rate", d, 14.0 + (i % 5) * 0.25, pd.Timestamp("2026-11-18")) for i, d in enumerate(pd.date_range("2020-01-01", "2026-11-18"))]
    con.execute("create table series_latest as select * from series where 1=0")
    con.register("_k", pd.DataFrame(rows, columns=["series_id", "period", "value", "vintage_at"]))
    con.execute("insert into series_latest select * from _k")
    for sid, v in (("moex.zcyc.0_25y", 13.3), ("moex.zcyc.1y", 14.0), ("moex.zcyc.3y", 15.5)):
        con.execute("insert into series_latest values (?,?,?,?)", [sid, pd.Timestamp("2026-11-17"), v, pd.Timestamp("2026-11-18")])
    con.execute("insert into series_latest select 'cbr.fx.usd', period, value, vintage_at from series where series_id='cbr.fx.usd'")
    cfg, ts = R.load()
    out, errs = scenarios.build(cfg, [t for t in ts if t.id in ("key_rate", "usd")], con)
    assert not errs, errs
    for tid in ("key_rate", "usd"):
        pv = out[out["target_id"] == tid].pivot(index="period", columns="scenario", values="value")
        assert len(pv) == 12 and (pv["низкий"] <= pv["базовый"] + 1e-9).all() and (pv["базовый"] <= pv["высокий"] + 1e-9).all()
    assert out["method"].str.len().min() > 20


# ------------------------------------------------------------------ DuckDB: перенос таблиц при публикации рядов
def test_series_publication_keeps_macro_tables(tmp_path, monkeypatch):
    from engine.sources import store as sstore
    f = tmp_path / "civion.duckdb"
    monkeypatch.setattr(sstore, "DUCKDB_FILE", f)
    c = duckdb.connect(str(f))
    c.execute("create table forecasts (target_id varchar, p50 double)")
    c.execute("insert into forecasts values ('cpi_mom_ru', 100.5)")
    c.close()
    s = pd.DataFrame({"series_id": ["a"], "period": [pd.Timestamp("2026-01-01")], "value": [1.0],
                      "vintage_at": [pd.Timestamp("2026-02-01")]})
    m = pd.DataFrame([_meta("a", "a", "M", "country", "RU")])[sstore.META_COLS]
    sstore._publish_duckdb(s, m)
    c = duckdb.connect(str(f), read_only=True)
    assert c.execute("select p50 from forecasts").fetchone()[0] == 100.5
    assert c.execute("select count(*) from series").fetchone()[0] == 1
    c.close()


# ------------------------------------------------------------------ откат воркера по качеству макромоделей
def _points(rows):
    return pd.DataFrame(rows, columns=["target_id", "model", "entity", "origin", "h", "y", "yhat"])


def test_macro_check_rolls_back_on_mae_rise(tmp_path, monkeypatch):
    from worker import runner
    old = tmp_path / "backup"
    (old / "reports/macro").mkdir(parents=True)
    (tmp_path / "reports/macro").mkdir(parents=True)
    org = pd.date_range("2024-01-01", periods=40, freq="MS")
    base = [("cpi_mom_ru", "mean_all", "RU", o, 1, 100.0, 100.1) for o in org]
    worse = [("cpi_mom_ru", "mean_all", "RU", o, 1, 100.0, 100.5) for o in org]
    _points(base).to_parquet(old / "reports/macro/backtest_points.parquet")
    monkeypatch.setattr(runner, "BACKUP_DIR", old)
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    _points(worse).to_parquet(tmp_path / "reports/macro/backtest_points.parquet")
    probs = runner.macro_check({"max_model_mae_rise": 0.25, "min_macro_points": 30})
    assert len(probs) == 1 and "cpi_mom_ru" in probs[0]
    _points(base).to_parquet(tmp_path / "reports/macro/backtest_points.parquet")
    assert runner.macro_check({"max_model_mae_rise": 0.25, "min_macro_points": 30}) == []


# ------------------------------------------------------------------ API
@pytest.fixture
def client(con, monkeypatch):
    from fastapi.testclient import TestClient

    import api.app as srv
    monkeypatch.setattr(serve, "connect", lambda *a, **k: Keep(con))
    monkeypatch.setattr(P, "connect", lambda *a, **k: Keep(con))
    return TestClient(srv.app)


def test_api_targets(client):
    r = client.get("/api/macro/targets")
    assert r.status_code == 200
    d = r.json()
    byid = {i["id"]: i for i in d["items"]}
    cpi = byid["cpi_mom_ru"]
    assert cpi["enabled"] and cpi["last_period"] == "2026-09-01" and cpi["freshness"] in ("актуально", "просрочено")
    assert cpi["has_forecast"] and byid["usd"]["has_scenarios"]
    assert byid["unemployment_region"]["enabled"] is False and byid["unemployment_region"]["reason"]
    assert d["n_disabled"] >= 5


def test_api_forecast(client):
    r = client.get("/api/macro/forecast/cpi_mom_ru")
    assert r.status_code == 200
    d = r.json()
    assert d["entity"] == "RU" and d["source"] == "Росстат" and d["data_updated_at"] == "2026-11-18"
    assert len(d["forecast"]) == 12 and d["forecast"][0]["p10"] < d["forecast"][0]["p50"] < d["forecast"][0]["p90"]
    assert d["history"][-1]["period"] == "2026-09-01" and set(d["models"]) == {"mean_all", "ets"}
    assert d["metrics"][0]["model"] == "mean_all" and d["metrics"][0]["coverage80"] == 0.8
    # регион: нужен entity
    assert client.get("/api/macro/forecast/cpi_mom_region").status_code == 404
    reg = client.get("/api/macro/forecast/cpi_mom_region", params={"entity": "45"})
    assert reg.status_code == 200 and reg.json()["entity_name"] == "Москва" and reg.json()["forecast"] == []
    assert client.get("/api/macro/forecast/cpi_mom_region", params={"entity": "99999"}).status_code == 404
    assert client.get("/api/macro/forecast/nope").status_code == 404
    off = client.get("/api/macro/forecast/unemployment_region").json()
    assert off["enabled"] is False and off["reason"]
    assert client.get("/api/macro/forecast/usd").status_code == 404           # сценарная цель


def test_api_scenarios(client):
    r = client.get("/api/macro/scenarios/usd")
    assert r.status_code == 200
    d = r.json()
    assert set(d["scenarios"]) == {"низкий", "базовый", "высокий"} and "не прогноз" in d["label"]
    assert len(d["scenarios"]["базовый"]["points"]) == 12 and d["last_value"] is not None
    assert client.get("/api/macro/scenarios/cpi_mom_ru").status_code == 404


# ------------------------------------------------------------------ исправление ×100 у рядов ЦБ
def test_apply_corrections_removes_x100_vintages_and_restamps(tmp_path, monkeypatch):
    from engine.sources import store as sstore
    monkeypatch.setattr(sstore, "BY_SOURCE", tmp_path / "by_source")
    monkeypatch.setattr(sstore, "CORRECTIONS_APPLIED", tmp_path / "applied.json")
    t1, t2 = pd.Timestamp("2026-11-18 16:22"), pd.Timestamp("2026-11-18 19:32")
    per = pd.to_datetime(["2020-01-01", "2020-02-01", "2020-03-01"])
    rows = [("cbr.key_rate", p, v, t1) for p, v in zip(per[:2], (1400.0, 1425.0), strict=True)]
    rows += [("cbr.key_rate", p, v, t2) for p, v in zip(per[:2], (14.0, 14.25), strict=True)]
    rows += [("cbr.key_rate", per[2], 1450.0, t1)]                                   # периода нет в исправленной загрузке
    rows += [("cbr.fx.usd", per[0], 70.0, t1)]                                       # другой ряд не трогаем
    (tmp_path / "by_source").mkdir()
    pd.DataFrame(rows, columns=sstore.SERIES_COLS).to_parquet(tmp_path / "by_source/cbr.parquet")
    corr = [{"id": "x", "source": "cbr", "series": ["cbr.key_rate"], "bad_before": "2026-11-18 18:00"}]
    assert sstore.apply_corrections(corr) == ["x"]
    out = pd.read_parquet(tmp_path / "by_source/cbr.parquet")
    kr = out[out.series_id == "cbr.key_rate"].sort_values("period")
    assert kr["value"].tolist() == [14.0, 14.25] and (kr["vintage_at"] == t1).all()   # проценты, время первой загрузки
    assert out[out.series_id == "cbr.fx.usd"]["value"].iloc[0] == 70.0
    assert sstore.apply_corrections(corr) == []                                       # второй раз – ничего


def test_published_cbr_series_have_no_x100_vintage_in_any_version():
    from engine.sources import store as sstore
    if not sstore.DUCKDB_FILE.exists():
        pytest.skip("нет data/civion.duckdb")
    c = duckdb.connect(str(sstore.DUCKDB_FILE), read_only=True)
    try:
        n = c.execute("select count(*) from series where series_id in ('cbr.key_rate','cbr.infl_yoy','cbr.ruonia','cbr.infl_target') "
                      "and value > 100").fetchone()[0]
        has = c.execute("select count(*) from series where series_id = 'cbr.key_rate'").fetchone()[0]
    finally:
        c.close()
    if not has:
        pytest.skip("в DuckDB нет ряда ставки")
    assert n == 0


def test_key_rate_covariate_is_percent_at_early_origin(con):
    rows = [("cbr.key_rate", d, 7.5 + (i % 3) * 0.25, pd.Timestamp("2026-11-18 16:22")) for i, d in enumerate(pd.date_range("2018-01-01", "2026-11-18"))]
    con.register("_kr", pd.DataFrame(rows, columns=["series_id", "period", "value", "vintage_at"]))
    con.execute("insert into series select * from _kr")
    con.execute("insert into series_meta select * from (select 'cbr.key_rate','k','%','D','country','RU',null,'cbr','u','l',"
                "timestamp '2026-11-18',timestamp '2026-11-19')")
    cfg, _ = R.load()
    cov = P.covariates(cfg, con)
    early = cov.loc[:pd.Timestamp("2019-06-01"), "key_rate"]
    assert len(early) and early.between(0, 30).all()
