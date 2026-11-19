"""Шаблон отчёта (Jinja2): готовит значения и графики, выводит HTML для печати в PDF."""

from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from engine.reports import charts as C

TEMPLATES = Path(__file__).parent / "templates"
MONTHS_RU = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"]
DISCLAIMER = ("Отчёт подготовлен автоматически по данным, которые вы загрузили, и открытым источникам. Это оценка и прогноз с "
              "интервалами, а не гарантия результата; не является налоговой, юридической или инвестиционной консультацией. "
              "Перед важными решениями проверьте расчёты с бухгалтером или юристом.")

_env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html", "j2"]), trim_blocks=True, lstrip_blocks=True)
_env.filters.update({"rub": C.rub, "mln": C.mln, "pct": C.pct, "ml": C.month_label})


def period_title(d) -> str:
    return f"{MONTHS_RU[d.month - 1]} {d.year}"


def prepare(d: dict) -> dict:
    ctx = dict(d)
    ctx["period_title"] = period_title(d["period"])
    ctx["generated"] = d["today"].strftime("%d.%m.%Y")
    ctx["disclaimer"] = DISCLAIMER
    fc = (d.get("forecast") or {}).get("forecasts", {}).get("revenue")
    s: dict = {"available": bool(fc)}
    if fc:
        pts = fc["points"]
        hist = [(h["period"], h["value"]) for h in (d["forecast"].get("history") or [])][-24:]
        s.update(points=pts, method=fc.get("method"), months=fc.get("history_months"), interval=fc.get("interval_method"),
                 next_month=pts[0], sum_p50_3=sum(p["p50"] for p in pts[:3]), sum_p50_12=sum(p["p50"] for p in pts[:12]),
                 chart=Markup(C.fan_chart(hist, pts)), notes=fc.get("notes") or [], honesty=d["forecast"].get("honesty"))
        peak = max(pts, key=lambda p: p["p50"])
        low = min(pts, key=lambda p: p["p50"])
        s.update(peak=peak, low=low)
        gm = d["forecast"].get("forecasts", {}).get("gross_margin")
        if gm:
            s["margin_sum_12"] = sum(p["p50"] for p in gm["points"][:12])
    ctx["rev"] = s
    cash = d.get("cash") or {}
    c: dict = {"available": bool(cash.get("available"))}
    if c["available"]:
        fan = cash["fan"]
        pts = [{"period": m, "p10": fan["p10"][i], "p50": fan["p50"][i], "p90": fan["p90"][i]} for i, m in enumerate(cash["months"])]
        c.update(prob=cash["prob_gap"], start=cash.get("balance_start"), start_at=cash.get("balance_at"), worst=cash.get("worst_p10_balance"),
                 shortfall=cash.get("shortfall_p10"), first_neg=cash.get("first_negative_p10"), paths=cash.get("paths"),
                 chart=Markup(C.fan_chart([], pts, height=220, zero_line=True)), assumptions=cash.get("assumptions") or {},
                 notes=cash.get("notes") or [])
    else:
        c["reason"] = cash.get("reason") or "Нет данных для денежного потока: загрузите продажи и укажите остаток на счёте."
    ctx["cash_v"] = c
    niche = d.get("niche")
    n: dict = {"available": bool(niche and niche.get("computed"))}
    if niche:
        n.update(niche=niche)
        seas = niche.get("seasonality") or {}
        f = seas.get("factors")
        if f and len(f) == 12:
            n["chart"] = Markup(C.season_bars(f, seas.get("peak_months") or [], seas.get("trough_months") or [], d["today"].month))
            n["peaks"] = ", ".join(C.MONTHS[m - 1] for m in seas.get("peak_months") or [])
            n["troughs"] = ", ".join(C.MONTHS[m - 1] for m in seas.get("trough_months") or [])
    ctx["niche_v"] = n
    t = d.get("taxes") or {}
    comp = [x for x in (t.get("comparison") or []) if x.get("eligible") and x.get("total") is not None]
    comp.sort(key=lambda x: x["total"])
    ctx["tax_v"] = {"available": bool(t.get("available")) and bool(comp), "comparison": comp[:8], "rec": t.get("recommendation"),
                    "current": t.get("current") or {}, "thresholds": [x for x in (t.get("thresholds") or []) if not x.get("already")][:3],
                    "calendar": (t.get("calendar") or [])[:5], "notes": (t.get("notes") or [])[:3], "disclaimer": t.get("disclaimer"),
                    "year": t.get("year"), "reason": t.get("reason")}
    return ctx


def render_html(d: dict) -> str:
    return _env.get_template("monthly.html.j2").render(**prepare(d))
