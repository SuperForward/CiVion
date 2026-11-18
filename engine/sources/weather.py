"""Open-Meteo (архив погоды): дневные данные по 13 городам из configs/cities.yaml -> помесячные ряды.

Ряды (по городу): weather.temp_mean.<город> – средняя температура воздуха за месяц, °C;
weather.precip.<город> – сумма осадков за месяц, мм. Берутся только полные месяцы: неполный текущий месяц
дал бы заниженные осадки. Архив отстаёт от сегодняшнего дня на несколько дней (lag_days).
Данные Open-Meteo (CC BY 4.0, источники – национальные метеослужбы и реанализ ERA5): нужна ссылка на источник.
"""

from __future__ import annotations

import json
from datetime import timedelta

import pandas as pd

from engine.config import load_config
from engine.sources.base import Context, FetchResult, Source

LICENSE = "Open-Meteo, CC BY 4.0 (open-meteo.com); не для коммерческого API-ресурса, ссылка на источник обязательна"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
LAG_DAYS = 6          # архив отстаёт от сегодняшнего дня на ~5 дней


def _stable(raw: bytes) -> bytes:
    """Без generationtime_ms (время генерации ответа): иначе файл меняется при каждом запросе."""
    js = json.loads(raw)
    js.pop("generationtime_ms", None)
    return json.dumps(js, ensure_ascii=False, sort_keys=True).encode()


def load_cities() -> list[dict]:
    return load_config("cities")["cities"]


class WeatherSource(Source):
    name = "weather"

    def fetch(self, ctx: Context) -> FetchResult:
        res = FetchResult()
        end = ctx.today - timedelta(days=LAG_DAYS)
        url = ctx.params.get("archive_url", ARCHIVE_URL)
        for c in load_cities():
            ctx.download(res, f"{c['code']}.json", url, params={
                "latitude": c["lat"], "longitude": c["lon"], "start_date": f"{ctx.params.get('start_year', 2019)}-01-01",
                "end_date": end.isoformat(), "daily": "temperature_2m_mean,precipitation_sum", "timezone": "auto"},
                check=lambda b: None if b'"daily"' in b else "в ответе нет daily", transform=_stable)
        return res.require_some("Open-Meteo")

    def parse(self, ctx: Context) -> pd.DataFrame:
        self._meta.clear()
        rows: list[tuple] = []
        for c in load_cities():
            f = ctx.raw_dir / f"{c['code']}.json"
            if not f.exists():
                continue
            d = pd.DataFrame(json.loads(f.read_text(encoding="utf-8"))["daily"]).rename(columns={"time": "day"})
            d["day"] = pd.to_datetime(d["day"])
            d["month"] = d["day"].dt.to_period("M").dt.to_timestamp()
            g = d.groupby("month").agg(t=("temperature_2m_mean", "mean"), p=("precipitation_sum", "sum"),
                                       n=("day", "size"), nt=("temperature_2m_mean", "count"))
            g = g[(g["n"] == g.index.days_in_month) & (g["nt"] == g["n"])]      # только полные месяцы без пропусков
            for sid, col, name, unit in ((f"weather.temp_mean.{c['code']}", "t", "Средняя температура воздуха", "°C"),
                                         (f"weather.precip.{c['code']}", "p", "Осадки за месяц", "мм")):
                rows += [(sid, m, v) for m, v in g[col].items()]
                self.add_meta(sid, name=f"{name}, {c['name']}", unit=unit, freq="M", geo_level="city", geo_code=c["code"],
                              source_url=ARCHIVE_URL, license=LICENSE)
        return self.frame(rows)
