"""Сезонный профиль ниши и города: 12 месячных коэффициентов (среднее 1) из нескольких источников с явными весами.

Компоненты (каждый – вектор из 12 месяцев со средним 1):
  trends   поисковый интерес Google Trends (engine/niches/trends.py), RU или регион города; 5 лет, среднее отношение месяца
           к среднему своего года. Прокси спроса, не продаж: поиск растёт раньше покупок и шумит.
  events   календарные события (reference/niche_events.yaml): ЭКСПЕРТНЫЙ приор – 8 марта, выпускные, Чёрная пятница и т. д.
  weather  погодная чувствительность для погодозависимых ниш (метка warm / cold в reference/okved_synonyms.csv): 1 + beta · z,
           где z – отклонение климатической среднемесячной температуры города (данные Open-Meteo из DuckDB) в стандартных
           отклонениях по 12 месяцам.
  own      собственная история бизнеса (если ≥ 12 месяцев): остатки логарифма выручки после линейного тренда, среднее по
           календарным месяцам.

Смесь – геометрическая (по логарифмам), веса нормируются на имеющиеся компоненты:
  есть trends:   trends 0.55, events 0.30, weather 0.15 (поиск уже содержит часть календаря, поэтому events берут меньше)
  нет trends:    events 0.65, weather 0.35
  нет weather-метки или нет правил events – вес переходит к остальным.
Собственная история: итог = own^Z · ниша^(1−Z), Z = n / (n + 24), n – число месяцев истории с ненулевой выручкой
(12 мес. -> 0.33, 24 -> 0.50, 48 -> 0.67): чем длиннее ряд, тем больше ему доверяем; 24 – «полугодовая» уверенность
случайного ряда, подобрана экспертно, не обучением.
Уверенность: none (ничего нет – профиль плоский), low (только приоры events / weather), medium (есть Trends и ещё
компонент, или собственная история 12–23 мес.), high (собственная история ≥ 24 мес. вместе с профилем ниши).
Результат кэшируется в таблицах niche_seasonality / niche_season_meta (data/niches.duckdb), считает шаг niche_seasonality."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np
import pandas as pd
import yaml

from engine.config import DATA_DIR, ROOT
from engine.niches import okved, store, trends

log = logging.getLogger("niches.season")
EVENTS_YAML = ROOT / "reference" / "niche_events.yaml"
SYN_CSV = ROOT / "reference" / "okved_synonyms.csv"
W_WITH_TRENDS = {"trends": 0.55, "events": 0.30, "weather": 0.15}
W_NO_TRENDS = {"events": 0.65, "weather": 0.35}
OWN_K = 24.0
FLAT_SOURCE = "нет данных по нише"
MONTH_NAMES = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"]


@dataclass(frozen=True)
class SeasonalProfile:
    factors: np.ndarray                 # длина 12, индекс 0 – январь; среднее 1
    source: str                         # одна строка для заметок прогноза
    sources: list[dict] = field(default_factory=list)
    confidence: str = "none"
    own_weight: float = 0.0
    components: dict = field(default_factory=dict)

    def factor(self, month: int) -> float:
        return float(self.factors[month - 1])

    @property
    def is_flat(self) -> bool:
        return bool(np.allclose(self.factors, 1.0))

    @property
    def peak_months(self) -> list[int]:
        return _extremes(self.factors, top=True)

    @property
    def trough_months(self) -> list[int]:
        return _extremes(self.factors, top=False)

    def to_dict(self) -> dict:
        return {"factors": [round(float(x), 4) for x in self.factors], "peak_months": self.peak_months,
                "trough_months": self.trough_months, "sources": self.sources, "confidence": self.confidence,
                "source": self.source, "own_weight": round(self.own_weight, 3),
                "components": {k: [round(float(x), 4) for x in v] for k, v in self.components.items()}}


def _extremes(f: np.ndarray, top: bool, k: int = 2, tol: float = 0.05) -> list[int]:
    if np.allclose(f, 1.0):
        return []
    order = np.argsort(-f if top else f)[:k]
    return sorted(int(i) + 1 for i in order if (f[i] >= 1 + tol if top else f[i] <= 1 - tol))


def _norm(v: np.ndarray) -> np.ndarray:
    v = np.clip(np.asarray(v, float), 1e-3, None)
    return v / v.mean()


# ---------------------------------------------------------------- справочники

@lru_cache(maxsize=1)
def _events_cfg() -> dict:
    with open(EVENTS_YAML, encoding="utf-8") as f:
        return yaml.safe_load(f)


@lru_cache(maxsize=1)
def _weather_tags() -> dict[str, str]:
    """{ниша: warm | cold} из синонимов: метка ПЕРВОЙ строки ниши (основной вид деятельности; так «садовый центр» не
    делает погодозависимым цветочный магазин, а сочетание с зоомагазином – зоомагазин)."""
    syn = pd.read_csv(SYN_CSV, dtype=str, keep_default_na=False)
    out: dict[str, str] = {}
    seen: set[str] = set()
    for r in syn.itertuples():
        n = okved.niche_of(r.okved)
        if n in seen:
            continue
        seen.add(n)
        if r.weather:
            out[n] = r.weather
    return out


def events_vector(niche: str) -> tuple[np.ndarray, str] | None:
    cfg = _events_cfg()
    keys = [k for k in cfg["niches"] if niche.startswith(k)]
    if not keys:
        return None
    key = max(keys, key=len)
    entry = cfg["niches"][key]
    v = np.ones(12)
    used = []
    for rule in entry["rules"]:
        ev = cfg["events"][rule["event"]]
        for m, w in ev["months"].items():
            v[int(m) - 1] += rule["uplift"] * w
        used.append(f"{ev['name']} ({rule['uplift']:+.0%})")
    return _norm(v), f"{entry['name']} [{key}]: " + ", ".join(used)


@lru_cache(maxsize=32)
def climate(city_id: str) -> np.ndarray | None:
    """Климатическая среднемесячная температура города (12 значений): среднее по всем годам ряда weather.temp_mean.<город>."""
    sid = f"weather.temp_mean.{city_id}"
    df = None
    try:
        import duckdb
        con = duckdb.connect(str(DATA_DIR / "civion.duckdb"), read_only=True)
        try:
            df = con.execute("select period, value from series where series_id = ? order by period, vintage_at", [sid]).df()
        finally:
            con.close()
    except Exception as e:      # noqa: BLE001
        log.info("climate_duckdb_off  %s – читаю parquet", e)
    if df is None or df.empty:
        try:
            df = pd.read_parquet(DATA_DIR / "series" / "series.parquet", filters=[("series_id", "==", sid)])
        except Exception:       # noqa: BLE001
            return None
    if df is None or df.empty:
        return None
    df = df.drop_duplicates("period", keep="last")
    df["m"] = pd.to_datetime(df["period"]).dt.month
    c = df.groupby("m")["value"].mean().reindex(range(1, 13))
    return None if c.isna().any() else c.to_numpy()


def weather_vector(city_id: str | None, tag: str | None) -> tuple[np.ndarray, str] | None:
    if not city_id or not tag:
        return None
    cfg = _events_cfg()["weather"].get(tag)
    c = climate(city_id)
    if cfg is None or c is None or np.std(c) < 1e-6:
        return None
    z = (c - c.mean()) / c.std()
    return _norm(1 + cfg["beta"] * z), f"{'спрос растёт в тепле' if tag == 'warm' else 'спрос растёт в холода'} (beta {cfg['beta']:+.2f} на 1 σ температуры)"


def trends_vector(niche: str, city_id: str | None) -> tuple[np.ndarray, str] | None:
    geos = []
    if city_id and city_id in trends.REGION_GEO:
        geos.append(trends.REGION_GEO[city_id])
    geos.append("RU")
    for g in geos:
        idx = trends.seasonal_index(trends.load_monthly(niche, g))
        if idx is not None:
            kws = trends.keywords_by_niche().get(niche, [])
            return _norm(idx), f"Google Trends, {g}, 5 лет, слова: {', '.join(kws)}"
    return None


def own_vector(y: pd.Series | None) -> tuple[np.ndarray, int] | None:
    """Сезонность собственной выручки: остатки ln(y) после линейного тренда, среднее по календарным месяцам (нужно ≥ 12 мес.)."""
    if y is None:
        return None
    y = y[y > 0].astype(float)
    if len(y) < 12:
        return None
    t = np.arange(len(y), dtype=float)
    ly = np.log(y.to_numpy())
    a, b = np.polyfit(t, ly, 1)
    res = pd.Series(ly - (a * t + b), index=y.index)
    by = res.groupby(res.index.month).mean().reindex(range(1, 13))
    if by.isna().sum() > 3:
        return None
    by = by.fillna(0.0)
    return _norm(np.exp(by.to_numpy() - by.mean())), len(y)


# ---------------------------------------------------------------- сборка

def _blend(parts: dict[str, np.ndarray]) -> tuple[np.ndarray, dict[str, float]]:
    base = W_WITH_TRENDS if "trends" in parts else W_NO_TRENDS
    w = {k: base[k] for k in parts if k in base}
    tot = sum(w.values())
    w = {k: v / tot for k, v in w.items()}
    logv = sum(w[k] * np.log(_norm(parts[k])) for k in w)
    return _norm(np.exp(logv)), w


def build_profile(okved_code: str | None, city_id: str | None, own: pd.Series | None = None, use_trends: bool = True) -> SeasonalProfile:
    flat = SeasonalProfile(np.ones(12), FLAT_SOURCE, [], "none")
    niche = okved.niche_of(okved_code) if okved_code else None
    parts: dict[str, np.ndarray] = {}
    srcs: list[dict] = []
    if niche:
        for kind, res, label in (("trends", trends_vector(niche, city_id) if use_trends else None, "Поисковый интерес (Google Trends)"),
                                 ("events", events_vector(niche), "Календарные события – экспертный приор"),
                                 ("weather", weather_vector(city_id, _weather_tags().get(niche)), "Погодная чувствительность")):
            if res is not None:
                parts[kind] = res[0]
                srcs.append({"kind": kind, "label": label, "detail": res[1]})
    prof_f, w = (np.ones(12), {})
    if parts:
        prof_f, w = _blend(parts)
        for s in srcs:
            s["weight"] = round(w.get(s["kind"], 0.0), 3)
    conf = "none"
    if parts:
        conf = "medium" if ("trends" in parts and len(parts) >= 2) else "low"
    z = 0.0
    ov = own_vector(own)
    if ov is not None:
        vec, n = ov
        z = n / (n + OWN_K)
        logv = z * np.log(vec) + (1 - z) * np.log(prof_f)
        prof_f = _norm(np.exp(logv))
        srcs.append({"kind": "own", "label": "Ваша история продаж", "detail": f"{n} мес. истории, доверие к ней {z:.0%} (n / (n + {OWN_K:.0f}))",
                     "weight": round(z, 3)})
        conf = "high" if (n >= 24 and parts) else ("medium" if conf in ("none", "low") else conf)
        if n >= 24 and not parts:
            conf = "medium"
    if not parts and ov is None:
        return flat
    src_txt = "; ".join(f"{s['label']} ({s['weight']:.0%})" for s in srcs)
    return SeasonalProfile(prof_f, src_txt, srcs, conf, z, {k: v for k, v in parts.items()})


# ---------------------------------------------------------------- хранение

def compute_all(city_ids: list[str], niches: list[str] | None = None) -> dict:
    """Профили по всем нишам и городам + национальный (city 'RU') -> таблицы niche_seasonality / niche_season_meta."""
    niches = niches or okved.niche_codes()
    rows, metas = [], []
    now = pd.Timestamp.now()
    non_flat = 0
    for city in ["RU"] + list(city_ids):
        cid = None if city == "RU" else city
        for n in niches:
            p = build_profile(n, cid)
            if p.is_flat:
                continue
            non_flat += city == "RU"
            comp = p.components
            for m in range(12):
                rows.append((n, city, m + 1, float(p.factors[m]), *(float(comp[k][m]) if k in comp else None for k in ("trends", "events", "weather"))))
            metas.append((n, city, p.confidence, json.dumps(p.sources, ensure_ascii=False), json.dumps(p.peak_months), json.dumps(p.trough_months), now))
    seas = pd.DataFrame(rows, columns=["okved", "city_id", "month", "factor", "trends", "events", "weather"])
    meta = pd.DataFrame(metas, columns=["okved", "city_id", "confidence", "sources", "peak_months", "trough_months", "computed_at"])
    store.replace_table("niche_seasonality", seas)
    store.replace_table("niche_season_meta", meta)
    load_stored.cache_clear()
    return {"profiles": len(meta), "niches": len(niches), "non_flat_national": int(non_flat), "cities": len(city_ids)}


@lru_cache(maxsize=4)
def _stored(mtime: float) -> dict:
    seas = store.read("select okved, city_id, month, factor from niche_seasonality order by okved, city_id, month")
    meta = store.read("select * from niche_season_meta")
    out: dict = {}
    if seas.empty or meta.empty:
        return out
    f = {k: g["factor"].to_numpy() for k, g in seas.groupby(["okved", "city_id"])}
    for r in meta.itertuples():
        v = f.get((r.okved, r.city_id))
        if v is not None and len(v) == 12:
            out[(r.okved, r.city_id)] = (v, r.confidence, json.loads(r.sources))
    return out


def load_stored() -> dict:
    p = store.db_path()
    return _stored(p.stat().st_mtime if p.exists() else 0.0)


load_stored.cache_clear = _stored.cache_clear      # type: ignore[attr-defined]


def profile(okved_code: str | None, city_id: str | None, own: pd.Series | None = None) -> SeasonalProfile:
    """Профиль для бизнеса: из таблицы niche_seasonality, если пересчитана; иначе считается на лету (без сети)."""
    if not okved_code:
        return SeasonalProfile(np.ones(12), FLAT_SOURCE, [], "none")
    niche = okved.niche_of(okved_code)
    stored = load_stored()
    key = (niche, city_id) if (niche, city_id) in stored else ((niche, "RU") if (niche, "RU") in stored else None)
    if key is not None and own is None:
        v, conf, srcs = stored[key]
        txt = "; ".join(f"{s['label']} ({s['weight']:.0%})" for s in srcs)
        return SeasonalProfile(_norm(v), txt, srcs, conf)
    return build_profile(okved_code, city_id, own)


def describe_months(months: list[int]) -> str:
    return ", ".join(MONTH_NAMES[m - 1] for m in months)


