"""Налоговые правила как данные: configs/tax_rules/<год>.yaml (+ ausn_regions.yaml, psn_regions.yaml).

Каждый параметр: value, unit, valid_from, valid_to, norm, source_url, verified (+ note). Правила меняет человек;
код только читает. Параметр с verified=false показывается в интерфейсе с предупреждением."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from typing import Any

import yaml

from engine.config import CONFIGS_DIR

RULES_DIR = CONFIGS_DIR / "tax_rules"
YEARS = (2025, 2026, 2027)


class RulesError(KeyError):
    pass


@lru_cache(maxsize=8)
def _load(year: int) -> dict:
    path = RULES_DIR / f"{year}.yaml"
    if not path.exists():
        raise RulesError(f"Нет правил за {year} год: поддерживаются {', '.join(map(str, YEARS))}.")
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def supported_year(year: int) -> int:
    """Ближайший поддерживаемый год (вне диапазона берётся крайний)."""
    return min(max(year, YEARS[0]), YEARS[-1])


class Rules:
    def __init__(self, year: int):
        self.year = year
        self.data = _load(year)
        self.params: dict[str, dict[str, dict]] = self.data["params"]

    def p(self, group: str, key: str) -> dict:
        try:
            return self.params[group][key]
        except KeyError:
            raise RulesError(f"Нет параметра {group}.{key} в правилах {self.year} года.") from None

    def v(self, group: str, key: str) -> Any:
        return self.p(group, key)["value"]

    # ---- производные величины
    @property
    def usn_deflator(self) -> float:
        return float(self.v("usn", "deflator"))

    @property
    def usn_limit(self) -> float:
        return round(float(self.v("usn", "income_limit_base")) * self.usn_deflator, 2)

    @property
    def vat_low_limit(self) -> float:
        return round(float(self.v("vat", "usn_special_rate_low_limit_base")) * self.usn_deflator, 2)

    @property
    def vat_high_limit(self) -> float:
        return round(float(self.v("vat", "usn_special_rate_high_limit_base")) * self.usn_deflator, 2)

    def flat(self) -> list[dict]:
        out = []
        for g, items in self.params.items():
            for k, p in items.items():
                out.append({"id": f"{g}.{k}", "group": g, "key": k, **p})
        return out

    def unverified(self) -> list[dict]:
        return [p for p in self.flat() if not p.get("verified")]


@lru_cache(maxsize=8)
def rules_for(year: int) -> Rules:
    return Rules(year)


@lru_cache(maxsize=1)
def ausn_regions() -> dict:
    with open(RULES_DIR / "ausn_regions.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


@lru_cache(maxsize=1)
def psn_regions() -> dict:
    with open(RULES_DIR / "psn_regions.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def ausn_available(city_id: str | None, on: date) -> bool | None:
    """Введён ли АУСН в регионе города на дату. None – город не задан или регион не из таблицы."""
    if not city_id:
        return None
    t = ausn_regions()
    name = (t.get("cities") or {}).get(city_id)
    if not name:
        return None
    for r in t["regions"]:
        if r["region"] == name:
            return date.fromisoformat(r["since"]) <= on
    return False


def version_info() -> dict:
    return {"years": list(YEARS), "checked": "2026-11-19",
            "counts": {y: {"total": len(rules_for(y).flat()), "verified": len([p for p in rules_for(y).flat() if p.get("verified")])}
                       for y in YEARS}}
