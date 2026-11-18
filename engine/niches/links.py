"""Связки ОКВЭД -> категория СберИндекса, группы ИПЦ, структура затрат, импортоёмкость (reference/okved_links.csv).

Строка файла описывает класс (2 знака) или группу (xx.x, xx.xx); для кода берётся самая длинная подходящая запись.
Категории СберИндекса: food, horeca, health, transport, marketplaces, other. Группы ИПЦ: food, nonfood, services
(именно для них есть макропрогнозы этапа 3). Затраты: доли закупки, логистики, аренды, ФОТ, энергии, прочего (в сумме 1)."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import pandas as pd

from engine.config import ROOT

CSV = ROOT / "reference" / "okved_links.csv"
COST_KEYS = ("purchase", "logistics", "rent", "payroll", "energy", "other")
CPI_GROUPS = ("food", "nonfood", "services")
SBER = {"food": "Продукты", "horeca": "Кафе и рестораны", "health": "Здоровье", "transport": "Транспорт",
        "marketplaces": "Маркетплейсы", "other": "Прочее"}
CPI_NAMES = {"food": "продовольственные товары", "nonfood": "непродовольственные товары", "services": "услуги"}


@dataclass(frozen=True)
class Link:
    code: str
    sber_category: str
    cpi_output: tuple[str, ...]
    cpi_input: tuple[str, ...]
    costs: dict
    import_intensity: float
    justification: str


@lru_cache(maxsize=1)
def table() -> dict[str, Link]:
    df = pd.read_csv(CSV, dtype=str, keep_default_na=False)
    out = {}
    for r in df.itertuples():
        out[r.code] = Link(r.code, r.sber_category, tuple(r.cpi_output.split("|")), tuple(r.cpi_input.split("|")),
                           {k: float(getattr(r, k)) for k in COST_KEYS}, float(r.import_intensity), r.justification)
    return out


def link_for(code: str) -> Link | None:
    """Запись с самым длинным префиксом кода (47.76.1 -> 47.76 -> 47.7 -> 47)."""
    t = table()
    c = code
    while c:
        if c in t:
            return t[c]
        c = c[:-1].rstrip(".")
    return None
