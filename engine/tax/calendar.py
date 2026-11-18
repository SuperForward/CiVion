"""Календарь налоговых платежей и отчётности. Сроки – из configs/tax_rules/<год>.yaml (calendar.*).

Срок, выпавший на выходной, переносится на ближайший понедельник (п. 7 ст. 6.1 НК РФ); праздничные дни не учитываются –
сверяйтесь с производственным календарём. Платёж «в пользу» ИП/ООО; суммы здесь не считаются (их даёт калькулятор)."""

from __future__ import annotations

from datetime import date, timedelta

from engine.tax import rules as R

QUARTER_END = ((3, "I квартал"), (6, "II квартал"), (9, "III квартал"), (12, "IV квартал"))


def _shift(d: date) -> tuple[date, bool]:
    n = 0
    while d.weekday() >= 5:
        d += timedelta(days=1)
        n += 1
    return d, n > 0


def _ev(rules: R.Rules, d: date, title: str, kind: str, regimes: list[str], pid: str, form: str | None = None) -> dict:
    g, k = pid.split(".", 1)
    p = rules.p(g, k)
    due, moved = _shift(d)
    return {"date": due.isoformat(), "nominal": d.isoformat(), "moved": moved, "title": title, "kind": kind,
            "regimes": regimes, "form": form, "norm": p["norm"], "source_url": p["source_url"], "verified": bool(p["verified"])}


def _md(year: int, s: str) -> date:
    m, d = s.split("-")
    return date(year, int(m), int(d))


def year_events(year: int) -> list[dict]:
    """Все события календаря за год (по сроку платежа), без фильтра по режимам."""
    r = R.rules_for(R.supported_year(year))
    ev: list[dict] = []
    P = r.v
    # --- УСН
    ev.append(_ev(r, _md(year, P("calendar", "usn_org_decl")), f"Декларация по УСН за {year - 1} (организации)", "report", ["УСН 6%", "УСН 15%"], "calendar.usn_org_decl", "ООО"))
    ev.append(_ev(r, _md(year, P("calendar", "usn_org_tax")), f"Налог УСН за {year - 1} (организации)", "tax", ["УСН 6%", "УСН 15%"], "calendar.usn_org_tax", "ООО"))
    ev.append(_ev(r, _md(year, P("calendar", "usn_ip_decl")), f"Декларация по УСН за {year - 1} (ИП)", "report", ["УСН 6%", "УСН 15%"], "calendar.usn_ip_decl", "ИП"))
    ev.append(_ev(r, _md(year, P("calendar", "usn_ip_tax")), f"Налог УСН за {year - 1} (ИП)", "tax", ["УСН 6%", "УСН 15%"], "calendar.usn_ip_tax", "ИП"))
    for (_, qn), s in zip(QUARTER_END[:3], P("calendar", "usn_advances"), strict=True):
        ev.append(_ev(r, _md(year, s), f"Аванс по УСН за {qn} {year}", "tax", ["УСН 6%", "УСН 15%"], "calendar.usn_advances"))
    # --- взносы ИП за себя
    ev.append(_ev(r, _md(year, P("calendar", "ip_fixed_contrib")), f"Фиксированные взносы ИП за {year}", "contrib", ["УСН 6%", "УСН 15%", "ПСН", "ОСНО"], "calendar.ip_fixed_contrib", "ИП"))
    ev.append(_ev(r, _md(year, P("calendar", "ip_one_percent_contrib")), f"Взносы 1% с дохода свыше 300 000 ₽ за {year - 1}", "contrib", ["УСН 6%", "УСН 15%", "ПСН", "ОСНО"], "calendar.ip_one_percent_contrib", "ИП"))
    # --- НДС: платёж 28-го числа трёх месяцев после квартала, декларация 25-го
    vday, dday = int(P("calendar", "vat_pay_day")), int(P("calendar", "vat_decl_day"))
    for qm, qn in QUARTER_END:
        for i in (1, 2, 3):
            mm = qm + i
            y = year + (1 if mm > 12 else 0)
            mm = mm - 12 if mm > 12 else mm
            qy = year
            ev.append(_ev(r, date(y, mm, vday), f"НДС за {qn} {qy} – {i}/3", "vat", ["ОСНО", "НДС"], "calendar.vat_pay_day"))
        mm = qm + 1
        y = year + (1 if mm > 12 else 0)
        mm = mm - 12 if mm > 12 else mm
        ev.append(_ev(r, date(y, mm, dday), f"Декларация по НДС за {qn} {year}", "report", ["ОСНО", "НДС"], "calendar.vat_decl_day"))
    # --- ИП на ОСНО
    ev.append(_ev(r, _md(year, P("calendar", "ndfl_ip_decl")), f"Декларация 3-НДФЛ за {year - 1} (ИП на ОСНО)", "report", ["ОСНО"], "calendar.ndfl_ip_decl", "ИП"))
    ev.append(_ev(r, _md(year, P("calendar", "ndfl_ip_pay")), f"НДФЛ ИП за {year - 1}", "tax", ["ОСНО"], "calendar.ndfl_ip_pay", "ИП"))
    for (_, qn), s in zip(QUARTER_END[:3], P("calendar", "ndfl_ip_advances"), strict=True):
        ev.append(_ev(r, _md(year, s), f"Аванс по НДФЛ ИП за {qn} {year}", "tax", ["ОСНО"], "calendar.ndfl_ip_advances", "ИП"))
    # --- ООО на ОСНО
    ev.append(_ev(r, _md(year, P("calendar", "profit_decl")), f"Декларация по налогу на прибыль за {year - 1}", "report", ["ОСНО"], "calendar.profit_decl", "ООО"))
    ev.append(_ev(r, _md(year, P("calendar", "profit_pay")), f"Налог на прибыль за {year - 1}", "tax", ["ОСНО"], "calendar.profit_pay", "ООО"))
    for (_, qn), s in zip(QUARTER_END[:3], P("calendar", "profit_advances"), strict=True):
        ev.append(_ev(r, _md(year, s), f"Аванс по налогу на прибыль за {qn} {year}", "tax", ["ОСНО"], "calendar.profit_advances", "ООО"))
    # --- НПД и АУСН: ежемесячно
    for m in range(1, 13):
        ev.append(_ev(r, date(year, m, int(P("calendar", "npd_pay_day"))), "Налог НПД за прошлый месяц", "tax", ["НПД"], "calendar.npd_pay_day", "ИП"))
        ev.append(_ev(r, date(year, m, int(P("calendar", "ausn_pay_day"))), "Налог АУСН за прошлый месяц", "tax", ["АУСН"], "calendar.ausn_pay_day"))
        ev.append(_ev(r, date(year, m, int(P("calendar", "enp_day"))), "Взносы и НДФЛ за работников (единый налоговый платёж)", "payroll", ["УСН 6%", "УСН 15%", "ПСН", "ОСНО"], "calendar.enp_day"))
    return ev


def build(year: int | None = None, form: str | None = None, regime: str | None = None, vat_payer: bool = False,
          has_employees: bool = True, start: date | None = None, end: date | None = None) -> list[dict]:
    """События за диапазон дат (по умолчанию за год), отфильтрованные под форму и режим бизнеса."""
    today = date.today()
    start = start or date(year or today.year, 1, 1)
    end = end or date(year or today.year, 12, 31)
    out: list[dict] = []
    for y in range(start.year - 1, end.year + 1):       # НДС за IV квартал платится в январе–марте следующего года
        for e in year_events(y):
            if e["kind"] == "payroll" and not has_employees:
                continue
            if form and e["form"] and e["form"] != form:
                continue
            if regime:
                rs = e["regimes"]
                is_vat = "НДС" in rs
                if is_vat:
                    if not (vat_payer or regime == "ОСНО"):
                        continue
                elif regime not in rs:
                    continue
                if e["kind"] == "payroll" and regime == "АУСН":
                    continue
            if start <= date.fromisoformat(e["date"]) <= end:
                out.append(e)
    out.sort(key=lambda e: (e["date"], e["title"]))
    # дубли (одна дата и название) сворачиваем
    seen, res = set(), []
    for e in out:
        k = (e["date"], e["title"])
        if k not in seen:
            seen.add(k)
            res.append(e)
    return res


def upcoming(today: date, months: int = 3, **kw) -> list[dict]:
    end = today + timedelta(days=round(months * 30.5))
    return build(start=today, end=end, **kw)
