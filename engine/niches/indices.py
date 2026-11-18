"""Индексы ниши по городу, 0–100, у каждого – пояснение в одну строку (таблица niche_index в data/niches.duckdb).

demand           спрос: 60% – сезонная фаза на ближайшие 3 месяца (средний коэффициент профиля: 1,0 -> 50, ±0,25 -> 0/100),
                 40% – тренд поискового интереса (Google Trends: среднее за последние 12 мес. к предыдущим 12: 0% -> 50, ±50% -> 0/100);
                 нет Trends – только сезонная фаза; нет профиля – 50 «нет данных».
margin_pressure  давление на маржу: рост затрат за 12 мес. минус рост цен продажи (п. п.) + валютная добавка.
                 Затраты = доли закупки, логистики и энергии растут как ИПЦ групп закупки (cpi_input в okved_links.csv),
                 аренда, ФОТ и прочее – как ИПЦ услуг (прокси; ФОТ региона отдельно в «Прогнозе»). Цены продажи – ИПЦ группы
                 cpi_output. Рост – накопленный базовый (mean_all, P50) прогноз ИПЦ региона на 12 мес. (нет региона – Россия).
                 Валюта: импортоёмкость × доля закупки × ожидаемое изменение курса доллара за 12 мес. по базовому сценарию.
                 0 п. п. -> 50; +3,3 п. п. -> 100; −3,3 -> 0 (чем выше, тем сильнее давление).
competition      конкуренция: перцентиль плотности МСП на 10 тыс. жителей среди 13 регионов стартовых городов (engine/niches/competition.py).
pricing_window   окно ценового манёвра: 50 + 4·(рост цен категории − общий рост цен) + 3·импортоёмкость·рост курса (конкуренты,
                 зависящие от импорта, будут повышать цены) – чем выше, тем легче поднять цену. Для конкретного бизнеса
                 поправляется его долей импорта и импортом конкурентов (api: personal).
season_phase     положение в годовом цикле: (коэффициент месяца − минимум) / (максимум − минимум) · 100 и фаза
                 rising / peak / falling / trough (flat – профиль плоский)."""

from __future__ import annotations

import json
import logging
from datetime import date

import numpy as np
import pandas as pd

from engine.niches import links, okved, season, store, trends
from engine.niches import competition as comp

log = logging.getLogger("niches.indices")
INDEX_IDS = ("demand", "margin_pressure", "competition", "pricing_window", "season_phase")
PHASE_NAMES = {"rising": "рост", "peak": "пик", "falling": "спад", "trough": "провал", "flat": "без сезонности"}


def _clip(x: float) -> float:
    return float(max(0.0, min(100.0, x)))


# ---------------------------------------------------------------- макро

class Macro:
    """Накопленный базовый прогноз ИПЦ групп (12 мес.) по регионам и России, изменение курса доллара за 12 мес."""

    def __init__(self):
        self.cum: dict[tuple[str, str], float] = {}          # (группа, регион|'RU') -> доля
        self.fx12: float | None = None
        self.fx12_high: float | None = None
        self.notes: list[str] = []
        try:
            from engine.macro import panel as P
            con = P.connect(retries=4)
        except Exception as e:      # noqa: BLE001
            self.notes.append(f"нет прогнозов ИПЦ: {e}")
            return
        try:
            for g, t_ru, t_reg in (("food", "cpi_mom_food_ru", "cpi_mom_food_region"), ("nonfood", "cpi_mom_nonfood_ru", "cpi_mom_nonfood_region"),
                                   ("services", "cpi_mom_services_ru", "cpi_mom_services_region"), ("total", "cpi_mom_ru", "cpi_mom_region")):
                for t in (t_ru, t_reg):
                    d = con.execute("select entity, horizon, p50 from forecasts where target_id = ? and model = 'mean_all' and horizon <= 12 "
                                    "order by entity, horizon", [t]).df()
                    for ent, gg in d.groupby("entity"):
                        if len(gg) >= 6:
                            self.cum[(g, str(ent))] = float(np.prod(gg["p50"].to_numpy() / 100.0) - 1.0)
        except Exception as e:      # noqa: BLE001
            self.notes.append(f"прогнозы ИПЦ не прочитаны: {e}")
        finally:
            con.close()
        try:
            from engine.business import macro_ctx
            ctx = macro_ctx.load_ctx(None)
            f = ctx.fx.get("USD")
            if f is not None:
                self.fx12 = float(f.paths["базовый"][-1] / f.current - 1.0)
                self.fx12_high = float(f.paths["высокий"][-1] / f.current - 1.0)
        except Exception as e:      # noqa: BLE001
            self.notes.append(f"курс доллара: {e}")

    def growth(self, group: str, region: str | None) -> float | None:
        for ent in ((region,) if region else ()) + ("RU",):
            v = self.cum.get((group, ent))
            if v is not None:
                return v
        return None


# ---------------------------------------------------------------- отдельные индексы

def season_phase(f: np.ndarray, month: int) -> tuple[float, str]:
    if np.allclose(f, 1.0):
        return 50.0, "flat"
    lo, hi = float(f.min()), float(f.max())
    pos = (f[month - 1] - lo) / (hi - lo) if hi > lo else 0.5
    nxt, prv = f[month % 12], f[(month - 2) % 12]
    if pos >= 0.8:
        ph = "peak"
    elif pos <= 0.2:
        ph = "trough"
    else:
        ph = "rising" if nxt > prv else "falling"
    return _clip(pos * 100), ph


def demand_index(f: np.ndarray, month: int, trend_yoy: float | None, has_profile: bool) -> tuple[float, str]:
    if not has_profile and trend_yoy is None:
        return 50.0, "нет данных о сезонности и поисковом интересе"
    nxt = float(np.mean([f[(month + i) % 12] for i in range(3)]))      # ближайшие 3 месяца: следующий, +2, +3
    s_season = _clip(50 + 200 * (nxt - 1.0))
    txt = f"ближайшие 3 мес. в среднем {nxt:.2f} от обычного месяца"
    if trend_yoy is None:
        return s_season, txt
    s_trend = _clip(50 + 100 * trend_yoy)
    t = f"поисковый интерес {'+' if trend_yoy >= 0 else ''}{trend_yoy:.0%} к прошлому году"
    return 0.6 * s_season + 0.4 * s_trend, txt + "; " + t


def margin_pressure(link: links.Link | None, macro: Macro, region: str | None) -> tuple[float, str, dict]:
    if link is None:
        return 50.0, "нет связки ОКВЭД со структурой затрат", {}
    g_in = [macro.growth(g, region) for g in link.cpi_input]
    g_in = [x for x in g_in if x is not None]
    g_srv = macro.growth("services", region)
    g_out = [macro.growth(g, region) for g in link.cpi_output]
    g_out = [x for x in g_out if x is not None]
    if not g_in or g_srv is None or not g_out:
        return 50.0, "нет прогноза ИПЦ для групп этой ниши", {}
    c = link.costs
    in_share = c["purchase"] + c["logistics"] + c["energy"]
    srv_share = 1 - in_share
    cost_growth = in_share * float(np.mean(g_in)) + srv_share * g_srv
    out_growth = float(np.mean(g_out))
    fx_term = 0.0
    if macro.fx12 is not None:
        fx_term = link.import_intensity * c["purchase"] * macro.fx12
    raw_pp = (cost_growth - out_growth + fx_term) * 100
    val = _clip(50 + raw_pp * 15)
    txt = (f"затраты вырастут на {cost_growth:.1%} за 12 мес., цены продажи – на {out_growth:.1%}"
           + (f", курс добавит {fx_term * 100:+.1f} п. п. (импорт {link.import_intensity:.0%})" if macro.fx12 is not None else ""))
    if macro.fx12_high is not None and link.import_intensity * c["purchase"] > 0.05:
        txt += f"; при высоком сценарии курса ({macro.fx12_high:+.0%} за 12 мес.) добавка {link.import_intensity * c['purchase'] * macro.fx12_high * 100:+.1f} п. п."
    return val, txt, {"cost_growth": cost_growth, "output_growth": out_growth, "fx_term": fx_term, "fx12": macro.fx12, "fx12_high": macro.fx12_high}


def pricing_window(link: links.Link | None, macro: Macro, region: str | None) -> tuple[float, str, dict]:
    if link is None:
        return 50.0, "нет связки ОКВЭД", {}
    g_out = [macro.growth(g, region) for g in link.cpi_output]
    g_out = [x for x in g_out if x is not None]
    g_tot = macro.growth("total", region)
    if not g_out or g_tot is None:
        return 50.0, "нет прогноза ИПЦ для группы цен ниши", {}
    out = float(np.mean(g_out))
    imp_fx = (link.import_intensity * macro.fx12) if macro.fx12 is not None else 0.0
    val = _clip(50 + 4 * (out - g_tot) * 100 + 3 * imp_fx * 100)
    txt = (f"цены категории вырастут на {out:.1%} при общем росте {g_tot:.1%}"
           + (f"; конкуренты с импортом {link.import_intensity:.0%} подорожают на {imp_fx:.1%} из-за курса" if macro.fx12 is not None else ""))
    return val, txt, {"output_growth": out, "total_growth": g_tot, "imp_fx": imp_fx, "fx12": macro.fx12, "import_intensity": link.import_intensity}


def competition_index(c: dict | None) -> tuple[float, str]:
    if c is None:
        return 50.0, "нет данных реестра МСП по этой нише в регионе"
    yoy = f", за год {c['yoy']:+.0%}" if c.get("yoy") is not None else ""
    return float(c["percentile"]), (f"{c['count']} МСП, {c['per_10k']:.1f} на 10 тыс. жителей региона; плотнее, чем в "
                                    f"{c['percentile']:.0f}% из {c['regions_compared']} сравниваемых регионов{yoy}")


def trend_yoy(niche: str, city_id: str) -> float | None:
    for geo in ([trends.REGION_GEO.get(city_id)] if trends.REGION_GEO.get(city_id) else []) + ["RU"]:
        m = trends.load_monthly(niche, geo)
        if m is not None and len(m) >= 24:
            a, b = float(m.iloc[-12:].mean()), float(m.iloc[-24:-12].mean())
            if b > 0:
                return a / b - 1
    return None


# ---------------------------------------------------------------- расчёт всего

def compute(city_ids: list[str], today: date | None = None) -> pd.DataFrame:
    import yaml

    from engine.config import CONFIGS_DIR
    today = today or date.today()
    month = today.month
    with open(CONFIGS_DIR / "cities.yaml", encoding="utf-8") as fh:
        cities = {c["code"]: c for c in yaml.safe_load(fh)["cities"]}
    macro = Macro()
    stored = season.load_stored()
    comp_all = comp.load_all()
    trend_cache: dict[tuple[str, str], float | None] = {}
    rows = []
    now = pd.Timestamp.now()
    for city in city_ids:
        region = str(cities[city]["region"])
        for n in okved.niche_codes():
            link = links.link_for(n)
            key = (n, city) if (n, city) in stored else ((n, "RU") if (n, "RU") in stored else None)
            f = stored[key][0] if key else np.ones(12)
            tk = (n, trends.REGION_GEO.get(city, "") + "|RU")
            if tk not in trend_cache:
                trend_cache[tk] = trend_yoy(n, city)
            dem, dtxt = demand_index(f, month, trend_cache[tk], key is not None)
            mp, mtxt, mdet = margin_pressure(link, macro, region)
            cp_, ctxt = competition_index(comp_all.get((n, city)))
            pw, ptxt, pdet = pricing_window(link, macro, region)
            sp, phase = season_phase(f, month)
            stxt = f"{PHASE_NAMES[phase]}: коэффициент месяца {f[month - 1]:.2f}" if phase != "flat" else "сезонные данные по нише не найдены"
            for iid, v, t, det in (("demand", dem, dtxt, {}), ("margin_pressure", mp, mtxt, mdet), ("competition", cp_, ctxt, {}),
                                   ("pricing_window", pw, ptxt, pdet), ("season_phase", sp, stxt, {"phase": phase})):
                rows.append((n, city, iid, round(v, 1), t, json.dumps(det, ensure_ascii=False), now))
    return pd.DataFrame(rows, columns=["okved", "city_id", "index_id", "value", "explanation", "details", "computed_at"])


def run(city_ids: list[str]) -> dict:
    df = compute(city_ids)
    store.replace_table("niche_index", df)
    return {"rows": len(df), "niches": int(df["okved"].nunique()), "cities": len(city_ids)}


def get(code: str, city_id: str) -> dict:
    d = store.read("select index_id, value, explanation, details from niche_index where okved = ? and city_id = ?", [okved.niche_of(code), city_id])
    out = {}
    for r in d.itertuples():
        det = json.loads(r.details) if r.details else {}
        out[r.index_id] = {"value": float(r.value), "explanation": r.explanation, **({"phase": det["phase"]} if "phase" in det else {})}
    return out
