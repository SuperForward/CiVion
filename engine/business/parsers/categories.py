"""Категории расходов по ключевым словам (configs/bank_categories.yaml)."""

from __future__ import annotations

from functools import lru_cache

import yaml

from engine.config import CONFIGS_DIR


@lru_cache(maxsize=1)
def _cfg() -> dict:
    with open(CONFIGS_DIR / "bank_categories.yaml", encoding="utf-8") as f:
        c = yaml.safe_load(f)
    c["categories"] = [{**x, "keywords": [k.lower().replace("ё", "е") for k in x["keywords"]]} for x in c["categories"]]
    c["income_exclude"] = [k.lower().replace("ё", "е") for k in c.get("income_exclude", [])]
    return c


def category_names() -> dict[str, str]:
    c = _cfg()
    out = {x["key"]: x["name"] for x in c["categories"]}
    out[c["fallback_key"]] = c["fallback_name"]
    return out


def classify_expense(*texts: str | None) -> str:
    """Ключ категории по тексту (получатель, назначение платежа, статья расходов); первое совпадение сверху вниз."""
    text = " ".join(t for t in texts if t).lower().replace("ё", "е")
    c = _cfg()
    for cat in c["categories"]:
        if any(k in text for k in cat["keywords"]):
            return cat["key"]
    return c["fallback_key"]


def is_non_revenue_income(*texts: str | None) -> bool:
    text = " ".join(t for t in texts if t).lower().replace("ё", "е")
    return any(k in text for k in _cfg()["income_exclude"])
