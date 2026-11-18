"""Справочник ОКВЭД-2 (ОК 029-2014, КДЕС Ред. 2): иерархия «раздел – класс – подкласс – группа – подгруппа – вид».

Источник названий – ОФИЦИАЛЬНЫЕ данные ФНС: единый реестр субъектов МСП (https://www.nalog.gov.ru/opendata/7707329152-rsmp/).
В каждой записи реестра код и название вида деятельности стоят парой КодОКВЭД / НаимОКВЭД (редакция ОКВЭД-2), поэтому
из реестра собирается полный список кодов, которые реально указывают малые и средние компании, с официальными названиями.
Набор Росстата «ОКВЭД2» (rosstat.gov.ru/opendata/7708234640-okvedva) на странице есть, но его файлы данных сервер
отдаёт с ошибкой 404 (проверено 18.11.2026, паспорт и структура скачиваются, данные – нет), поэтому он не использован.
Неофициальные сайты не используются.

Названия 21 раздела (A–U) и диапазоны классов – из самого классификатора (раздел определяется первыми двумя знаками кода,
такой разбор в классификаторе однозначен); в реестре их нет, поэтому они записаны здесь.

Файл reference/okved2.csv: code, name, parent, level, section, name_source; рядом reference/okved2.meta.json (источник, дата, число кодов).
Пересборка: python -m engine.niches.okved build   (нужны таблицы реестра в data/niches.duckdb: python -m engine.niches.run registry)."""

from __future__ import annotations

import json
import sys
from functools import lru_cache

import pandas as pd

from engine.config import ROOT
from engine.niches import store

REF = ROOT / "reference"
CSV = REF / "okved2.csv"
META = REF / "okved2.meta.json"
LEVELS = ("section", "class", "subclass", "group", "subgroup", "type")

SECTIONS: dict[str, tuple[str, int, int]] = {
    "A": ("Сельское, лесное хозяйство, охота, рыболовство и рыбоводство", 1, 3),
    "B": ("Добыча полезных ископаемых", 5, 9),
    "C": ("Обрабатывающие производства", 10, 33),
    "D": ("Обеспечение электрической энергией, газом и паром; кондиционирование воздуха", 35, 35),
    "E": ("Водоснабжение; водоотведение, организация сбора и утилизации отходов, деятельность по ликвидации загрязнений", 36, 39),
    "F": ("Строительство", 41, 43),
    "G": ("Торговля оптовая и розничная; ремонт автотранспортных средств и мотоциклов", 45, 47),
    "H": ("Транспортировка и хранение", 49, 53),
    "I": ("Деятельность гостиниц и предприятий общественного питания", 55, 56),
    "J": ("Деятельность в области информации и связи", 58, 63),
    "K": ("Деятельность финансовая и страховая", 64, 66),
    "L": ("Деятельность по операциям с недвижимым имуществом", 68, 68),
    "M": ("Деятельность профессиональная, научная и техническая", 69, 75),
    "N": ("Деятельность административная и сопутствующие дополнительные услуги", 77, 82),
    "O": ("Государственное управление и обеспечение военной безопасности; социальное обеспечение", 84, 84),
    "P": ("Образование", 85, 85),
    "Q": ("Деятельность в области здравоохранения и социальных услуг", 86, 88),
    "R": ("Деятельность в области культуры, спорта, организации досуга и развлечений", 90, 93),
    "S": ("Предоставление прочих видов услуг", 94, 96),
    "T": ("Деятельность домашних хозяйств как работодателей; недифференцированная деятельность частных домашних хозяйств", 97, 98),
    "U": ("Деятельность экстерриториальных организаций и органов", 99, 99),
}


# Названия 2-значных классов, которых нет отдельной записью в реестре (в реестре встречаются только их подклассы и ниже).
# Вписаны вручную по ОК 029-2014; в okved2.csv у них name_source = manual.
MANUAL_CLASS_NAMES = {
    "09": "Предоставление услуг в области добычи полезных ископаемых",
    "21": "Производство лекарственных средств и материалов, применяемых в медицинских целях",
    "33": "Ремонт и монтаж машин и оборудования",
    "39": "Предоставление услуг в области ликвидации последствий загрязнений и прочих услуг, связанных с удалением отходов",
    "55": "Деятельность по предоставлению мест для временного проживания",
    "59": "Производство кинофильмов, видеофильмов и телевизионных программ, издание звукозаписей и нот",
    "60": "Деятельность в области телевизионного и радиовещания",
    "61": "Деятельность в сфере телекоммуникаций",
    "74": "Деятельность профессиональная научная и техническая прочая",
    "75": "Деятельность ветеринарная",
    "78": "Деятельность по трудоустройству и подбору персонала",
    "79": "Деятельность туристических агентств и прочих организаций, предоставляющих услуги в сфере туризма",
    "81": "Деятельность по обслуживанию зданий и территорий",
    "82": "Деятельность административно-хозяйственная, вспомогательная деятельность по обеспечению функционирования организации, деятельность по предоставлению прочих вспомогательных услуг для бизнеса, не включенная в другие группировки",
    "84": "Деятельность органов государственного управления по обеспечению военной безопасности, обязательному социальному обеспечению",
    "90": "Деятельность творческая, деятельность в области искусства и организации развлечений",
    "91": "Деятельность библиотек, архивов, музеев и прочих объектов культуры",
    "92": "Деятельность по организации и проведению азартных игр и заключению пари, по организации и проведению лотерей",
    "98": "Деятельность недифференцированная частных домашних хозяйств по производству товаров и предоставлению услуг для собственного потребления",
}


def section_of(code: str) -> str | None:
    try:
        n = int(code[:2])
    except ValueError:
        return None
    for s, (_, a, b) in SECTIONS.items():
        if a <= n <= b:
            return s
    return None


def level_of(code: str) -> str:
    if len(code) in (1,) and code in SECTIONS:
        return "section"
    return {2: "class", 4: "subclass", 5: "group", 7: "subgroup", 8: "type"}.get(len(code), "type")


def _parent_code(code: str) -> str:
    if len(code) == 2:
        return section_of(code) or ""
    if len(code) == 4:
        return code[:2]
    if len(code) == 5:
        return code[:4]
    if len(code) == 7:
        return code[:5]
    return code[:7]


def build(snapshot_names: pd.DataFrame | None = None) -> pd.DataFrame:
    """reference/okved2.csv из названий в реестре МСП (таблица msp_okved_names в data/niches.duckdb)."""
    names = snapshot_names if snapshot_names is not None else store.read("select code, name from msp_okved_names")
    if names.empty:
        raise RuntimeError("нет названий ОКВЭД: сначала разберите реестр МСП (python -m engine.niches.run registry)")
    nm = {str(c): str(n).strip() for c, n in zip(names["code"], names["name"], strict=True) if c and c[0].isdigit()}
    src = {c: "registry" for c in nm}
    for c, n in MANUAL_CLASS_NAMES.items():
        if c not in nm:
            nm[c], src[c] = n, "manual"
    rows = [(s, v[0], "", "section", s, "manual") for s, v in SECTIONS.items()]
    for code in sorted(nm):
        par = _parent_code(code)
        while par and par not in nm and par not in SECTIONS:      # нет промежуточного уровня в реестре – к ближайшему предку
            par = _parent_code(par) if len(par) > 1 else ""
        rows.append((code, nm[code], par, level_of(code), section_of(code) or "", src[code]))
    df = pd.DataFrame(rows, columns=["code", "name", "parent", "level", "section", "name_source"])
    REF.mkdir(exist_ok=True)
    df.to_csv(CSV, index=False, encoding="utf-8")
    snap = store.read("select source_url, snapshot from msp_snapshots order by snapshot desc limit 1")
    meta = {"source": "ФНС России, открытые данные: единый реестр субъектов МСП (КодОКВЭД/НаимОКВЭД, редакция ОКВЭД-2)",
            "source_url": "https://www.nalog.gov.ru/opendata/7707329152-rsmp/",
            "file": snap["source_url"].iloc[0] if len(snap) else "", "snapshot": snap["snapshot"].iloc[0] if len(snap) else "",
            "downloaded": pd.Timestamp.now().date().isoformat(), "rows": int(len(df)),
            "levels": df["level"].value_counts().to_dict(),
            "note": "набор Росстата 7708234640-okvedva: файлы данных отдают 404; названия разделов A–U и 19 классов, которых нет отдельной записью в реестре, вписаны вручную (name_source = manual)"}
    META.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    load.cache_clear()
    return df


@lru_cache(maxsize=1)
def load() -> pd.DataFrame:
    return pd.read_csv(CSV, dtype=str, keep_default_na=False)


@lru_cache(maxsize=1)
def _index() -> dict[str, dict]:
    return {r["code"]: r for r in load().to_dict("records")}


def name(code: str) -> str:
    r = _index().get(code)
    return r["name"] if r else code


def info(code: str) -> dict | None:
    return _index().get(code)


def ancestors(code: str) -> list[str]:
    """Предки от ближайшего к разделу (без самого кода)."""
    out, cur, guard = [], _index().get(code), 0
    while cur and cur["parent"] and guard < 8:
        out.append(cur["parent"])
        cur = _index().get(cur["parent"])
        guard += 1
    return out


def niche_codes() -> list[str]:
    """Ниши для индексов и карты: группы xx.xx (5 знаков). Если у подкласса xx.x нет групп – он сам."""
    df = load()
    groups = set(df.loc[df["level"] == "group", "code"])
    subs = df.loc[df["level"] == "subclass", "code"]
    extra = [c for c in subs if not any(g.startswith(c) for g in groups)]
    return sorted(groups | set(extra))


def niche_of(code: str) -> str:
    """Любой код -> ниша (группа xx.xx), на которую он приходится."""
    c = code.strip()
    if len(c) > 5:
        c = c[:5]
    if c in _index():
        return c
    for a in (c[:4], c[:2]):
        if a in _index():
            return a
    return c


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "build":
        d = build()
        print(len(d), d["level"].value_counts().to_dict())
