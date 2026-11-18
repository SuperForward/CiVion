"""Справочник субъектов РФ (reference/regions.csv, коды ОКАТО: 2 знака, у АО внутри субъекта – 5 знаков)
и сопоставление названий из разных источников (ФНС, ЕМИСС, ЦБ, Работа России) с кодом.

    region_code("г. Москва") -> "45";  region_code("Ханты-Мансийский АО - Югра") -> "71100"
Неизвестное название (например, новые регионы, которых нет в справочнике) -> None.
"""

from __future__ import annotations

import csv
import re
from functools import lru_cache

from engine.config import ROOT

REGIONS_CSV = ROOT / "reference" / "regions.csv"
_STOP = {"республика", "область", "край", "автономный", "автономная", "округ", "ао", "г", "город", "федерального",
         "значения", "столица", "российской", "федерации", "обл", "респ"}
_DROP = re.compile(r"\s*-\s*(кузбасс|югра|чувашия|алания)\b|\(.*?\)|\bкроме\b.*|\bбез\b.*|\bв т\.? ?ч\..*")


def norm(name: str) -> str:
    s = re.sub(r"^\s*в том числе\s+", "", str(name).lower()).replace("ё", "е").replace("«", "").replace("»", "").replace('"', "")
    s = _DROP.sub(" ", s)
    s = re.sub(r"[.,*]|\d+\)", " ", s)
    s = re.sub(r"\s*[-–—]\s*", "-", s)
    return " ".join(t for t in s.split() if t not in _STOP)


@lru_cache(maxsize=1)
def _table() -> dict[str, str]:
    with REGIONS_CSV.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    t: dict[str, str] = {}
    for r in rows:
        if r["code"] in ("11001", "71001"):           # «без АО»: отдельным ключом ниже
            continue
        t[norm(r["name"])] = r["code"]
    # варианты написания: АО без слова «автономный» и «Ненецкий АО (Архангельская область)»
    t[norm("Ненецкий АО")] = "11100"
    t[norm("Ханты-Мансийский АО")] = "71100"
    t[norm("Ямало-Ненецкий АО")] = "71140"
    t[norm("Чукотский АО")] = "77"
    t[norm("Еврейская АО")] = "99"
    t[norm("Республика Адыгея (Адыгея)")] = "79"
    t[norm("Республика Марий-Эл")] = "88"
    return t


def region_code(name: str) -> str | None:
    s = str(name)
    key = norm(s)
    low = s.lower()
    if ("кроме" in low or "без " in low) and "тюмен" in low:
        return "71001"
    if ("кроме" in low or "без " in low) and "архангел" in low:
        return "11001"
    return _table().get(key)


@lru_cache(maxsize=1)
def region_names() -> dict[str, str]:
    with REGIONS_CSV.open(encoding="utf-8", newline="") as f:
        return {r["code"]: r["name"] for r in csv.DictReader(f)}
