"""Производственный календарь РФ: xmlcalendar.ru (запасной – isdayoff.ru) -> помесячные ряды.

Ряды: calendar.workdays – рабочие дни в месяце; calendar.nonworkdays – нерабочие (выходные и праздники);
calendar.holidays_on_weekdays – праздничные дни, выпавшие на будни; calendar.short_days – сокращённые
предпраздничные дни. Файлы data/raw/calendar/calendar_<год>.json (тот же формат, что у прежнего движка,
engine/data/calendar.py). Прошлые годы не перекачиваются; текущий и следующий – каждый раз.
"""

from __future__ import annotations

import json

import pandas as pd

from engine.data import calendar as legacy
from engine.sources.base import Context, FetchResult, Source, SourceUnavailable

LICENSE = "открытые данные xmlcalendar.ru / isdayoff.ru (производственный календарь РФ по постановлениям Правительства)"
XML_URL = "https://xmlcalendar.ru/data/ru/{year}/calendar.json"
ISDAYOFF_URL = "https://isdayoff.ru/api/getdata"


def isdayoff_to_calendar(year: int, flags: str) -> dict:
    """Строка isdayoff (по символу на день: 0 рабочий, 1 нерабочий, 2 сокращённый) -> формат xmlcalendar.ru."""
    days = pd.date_range(f"{year}-01-01", periods=len(flags), freq="D")
    months = []
    for m in range(1, 13):
        toks = []
        for d, ch in zip(days, flags, strict=False):
            if d.month != m:
                continue
            if ch == "1":
                toks.append(str(d.day))
            elif ch == "2":
                toks.append(f"{d.day}*")
        months.append({"month": m, "days": ",".join(toks)})
    return {"year": year, "months": months, "source": "isdayoff.ru"}


class CalendarSource(Source):
    name = "calendar"

    def fetch(self, ctx: Context) -> FetchResult:
        res = FetchResult()
        y0 = int(ctx.params.get("year_from", 2018))
        for year in range(y0, ctx.today.year + int(ctx.params.get("years_ahead", 1)) + 1):
            f = ctx.raw_dir / f"calendar_{year}.json"
            if f.exists() and year < ctx.today.year:
                res.unchanged.append(f.name)
                continue
            try:
                data = ctx.http.bytes(XML_URL.format(year=year))
                js = json.loads(data)
                if js.get("year") != year or len(js.get("months", [])) != 12:
                    raise SourceUnavailable("в календаре нет 12 месяцев")
            except (SourceUnavailable, ValueError):
                try:
                    flags = ctx.http.text(ISDAYOFF_URL, params={"year": year, "pre": 1}).strip()
                    if len(flags) not in (365, 366) or set(flags) - set("012"):
                        raise SourceUnavailable("isdayoff: неожиданный ответ")
                    data = json.dumps(isdayoff_to_calendar(year, flags), ensure_ascii=False).encode()
                    res.notes.append(f"{year}: взят запасной источник isdayoff.ru")
                except SourceUnavailable as e:
                    res.notes.append(f"{year}: {e}")
                    continue
            ctx.save(f.name, data if isinstance(data, bytes) else data.encode(), res)
        return res.require_some("производственный календарь")

    def parse(self, ctx: Context) -> pd.DataFrame:
        self._meta.clear()
        m = legacy.load_monthly(ctx.raw_dir).set_index("date")
        rows: list[tuple] = []
        for col, sid, name in (("workdays", "calendar.workdays", "Рабочие дни в месяце"),
                               ("nonworkdays", "calendar.nonworkdays", "Нерабочие дни в месяце (выходные и праздники)"),
                               ("holidays_on_weekdays", "calendar.holidays_on_weekdays", "Праздничные дни на буднях"),
                               ("short_days", "calendar.short_days", "Сокращённые предпраздничные дни")):
            rows += [(sid, p, v) for p, v in m[col].items()]
            self.add_meta(sid, name=name, unit="дней", freq="M", geo_level="country", geo_code="RU",
                          source_url=XML_URL.format(year="<год>"), license=LICENSE)
        return self.frame(rows)
