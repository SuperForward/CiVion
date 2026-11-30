"""Слой фактов: всё, что модули CiVion знают о бизнесе, в одном плоском словаре с точечными ключами (season.trough_in_days).

У каждого факта есть источник и подпись для показа пользователю («почему мы это советуем»). Раздел, который не удалось
построить (нет данных или модуль недоступен), просто отсутствует: правила, которым он нужен, не сработают, а
data.sections_failed называет такие разделы. Построение ничего не пишет в базу.

Разделы: now, biz, rev, margin, cost, prof, macro, sens, cash, tax, niche, season, price, events, data, support.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy.orm import Session

from db.models import Business, BusinessProfile

log = logging.getLogger("advice.facts")

PEAK_MIN = 1.15          # месяц с коэффициентом сезона от этого значения считается пиком
TROUGH_MAX = 0.90        # и до этого – провалом
SEASON_HORIZON = 6       # смотрим на месяцы от текущего до +6
PRIORITY_SECTIONS = {"C", "H", "I", "J", "M"}      # приоритетные отрасли программ льготного кредитования (корпорация МСП)
MONTHS_RU = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"]

SRC_PROFILE = "Анкета бизнеса"
SRC_DATA = "Загруженные данные"
SRC_FORECAST = "Прогноз выручки CiVion"
SRC_SENS = "Чувствительность маржи к факторам"
SRC_CASH = "Денежный поток (симуляция Монте-Карло)"
SRC_TAX = "Налоговый калькулятор CiVion"
SRC_NICHE = "Индексы ниши"
SRC_SEASON = "Сезонность ниши и вашей истории"
SRC_EVENTS = "Лента событий"
SRC_CAL = "Календарь"
SRC_SUPPORT = "Справочник мер поддержки"


@dataclass
class Facts:
    values: dict[str, Any] = field(default_factory=dict)
    meta: dict[str, dict] = field(default_factory=dict)
    today: date = field(default_factory=date.today)

    def put(self, key: str, value: Any, source: str, label: str | None = None, unit: str = "") -> None:
        if value is None:
            return
        if isinstance(value, (np.floating, np.integer)):
            value = value.item()
        if isinstance(value, float) and not np.isfinite(value):
            return
        self.values[key] = value
        self.meta[key] = {"source": source, "label": label or key, "unit": unit}

    def get(self, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    def to_env(self):
        from engine.advice.expr import Ns
        return Ns(self.values)


def display(value: Any, unit: str = "") -> str:
    """Короткое представление факта для людей."""
    if value is None:
        return "нет данных"
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, date):
        return f"{value:%d.%m.%Y}"
    if isinstance(value, (int, float)):
        if unit == "₽":
            return f"{value:,.0f} ₽".replace(",", " ")
        if unit == "%":
            return f"{value:.1f}%".replace(".0%", "%")
        if unit == "доля":
            return f"{value * 100:.0f}%"
        if unit == "дн.":
            return f"{value:.0f} дн."
        if unit == "мес.":
            return f"{value:.1f} мес.".replace(".0 ", " ")
        if unit == "п. п.":
            return f"{value:+.1f} п. п."
        return f"{value:,.2f}".rstrip("0").rstrip(".").replace(",", " ")
    if isinstance(value, list):
        return ", ".join(str(x) for x in value)
    return str(value)


def _first_of_month(today: date, off: int) -> date:
    m = today.month - 1 + off
    return date(today.year + m // 12, m % 12 + 1, 1)


# ---------------------------------------------------------------- чистые расчёты (без базы, проверяются тестами)

def season_calc(factors: list[float], today: date, avg_month: float | None) -> dict:
    """Ближайший пик и провал за SEASON_HORIZON месяцев по 12 коэффициентам сезона (индекс 0 – январь, среднее 1)."""
    out: dict[str, Any] = {}
    if len(factors) != 12:
        return out
    f_now = factors[today.month - 1]
    f_next = factors[today.month % 12]
    out["factor_now"] = f_now
    out["in_peak_now"] = f_now >= PEAK_MIN
    out["in_trough_now"] = f_now <= TROUGH_MAX
    if f_now >= PEAK_MIN:
        out["phase"] = "peak"
    elif f_now <= TROUGH_MAX:
        out["phase"] = "trough"
    else:
        out["phase"] = "rising" if f_next > f_now + 0.05 else "falling" if f_next < f_now - 0.05 else "flat"
    window = [(off, factors[(today.month - 1 + off) % 12]) for off in range(SEASON_HORIZON + 1)]
    for name, hit in (("peak", lambda x: x >= PEAK_MIN), ("trough", lambda x: x <= TROUGH_MAX)):
        cand = [(off, f) for off, f in window if hit(f)]
        if not cand:
            continue
        top = max(cand, key=lambda t: t[1]) if name == "peak" else min(cand, key=lambda t: t[1])
        # непрерывный участок вокруг экстремума, не раньше текущего месяца
        start = top[0]
        while start - 1 >= 0 and hit(factors[(today.month - 1 + start - 1) % 12]):
            start -= 1
        end = top[0]
        while end + 1 <= 11 and hit(factors[(today.month - 1 + end + 1) % 12]):
            end += 1
        months = [(today.month - 1 + o) % 12 + 1 for o in range(start, end + 1)]
        dev = [factors[m - 1] - 1.0 for m in months]
        d0 = today.replace(day=1) if start == 0 else _first_of_month(today, start)
        out[f"{name}_month"] = months[0]
        out[f"{name}_months"] = months
        out[f"{name}_date"] = d0
        out[f"{name}_in_days"] = max(0, (d0 - today).days)
        out[f"{name}_len"] = len(months)
        out[f"{name}_factor"] = factors[(today.month - 1 + top[0]) % 12]
        if name == "peak":
            out["peak_depth_pct"] = (out["peak_factor"] - 1) * 100
            if avg_month:
                out["peak_extra_rub"] = avg_month * sum(dev)
        else:
            out["trough_depth_pct"] = (1 - out["trough_factor"]) * 100
            if avg_month:
                out["trough_gap_rub"] = avg_month * -sum(dev)
    return out


def price_suggest(cost_growth_pct: float | None, out_growth_pct: float | None, cost_ratio: float | None) -> float | None:
    """Сколько процентов цены нужно, чтобы удержать маржу при росте затрат, но не больше роста цен в категории:
    рост затрат × доля затрат в выручке, ограничено ростом цен категории; не меньше 1% и не больше 10%."""
    if cost_growth_pct is None or cost_ratio is None:
        return None
    need = cost_growth_pct * cost_ratio
    if out_growth_pct is not None:
        need = min(need, max(out_growth_pct, 1.0))
    return round(float(min(10.0, max(1.0, need))), 1)


# ---------------------------------------------------------------- разделы

def _sec_now(F: Facts) -> None:
    t = F.today
    F.put("now.date", t, SRC_CAL, "Сегодня")
    F.put("now.year", t.year, SRC_CAL)
    F.put("now.month", t.month, SRC_CAL, "Месяц")
    F.put("now.quarter", (t.month - 1) // 3 + 1, SRC_CAL)
    F.put("now.days_to_year_end", (date(t.year, 12, 31) - t).days, SRC_CAL, "Дней до конца года", "дн.")


def _sec_biz(F: Facts, biz: Business) -> None:
    from engine.niches import okved
    s = SRC_PROFILE
    F.put("biz.id", biz.id, s)
    F.put("biz.name", biz.name, s, "Название")
    F.put("biz.okved", biz.okved_main, s, "Основной ОКВЭД")
    F.put("biz.city", biz.city_id, s)
    F.put("biz.region_code", biz.region_code, s, "Регион (код)")
    F.put("biz.legal_form", biz.legal_form, s, "Форма")
    F.put("biz.tax_regime", biz.tax_regime, s, "Налоговый режим")
    F.put("biz.employees", biz.employees, s, "Сотрудников")
    if biz.okved_main:
        try:
            niche = okved.niche_of(biz.okved_main)
            F.put("biz.niche", niche, s, "Ниша (ОКВЭД)")
            F.put("biz.niche_name", okved.name(niche), s, "Ниша")
            sec = okved.section_of(biz.okved_main)
            F.put("biz.okved_section", sec, s, "Раздел ОКВЭД")
            F.put("biz.is_priority_sector", sec in PRIORITY_SECTIONS if sec else False, s, "Приоритетная отрасль программ льготного кредитования")
            F.put("biz.is_retail", biz.okved_main.startswith("47"), s, "Розничная торговля")
        except Exception as e:      # noqa: BLE001
            log.warning("facts_okved  %s", e)
    try:
        from api.businesses import cities
        c = cities().get(biz.city_id or "")
        if c:
            F.put("biz.city_name", c["name"], s, "Город")
    except Exception:       # noqa: BLE001
        pass


def _sec_rev(F: Facts, data, fcs: dict) -> None:
    rev = data.revenue
    if rev is None:
        return
    F.put("rev.history_months", len(rev), SRC_DATA, "Месяцев истории продаж", "мес.")
    F.put("rev.last_month", data.last_month, SRC_DATA, "Последний месяц данных")
    F.put("rev.avg3", float(rev.iloc[-3:].mean()), SRC_DATA, "Выручка в месяц (последние 3 мес.)", "₽")
    if len(rev) >= 12:
        F.put("rev.last12", float(rev.iloc[-12:].sum()), SRC_DATA, "Выручка за последние 12 мес.", "₽")
    if "revenue" not in fcs:
        return
    pts = fcs["revenue"]["points"]
    F.put("rev.method", fcs["revenue"].get("method"), SRC_FORECAST, "Метод прогноза")
    for h in (1, 3, 12):
        for q in ("p10", "p50", "p90"):
            F.put(f"rev.m{h}_{q}", float(sum(p[q] for p in pts[:h])), SRC_FORECAST, f"Выручка за {h} мес., {q.upper()}", "₽")
    if F.get("rev.last12") and F.get("rev.m12_p50"):
        g = (F.get("rev.m12_p50") / F.get("rev.last12") - 1) * 100
        F.put("rev.trend_pct", g, SRC_FORECAST, "Прогноз 12 мес. к последним 12 мес.", "%")
        F.put("rev.trend", "растёт" if g > 3 else "падает" if g < -3 else "стабильна", SRC_FORECAST, "Тренд выручки")
    if F.get("rev.m12_p50"):
        F.put("rev.spread12_pct", (F.get("rev.m12_p90") - F.get("rev.m12_p10")) / F.get("rev.m12_p50") * 100, SRC_FORECAST,
              "Разброс прогноза P10–P90", "%")
        F.put("rev.avg_month", F.get("rev.m12_p50") / 12, SRC_FORECAST, "Ожидаемая выручка в месяц (P50)", "₽")


def _sec_margin(F: Facts, data) -> None:
    if data.revenue is None or data.purchases is None:
        return
    both = pd.concat([data.revenue.rename("r"), data.purchases.rename("p")], axis=1, join="inner").dropna()
    if len(both) < 3:
        return
    last = both.iloc[-6:]
    F.put("margin.gross_pct", float((last["r"].sum() - last["p"].sum()) / last["r"].sum() * 100), SRC_DATA, "Валовая маржа (последние 6 мес.)", "%")
    F.put("margin.purchases_to_revenue", float(last["p"].sum() / last["r"].sum()), SRC_DATA, "Закупки в выручке", "доля")
    prev = both.iloc[-12:-6]
    if len(prev) >= 3 and prev["r"].sum() > 0:
        pp = (prev["r"].sum() - prev["p"].sum()) / prev["r"].sum() * 100
        F.put("margin.drop_pp", float(pp - F.get("margin.gross_pct")), SRC_DATA, "Падение валовой маржи к предыдущим 6 мес.", "п. п.")


def _sec_cost_prof(F: Facts, db: Session, biz: Business, data, fcs: dict) -> None:
    from engine.business import service as bs
    prof: BusinessProfile | None = db.get(BusinessProfile, biz.id)
    if prof is not None:
        s = SRC_PROFILE
        F.put("prof.import_share", float(prof.import_share) if prof.import_share is not None else None, s, "Доля импорта в закупках", "доля")
        for c in ("usd", "cny", "eur", "rub"):
            v = (prof.purchase_ccy or {}).get(c.upper())
            F.put(f"prof.ccy_{c}", float(v) if v is not None else None, s, f"Доля закупок в {c.upper()}", "доля")
        F.put("prof.comp_import_share", float(prof.competitors_import_share) if prof.competitors_import_share is not None else None, s,
              "Доля импорта у конкурентов", "доля")
        cr = prof.credit or {}
        if float(cr.get("amount") or 0) > 0:
            amt = float(cr["amount"])
            rate = float(cr.get("rate") or 0)
            F.put("prof.credit_amount", amt, s, "Сумма кредита", "₽")
            F.put("prof.credit_rate_pct", rate * 100 if rate < 1 else rate, s, "Ставка кредита", "%")
            F.put("prof.credit_floating", bool(cr.get("floating")), s, "Плавающая ставка")
            F.put("prof.credit_interest_year", amt * (rate if rate < 1 else rate / 100), s, "Проценты по кредиту в год", "₽")
        F.put("prof.cash_balance", float(prof.cash_balance) if prof.cash_balance is not None else None, s, "Остаток денег на счёте", "₽")
        F.put("prof.avg_check", float(prof.avg_check) if prof.avg_check is not None else None, s, "Средний чек", "₽")
    if data.revenue is not None and len(data.revenue) >= 3:
        rev_ref = (F.get("rev.avg_month") or F.get("rev.avg3") or 0.0)
        base, shares, src, _ = bs._cost_structure(biz, prof, data, float(rev_ref))
        F.put("cost.base_month", base, src, "Затраты в месяц без налогов и процентов", "₽")
        for k in bs.SHARE_KEYS:
            F.put(f"cost.sh_{k}", float(shares.get(k, 0.0)), src, f"Доля статьи «{k}» в затратах", "доля")
            F.put(f"cost.year_{k}", float(shares.get(k, 0.0)) * base * 12, src, f"Статья «{k}» за год", "₽")
        if rev_ref:
            F.put("cost.ratio", base / rev_ref, src, "Затраты в выручке", "доля")


def _sec_sens(F: Facts, db: Session, biz: Business) -> None:
    from engine.business import service as bs
    sens = bs.get_sensitivity(db, biz)
    if sens.get("available") is False or "factors" not in sens:
        return
    s = SRC_SENS
    scn = {"low": "низкий", "base": "базовый", "high": "высокий"}
    cur = sens.get("current") or {}
    F.put("macro.key_rate", cur.get("key_rate"), "Банк России, прогноз CiVion", "Ключевая ставка", "%")
    for c in ("usd", "eur", "cny"):
        F.put(f"macro.{c}", cur.get(c), "Банк России, прогноз CiVion", f"Курс {c.upper()}", "₽")
    fx_tot = {k: {h: 0.0 for h in ("3", "12")} for k in scn}
    for f in sens["factors"]:
        if not f.get("available"):
            continue
        fid = f["id"]
        for h in ("3", "12"):
            for k, name in scn.items():
                v = f["effects"][h].get(name)
                if v is not None:
                    F.put(f"sens.{fid}.{k}{h}", float(v), s, f"{f['name']}: сценарий «{name}», {h} мес.", "₽")
                    if fid in ("usd", "cny", "eur"):
                        fx_tot[k][h] += float(v)
        drv = f.get("driver") or {}
        if fid in ("usd", "cny", "eur") and f.get("current"):
            for k, name in scn.items():
                if drv.get(name):
                    F.put(f"macro.{fid}_growth_{k}", (drv[name] / f["current"] - 1) * 100, s, f"Курс {fid.upper()} через 12 мес., {name} сценарий", "%")
        if fid == "key_rate" and f.get("current") is not None:
            for k, name in scn.items():
                if drv.get(name) is not None:
                    F.put(f"macro.key_rate_delta_{k}", drv[name] - f["current"], s, f"Ставка через 12 мес. к текущей, {name} сценарий", "п. п.")
    for k in scn:
        for h in ("3", "12"):
            F.put(f"sens.fx.{k}{h}", fx_tot[k][h], s, f"Валюты суммарно: сценарий «{scn[k]}», {h} мес.", "₽")
    # средневзвешенный рост валюты закупок
    mix = {c: F.get(f"prof.ccy_{c}") for c in ("usd", "cny", "eur")}
    tot = sum(v for v in mix.values() if v)
    for k in scn:
        if tot:
            g = sum((F.get(f"macro.{c}_growth_{k}") or 0.0) * (v or 0.0) for c, v in mix.items()) / tot
            F.put(f"macro.fx_growth_{k}", g, s, f"Рост валют закупок за 12 мес., {scn[k]} сценарий", "%")
    comp = sens.get("competitive") or {}
    if comp.get("available"):
        for h in ("3", "12"):
            for k, name in scn.items():
                v = (comp["effects"][h] or {}).get(name)
                if v is not None:
                    F.put(f"sens.comp.{k}{h}", float(v), s, f"Окно для повышения цены: «{name}», {h} мес.", "₽")
        F.put("sens.comp.label", comp.get("label"), s, "Ценовая позиция против конкурентов")
        F.put("sens.comp.gap_import_share", comp.get("gap_import_share"), s, "Разрыв по доле импорта: конкуренты минус вы", "доля")
    net = sens.get("net_effect") or {}
    for h in ("3", "12"):
        for k, name in scn.items():
            v = (net.get(h) or {}).get(name)
            if v is not None:
                F.put(f"sens.net.{k}{h}", float(v), s, f"Суммарный эффект факторов: «{name}», {h} мес.", "₽")


def _sec_cash(F: Facts, db: Session, biz: Business) -> None:
    from engine.business import service as bs
    cash = bs.get_cashflow(db, biz)
    if not cash.get("available"):
        return
    s = SRC_CASH
    F.put("cash.available", True, s)
    for h in ("3", "6", "12"):
        F.put(f"cash.prob_gap{h}", float((cash.get("prob_gap") or {}).get(h, 0.0)), s, f"Вероятность кассового разрыва за {h} мес.", "доля")
    for key, name in (("first_negative_p10", "Месяц, когда деньги закончатся при неудачном развитии (P10)"),
                      ("first_negative_median", "Месяц, когда деньги закончатся в базовом развитии")):
        v = cash.get(key)
        if v:
            d = date.fromisoformat(v)
            F.put(f"cash.{key}", d, s, name)
            F.put(f"cash.{key}_in_months", (d.year - F.today.year) * 12 + d.month - F.today.month, s, name + " (через сколько месяцев)", "мес.")
    F.put("cash.shortfall_p10", float(cash.get("shortfall_p10") or 0.0), s, "Нехватка денег при неудачном развитии (P10)", "₽")
    F.put("cash.worst_p10_balance", cash.get("worst_p10_balance"), s, "Минимум остатка при неудачном развитии (P10)", "₽")
    F.put("cash.balance", cash.get("balance_start"), s, "Остаток денег на начало", "₽")
    a = cash.get("assumptions") or {}
    fixed = sum((a.get("fixed_costs_month") or {}).values())
    outflow = fixed + (a.get("variable_cost_ratio") or 0.0) * (a.get("revenue_p50_month") or 0.0)
    F.put("cash.fixed_month", fixed, s, "Постоянные расходы в месяц", "₽")
    F.put("cash.outflow_month", outflow, s, "Все расходы в месяц", "₽")
    if cash.get("balance_start") is not None and fixed > 0:
        F.put("cash.months_cover", float(cash["balance_start"]) / fixed, s, "Запас денег в месяцах постоянных расходов", "мес.")
        if cash.get("worst_p10_balance") is not None:
            F.put("cash.buffer_p10_months", float(cash["worst_p10_balance"]) / fixed, s,
                  "Минимальный остаток при неудачном развитии (P10) в месяцах постоянных расходов", "мес.")


def _sec_tax(F: Facts, db: Session, biz: Business) -> None:
    from engine.tax import service as ts
    t = ts.get_taxes(db, biz)
    s = SRC_TAX
    if not t.get("available"):
        return
    F.put("tax.revenue", t["inputs"].get("revenue"), s, "Годовая выручка для налогового расчёта", "₽")
    d = t.get("decision") or {}
    cur = (d.get("current") or {})
    F.put("tax.current_total", cur.get("total"), s, "Налоговая нагрузка сейчас, в год", "₽")
    if d.get("signal"):
        alt = d["alternative"]
        F.put("tax.switch", True, s)
        F.put("tax.switch_rule_id", d.get("rule_id"), s)
        F.put("tax.alt_id", alt["id"].replace("|", " · "), s, "Выгоднее режим")
        F.put("tax.alt_total", alt["total"], s, "Нагрузка при другом режиме, в год", "₽")
        F.put("tax.saving", d["saving"], s, "Экономия при смене режима, в год", "₽")
        F.put("tax.saving_share", d["saving_share"], s, "Экономия, доля нагрузки", "доля")
        dl = (d.get("plan") or {}).get("deadline")
        if dl:
            F.put("tax.deadline", date.fromisoformat(dl), s, "Срок уведомления")
        F.put("tax.switch_steps", " ".join((d.get("plan") or {}).get("steps") or []), s, "Что сделать для перехода")
    for th in t.get("thresholds") or []:
        if th.get("already") or th.get("months_from_now") is None or not th.get("crossing_month"):
            continue
        key = "vat" if th["id"] == "vat_exempt" else "limit"
        if key == "limit" and th["id"] == "vat_rate_up":
            continue
        if F.get(f"tax.{key}_months") is not None and th["months_from_now"] >= F.get(f"tax.{key}_months"):
            continue
        F.put(f"tax.{key}_months", th["months_from_now"], s, f"{th['title']}: через сколько месяцев превысим", "мес.")
        F.put(f"tax.{key}_crossing", date.fromisoformat(th["crossing_month"]), s, f"{th['title']}: месяц превышения")
        F.put(f"tax.{key}_threshold", th["threshold"], s, th["title"], "₽")
        F.put(f"tax.{key}_title", th["title"], s)
    cal = [e for e in (t.get("calendar") or []) if e.get("kind") in ("payment", "tax", "advance", "payroll") or True]
    if cal:
        e0 = cal[0]
        dd = date.fromisoformat(e0["date"])
        F.put("tax.next_due_date", dd, s, "Ближайший налоговый срок")
        F.put("tax.next_due_in_days", (dd - F.today).days, s, "До ближайшего налогового срока", "дн.")
        F.put("tax.next_due_title", e0["title"], s, "Ближайший налоговый срок: что")


def _events_cfg_for(niche: str) -> list[dict]:
    from engine.niches import season
    cfg = season._events_cfg()
    keys = [k for k in cfg["niches"] if niche.startswith(k)]
    if not keys:
        return []
    key = max(keys, key=len)
    return [{"name": cfg["events"][r["event"]]["name"], "months": [int(m) for m in cfg["events"][r["event"]]["months"]],
             "uplift": r["uplift"]} for r in cfg["niches"][key]["rules"]]


def _sec_niche_season(F: Facts, biz: Business, data, fcs: dict) -> None:
    from engine.niches import adjacency, competition, indices, season
    niche = F.get("biz.niche")
    city = biz.city_id
    s = SRC_NICHE
    factors, src, conf = None, None, None
    if "revenue" in fcs and (fcs["revenue"].get("seasonality") or {}).get("factors"):
        sd = fcs["revenue"]["seasonality"]
        factors, src, conf = sd["factors"], sd.get("source"), sd.get("confidence")
    elif niche:
        try:
            prof = season.profile(niche, city, data.revenue if data is not None else None)
            if not prof.is_flat:
                factors, src, conf = [float(x) for x in prof.factors], prof.source, prof.confidence
        except Exception as e:      # noqa: BLE001
            log.warning("facts_season  %s", e)
    if factors:
        sc = season_calc(list(factors), F.today, F.get("rev.avg_month") or F.get("rev.avg3"))
        for k, v in sc.items():
            if k.endswith("_months"):
                v = [MONTHS_RU[m - 1] for m in v]
            unit = {"peak_in_days": "дн.", "trough_in_days": "дн.", "trough_depth_pct": "%", "peak_depth_pct": "%",
                    "peak_extra_rub": "₽", "trough_gap_rub": "₽"}.get(k, "")
            F.put(f"season.{k}", v, SRC_SEASON, f"Сезонность: {k}", unit)
        F.put("season.source", src, SRC_SEASON, "Источники сезонности")
        F.put("season.confidence", conf, SRC_SEASON, "Уверенность в сезонности")
        if "peak_months" in sc and niche:
            names = [e["name"] for e in _events_cfg_for(niche) if e["uplift"] > 0 and any(m in sc["peak_months"] for m in e["months"])]
            if names:
                F.put("season.peak_event", ", ".join(names), SRC_SEASON, "Что даёт пик")
    if not niche or not city:
        return
    try:
        idx = indices.get(niche, city)
    except Exception as e:      # noqa: BLE001
        log.warning("facts_indices  %s", e)
        idx = {}
    for k in ("demand", "margin_pressure", "competition", "pricing_window", "season_phase"):
        if k in idx:
            F.put(f"niche.{k}", idx[k]["value"], s, f"Индекс ниши: {k}", "")
    try:
        c = competition.get(niche, city)
        if c:
            F.put("niche.competition_n", c["count"], s, "МСП в нише региона")
            F.put("niche.competition_pct", c["percentile"], s, "Плотность конкурентов, перцентиль")
            if c.get("yoy") is not None:
                F.put("niche.competition_yoy_pct", c["yoy"] * 100, s, "Рост числа МСП ниши за год", "%")
    except Exception as e:      # noqa: BLE001
        log.warning("facts_competition  %s", e)
    try:
        adj = adjacency.adjacent(niche)
        best = None
        grow = 0
        for a in adj:
            ai = indices.get(a["okved"], city)
            dm = ai.get("demand", {}).get("value")
            a["demand"] = dm
            if dm is not None and dm >= 55:
                grow += 1
            sc_ = a["score"] * 0.5 + (dm or 50) / 100 * 0.5
            if a["score"] >= 0.4 and (best is None or sc_ > best[0]):
                best = (sc_, a)
        F.put("niche.adj_n_growing", grow, s, "Смежных ниш со спросом выше среднего")
        if best:
            a = best[1]
            F.put("niche.adj_best_okved", a["okved"], s, "Смежная ниша")
            F.put("niche.adj_best_name", a["name"], s, "Смежная ниша")
            F.put("niche.adj_best_score", a["score"], s, "Близость смежной ниши (0–1)")
            F.put("niche.adj_best_demand", a["demand"], s, "Индекс спроса смежной ниши")
            F.put("niche.adj_best_reason", a["reason"], s, "Почему ниша смежная")
            ex = adjacency.examples().get(a["okved"], [])
            F.put("niche.adj_best_ideas", "; ".join(ex[:3]) if ex else a["name"], s, "Что можно предложить")
        names = [a["name"] for a in adj[:3]]
        if names:
            F.put("niche.adj_names", "; ".join(names), s, "Ближайшие смежные ниши")
    except Exception as e:      # noqa: BLE001
        log.warning("facts_adjacent  %s", e)


def _sec_price(F: Facts, biz: Business) -> None:
    import json

    from engine.niches import okved, store
    niche, city = F.get("biz.niche"), biz.city_id
    if not niche or not city:
        return
    s = SRC_NICHE
    try:
        d = store.read("select index_id, details from niche_index where okved = ? and city_id = ? and index_id in "
                       "('margin_pressure', 'pricing_window')", [okved.niche_of(niche), city])
        det = {r.index_id: (json.loads(r.details) if r.details else {}) for r in d.itertuples()}
        mdet, pdet = det.get("margin_pressure") or {}, det.get("pricing_window") or {}
        if mdet.get("cost_growth") is not None:
            F.put("price.cost_growth_pct", mdet["cost_growth"] * 100, s, "Рост затрат ниши за 12 мес.", "%")
            F.put("price.out_growth_pct", mdet["output_growth"] * 100, s, "Рост цен продажи в категории за 12 мес.", "%")
        if pdet.get("total_growth") is not None:
            F.put("price.total_infl_pct", pdet["total_growth"] * 100, s, "Общий рост цен за 12 мес.", "%")
    except Exception as e:      # noqa: BLE001
        log.info("facts_price_details  %s", e)
    sug = price_suggest(F.get("price.cost_growth_pct"), F.get("price.out_growth_pct"), F.get("cost.ratio"))
    if sug is not None:
        F.put("price.suggest_pct", sug, s, "Ориентир повышения цены", "%")
        gm = F.get("margin.gross_pct")
        if gm is not None and gm > 0:
            # цена +p% при валовой марже m% окупается, пока объём не упал больше p / (m + p): точка безубыточности по объёму
            F.put("price.breakeven_loss_pct", round(sug / (gm + sug) * 100, 1), SRC_DATA,
                  "Допустимая потеря объёма продаж при повышении цены (безубыточность)", "%")
        if F.get("rev.m12_p50"):
            F.put("price.suggest_effect_mid", F.get("rev.m12_p50") * sug / 100 * 0.6, s,
                  "Выручка от повышения цены (при потере части покупателей)", "₽")


def _sec_events(F: Facts, db: Session, biz: Business) -> None:
    from engine.events import service as es
    res = es.feed(db, biz.id, sort="relevance", limit=50, days=14)
    items = res["items"]
    s = SRC_EVENTS
    F.put("events.n14", len(items), s, "Значимых событий за 14 дней")
    neg = sum(i["impact"]["amount_rub"] for i in items if (i.get("impact") or {}).get("amount_rub") and i["impact"]["amount_rub"] < 0)
    pos = sum(i["impact"]["amount_rub"] for i in items if (i.get("impact") or {}).get("amount_rub") and i["impact"]["amount_rub"] > 0)
    F.put("events.neg_amount", neg, s, "Оценка отрицательного влияния событий за 14 дней", "₽")
    F.put("events.pos_amount", pos, s, "Оценка положительного влияния событий за 14 дней", "₽")
    for k in ("tax_law", "sme_support", "fx", "key_rate", "labor", "tariffs", "import_sanctions"):
        F.put(f"events.{k}_n", sum(1 for i in items if i["kind"] == k), s, f"Событий вида «{k}»")
    if items:
        top = items[0]
        F.put("events.top_title", top["title"], s, "Главное событие")
        F.put("events.top_url", top["url"], s, "Ссылка на событие")
        F.put("events.top_kind", top["kind_name"], s, "Вид главного события")
    kinds = {}
    for i in items:
        if i["kind"] == "tax_law":
            kinds.setdefault("tax_law", i)
        if i["kind"] == "sme_support":
            kinds.setdefault("sme_support", i)
    if "tax_law" in kinds:
        F.put("events.tax_law_title", kinds["tax_law"]["title"], s, "Событие: налоги и законы")
    if "sme_support" in kinds:
        F.put("events.sme_support_title", kinds["sme_support"]["title"], s, "Событие: господдержка")


def _sec_data(F: Facts, db: Session, biz: Business, data) -> None:
    from engine.business.forecast import MIN_HISTORY
    prof = db.get(BusinessProfile, biz.id)
    s = SRC_DATA
    miss: list[tuple[str, str]] = []
    F.put("data.history_months", 0 if data.revenue is None else len(data.revenue), s, "Месяцев истории продаж", "мес.")
    has_sales = data.revenue is not None and len(data.revenue) >= MIN_HISTORY
    F.put("data.has_sales", has_sales, s, "Есть продажи за 3+ месяца")
    F.put("data.has_purchases", data.purchases is not None, s, "Есть закупки")
    has_bank = "bank_statement" in data.uploads or (prof is not None and prof.cash_balance is not None)
    F.put("data.has_bank", has_bank, s, "Есть выписка или остаток денег")
    has_costs = prof is not None and bool(prof.cost_shares)
    F.put("data.has_costs", has_costs, s, "Заполнена структура затрат")
    F.put("data.has_city", bool(biz.city_id), s, "Указан город")
    F.put("data.has_tax_regime", bool(biz.tax_regime), s, "Указан налоговый режим")
    F.put("data.has_profile_ccy", prof is not None and bool(prof.purchase_ccy), s, "Указаны валюты закупок")
    for k, ok, text in (("sales", has_sales, "продажи"), ("purchases", data.purchases is not None, "закупки"),
                        ("bank", has_bank, "выписка из банка или остаток денег"), ("costs", has_costs, "структура затрат")):
        if not ok:
            miss.append((k, text))
    F.put("data.n_missing", len(miss), s, "Не хватает данных (пунктов)")
    if miss:
        F.put("data.missing_list", ", ".join(t for _, t in miss), s, "Чего не хватает")
        F.put("data.first_missing", miss[0][0], s)
    if data.last_month:
        stale = (F.today - data.last_month).days - 30
        F.put("data.stale_days", max(0, stale), s, "Дней с конца последнего месяца данных", "дн.")


def _sec_support(F: Facts) -> None:
    from engine.advice import programs
    m = programs.match(F)
    s = SRC_SUPPORT
    F.put("support.n", len(m), s, "Подходящих мер поддержки")
    for kind in ("credit", "guarantee", "grant", "microloan"):
        F.put(f"support.{kind}_n", sum(1 for p in m if p["kind"] == kind), s, f"Мер вида «{kind}»")
    if m:
        top = m[0]
        F.put("support.top_title", top["title"], s, "Мера поддержки")
        F.put("support.top_url", top["url"], s, "Ссылка")
        F.put("support.top_terms", top["terms"], s, "Условия")
        F.put("support.titles", "; ".join(p["title"] for p in m[:3]), s, "Подходящие меры")
        F.put("support.checked_at", date.fromisoformat(str(top["checked_at"])), s, "Проверено")


# ---------------------------------------------------------------- сборка

def build(db: Session, biz: Business, today: date | None = None) -> Facts:
    """Факты бизнеса из всех модулей. Сбой раздела не роняет сборку: раздел пропускается и записывается в data.sections_failed."""
    from engine.business import service as bs
    from engine.business.series import load_data
    F = Facts(today=today or date.today())
    failed: list[str] = []

    def step(name: str, fn, *a) -> None:
        try:
            fn(*a)
        except Exception as e:      # noqa: BLE001
            failed.append(name)
            log.warning("facts_section_failed  business=%s section=%s %s: %s", biz.id, name, type(e).__name__, e)

    step("now", _sec_now, F)
    step("biz", _sec_biz, F, biz)
    data = load_data(db, biz.id)
    fcs = bs._stored_forecasts(db, biz, data, compute_if_missing=False)
    step("rev", _sec_rev, F, data, fcs)
    step("margin", _sec_margin, F, data)
    step("cost", _sec_cost_prof, F, db, biz, data, fcs)
    has_fc = "revenue" in fcs
    if has_fc:
        step("sens", _sec_sens, F, db, biz)
        step("cash", _sec_cash, F, db, biz)
        step("tax", _sec_tax, F, db, biz)
    step("niche", _sec_niche_season, F, biz, data, fcs)
    step("price", _sec_price, F, biz)
    step("events", _sec_events, F, db, biz)
    step("data", _sec_data, F, db, biz, data)
    step("support", _sec_support, F)
    if failed:
        F.put("data.sections_failed", ", ".join(failed), SRC_DATA, "Разделы, которые не удалось построить")
    return F
