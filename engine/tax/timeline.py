"""Таймлайн порогов: когда нарастающая с января выручка (факт + прогноз P50) пересечёт порог НДС или лимит режима.

Выручка копится по календарным годам (в январе счётчик обнуляется) и сравнивается с порогами того года, к которому
относится месяц. Порог НДС на УСН: превышение в месяце M – НДС с 1-го числа следующего месяца; лимит УСН – право
теряется с 1-го числа месяца превышения (п. 4 ст. 346.13 НК РФ)."""

from __future__ import annotations

from datetime import date

from engine.tax import rules as R

REGIME_LIMITS: dict[str, list[str]] = {
    "УСН 6%": ["vat_exempt", "vat_rate_up", "usn_limit"],
    "УСН 15%": ["vat_exempt", "vat_rate_up", "usn_limit"],
    "НПД": ["npd_limit"],
    "ПСН": ["psn_limit"],
    "АУСН": ["ausn_limit"],
    "ОСНО": [],
}


def _limit_value(rules: R.Rules, lid: str) -> tuple[float, str, str, bool]:
    """-> (порог ₽, норма, ссылка, проверено)."""
    def p(g, k):
        d = rules.p(g, k)
        return d["norm"], d["source_url"], bool(d["verified"])
    if lid == "vat_exempt":
        return float(rules.v("vat", "usn_exempt_threshold")), *p("vat", "usn_exempt_threshold")
    if lid == "vat_rate_up":
        return rules.vat_low_limit, *p("vat", "usn_special_rate_low_limit_base")
    if lid == "usn_limit":
        return rules.usn_limit, *p("usn", "income_limit_base")
    if lid == "npd_limit":
        return float(rules.v("npd", "income_limit")), *p("npd", "income_limit")
    if lid == "psn_limit":
        return float(rules.v("psn", "income_limit")), *p("psn", "income_limit")
    return float(rules.v("ausn", "income_limit")), *p("ausn", "income_limit")


TITLES = {
    "vat_exempt": "Порог НДС для УСН",
    "vat_rate_up": "Предел ставки НДС 5% (дальше 7%)",
    "usn_limit": "Лимит доходов УСН",
    "npd_limit": "Лимит доходов НПД",
    "psn_limit": "Лимит доходов ПСН",
    "ausn_limit": "Лимит доходов АУСН",
}


def _consequence(lid: str, month: date, rules: R.Rules, thr: float) -> str:
    nxt = date(month.year + (month.month // 12), month.month % 12 + 1, 1)
    m = f"{month:%m.%Y}"
    nm = f"{nxt:%m.%Y}"
    if lid == "vat_exempt":
        return (f"Выручка с начала {month.year} года превысит {thr:,.0f} ₽ в {m}: с 1-го числа следующего месяца ({nm}) надо платить НДС. "
                "Выбор: общая ставка 22% с вычетами или 5% (7%) без вычетов на срок не менее 12 кварталов; нужны счета-фактуры, книга продаж и "
                "декларация по НДС, цены лучше пересмотреть заранее.").replace(",", " ")
    if lid == "vat_rate_up":
        return (f"В {m} выручка превысит {thr:,.0f} ₽: ставка НДС 5% сменится на 7% с 1-го числа следующего месяца ({nm}).").replace(",", " ")
    if lid == "usn_limit":
        return (f"В {m} выручка превысит лимит {thr:,.0f} ₽: право на УСН теряется с 1-го числа этого месяца, дальше ОСНО (НДС 22%, налог на прибыль "
                "или НДФЛ). Уведомить ИФНС в течение 15 дней после окончания периода.").replace(",", " ")
    if lid == "npd_limit":
        return (f"В {m} доход превысит {thr:,.0f} ₽: право на НПД теряется со дня превышения; со всей суммы налог по другому режиму "
                "(например УСН). Подготовьте регистрацию ИП и уведомление об УСН.").replace(",", " ")
    if lid == "psn_limit":
        return (f"В {m} доход по патентам превысит {thr:,.0f} ₽: право на ПСН теряется с начала срока патента, дальше ОСНО или УСН. "
                "Подумайте о переходе на УСН заранее.").replace(",", " ")
    return (f"В {m} доход превысит лимит АУСН {thr:,.0f} ₽: нужен переход на другой режим (УСН/ОСНО), "
            "сообщите в ИФНС до 15-го числа следующего месяца.").replace(",", " ")


def months_between(a: date, b: date) -> int:
    return (b.year - a.year) * 12 + b.month - a.month


def build(series: list[tuple[date, float]], regime: str | None, today: date) -> list[dict]:
    """series – месяцы (первое число, выручка ₽), факт + прогноз по порядку. -> список порогов с месяцем пересечения.

    Для режима без порогов (ОСНО) и неизвестного режима возвращается пусто. Пересечение ищется для всех месяцев ряда,
    но показывается ближайшее в горизонте 12 месяцев от текущего."""
    ids = REGIME_LIMITS.get(regime or "", [])
    out: list[dict] = []
    if not series:
        return out
    this_month = date(today.year, today.month, 1)
    for lid in ids:
        cum, cur_year = 0.0, None
        crossing: date | None = None
        thr_at = None
        norm = url = ""
        verified = True
        for d, v in series:
            if d.year != cur_year:
                cur_year, cum = d.year, 0.0
            cum += max(0.0, float(v))
            rules = R.rules_for(R.supported_year(d.year))
            thr, norm_, url_, ver_ = _limit_value(rules, lid)
            if cum > thr:
                crossing, thr_at, norm, url, verified = d, thr, norm_, url_, ver_
                break
        if thr_at is None:
            rules = R.rules_for(R.supported_year(series[-1][0].year))
            thr_at, norm, url, verified = _limit_value(rules, lid)
        year_sum = {}
        for d, v in series:
            year_sum[d.year] = year_sum.get(d.year, 0.0) + max(0.0, float(v))
        item = {"id": lid, "title": TITLES[lid], "threshold": round(thr_at, 2), "norm": norm, "source_url": url, "verified": verified,
                "crossing_month": crossing.isoformat() if crossing else None,
                "months_from_now": months_between(this_month, crossing) if crossing else None,
                "already": bool(crossing and crossing < this_month),
                "consequence": _consequence(lid, crossing, R.rules_for(R.supported_year(crossing.year)), thr_at) if crossing else None,
                "year_to_date_end": round(year_sum.get(series[-1][0].year, 0.0), 2)}
        if lid == "vat_rate_up" and crossing is None:
            item["note"] = "Актуально, только если вы уже платите НДС по ставке 5%."
        out.append(item)
    return out
