"""Макроконтекст для бизнеса: сценарии курсов / ставки / Brent и прогноз ИПЦ и ФОТ региона из DuckDB (этап 3).

Сценарии: «низкий», «базовый», «высокий» (как в /api/macro/scenarios). Пути – 12 ближайших прогнозных месяцев.
ИПЦ региона (cpi_mom_region, mean_all): P10 / P50 / P90 прогноза -> низкий / базовый / высокий накопленный рост цен.
ФОТ региона (wage_bill_ndfl_region, НДФЛ как прокси): рост г/г по P10 / P50 / P90 за 12 мес.
Если чего-то нет, поле остаётся пустым, а в notes объяснено, чего не хватает: расчёты тогда пропускают этот фактор."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np

log = logging.getLogger("business.macro")
SCN = ("низкий", "базовый", "высокий")
H = 12


@dataclass
class Factor:
    name: str
    unit: str
    current: float
    paths: dict[str, np.ndarray]           # сценарий -> уровень по месяцам 1..12
    last_date: str | None = None


@dataclass
class MacroCtx:
    fx: dict[str, Factor] = field(default_factory=dict)             # USD / CNY / EUR
    key_rate: Factor | None = None
    brent: Factor | None = None
    cpi_cum: dict[str, np.ndarray] | None = None                    # накопленный рост цен (доля) по месяцам
    cpi_mom_p50: np.ndarray | None = None                           # % к пред. месяцу (ИПЦ − 100), базовый
    wage_yoy: dict[str, float] | None = None
    wage_source: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def available(self) -> bool:
        return bool(self.fx or self.key_rate or self.brent or self.cpi_cum)


def _factor(sc: dict, name: str, unit: str) -> Factor | None:
    cur = sc.get("last_value")
    paths = {}
    for s in SCN:
        pts = (sc.get("scenarios", {}).get(s) or {}).get("points") or []
        vals = [p["value"] for p in pts if p.get("value") is not None][:H]
        if len(vals) < 3:
            return None
        if len(vals) < H:
            vals += [vals[-1]] * (H - len(vals))
        paths[s] = np.asarray(vals, float)
    if cur is None:
        return None
    return Factor(name, unit, float(cur), paths, sc.get("last_date"))


def load_ctx(region_code: str | None) -> MacroCtx:
    ctx = MacroCtx()
    try:
        from engine.macro import panel as P
        from engine.macro import serve
        con = P.connect(retries=4)
    except Exception as e:      # noqa: BLE001
        ctx.notes.append("Макропрогнозы недоступны (нет базы DuckDB) – влияние курсов, ставки и инфляции не рассчитано.")
        log.warning("macro_ctx_unavailable  %s", e)
        return ctx
    try:
        for key, tid, name, unit in (("USD", "usd", "Курс доллара", "₽ за $"), ("CNY", "cny", "Курс юаня", "₽ за ¥"),
                                     ("EUR", "eur", "Курс евро", "₽ за €")):
            try:
                f = _factor(serve.scenarios(tid, con=con), name, unit)
                if f:
                    ctx.fx[key] = f
            except Exception as e:      # noqa: BLE001
                log.info("macro_ctx_skip  %s: %s", tid, e)
        for attr, tid, name, unit in (("key_rate", "key_rate", "Ключевая ставка", "% годовых"), ("brent", "brent", "Нефть Brent", "$ за барр.")):
            try:
                setattr(ctx, attr, _factor(serve.scenarios(tid, con=con), name, unit))
            except Exception as e:      # noqa: BLE001
                log.info("macro_ctx_skip  %s: %s", tid, e)
        if region_code:
            _load_region(ctx, con, serve, region_code)
        else:
            ctx.notes.append("Не указан город – инфляция и зарплаты региона не учтены.")
    finally:
        con.close()
    if not ctx.fx:
        ctx.notes.append("Сценарии курсов не найдены.")
    return ctx


def _load_region(ctx: MacroCtx, con, serve, region: str) -> None:
    try:
        df = con.execute("select period, p10, p50, p90 from forecasts where target_id = 'cpi_mom_region' and entity = ? "
                         "and model = 'mean_all' order by period limit 12", [region]).df()
    except Exception as e:      # noqa: BLE001
        df = None
        log.info("cpi_region_missing  %s", e)
    if df is not None and len(df) >= 3:
        def cum(col):
            v = (df[col].to_numpy(float) - 100.0) / 100.0
            v = np.concatenate([v, np.repeat(v[-1], H - len(v))]) if len(v) < H else v[:H]
            return np.cumprod(1.0 + v) - 1.0
        ctx.cpi_cum = {"низкий": cum("p10"), "базовый": cum("p50"), "высокий": cum("p90")}
        mom = (df["p50"].to_numpy(float) - 100.0)
        ctx.cpi_mom_p50 = np.concatenate([mom, np.repeat(mom[-1], H - len(mom))]) if len(mom) < H else mom[:H]
    else:
        ctx.notes.append("Прогноза ИПЦ для региона нет – рост аренды и прочих затрат не рассчитан.")
    try:
        f = serve.forecast("wage_bill_ndfl_region", region, con=con)
        hist = {p["period"]: p["value"] for p in f["history"] if p["value"] is not None}
        fc = [p for p in f["forecast"] if p["horizon"] <= H]
        yoy: dict[str, float] = {}
        for name, col in (("низкий", "p10"), ("базовый", "p50"), ("высокий", "p90")):
            num = den = 0.0
            for p in fc:
                y, m, _d = p["period"].split("-")
                prev = hist.get(f"{int(y) - 1}-{m}-01")
                if prev and p[col] is not None:
                    num += p[col]
                    den += prev
            if den > 0:
                yoy[name] = float(np.clip(num / den - 1.0, -0.3, 0.6))
        if len(yoy) == 3:
            ctx.wage_yoy = yoy
            ctx.wage_source = "рост НДФЛ региона (прокси ФОТ) г/г по прогнозу CiVion"
    except Exception as e:      # noqa: BLE001
        log.info("wage_region_missing  %s", e)
    if ctx.wage_yoy is None and ctx.cpi_cum is not None:
        ctx.wage_yoy = {s: float(ctx.cpi_cum[s][-1]) for s in SCN}
        ctx.wage_source = "прогноз зарплат региона недоступен – рост ФОТ принят равным росту цен (ИПЦ)"
        ctx.notes.append(ctx.wage_source + ".")
