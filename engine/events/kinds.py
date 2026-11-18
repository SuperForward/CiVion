"""Типы событий и правила знака, силы и величины сдвига по заголовку (configs/event_kinds.yaml).

Знак (+1 / −1 / 0) – типичное влияние на малый бизнес: ставка вверх – минус, ставка вниз – плюс, меры поддержки – плюс.
Сила 1–3: 1 – локальное или мелкое, 2 – заметное (сдвиг фактора, ЧС с пострадавшими, новое требование), 3 – крупное
(резкий сдвиг, рекорд, режим ЧС, решение по ставке). Всё правилами по словарям направления, без обучения: каждое решение
можно проверить глазами, и оно воспроизводимо.
"""

from __future__ import annotations

import re
from functools import lru_cache

from engine.config import load_config


@lru_cache(maxsize=1)
def config() -> dict:
    return load_config("event_kinds")


def kind_ids() -> list[str]:
    return list(config()["kinds"])


def kind_name(kind: str) -> str:
    return config()["kinds"].get(kind, {}).get("name", kind)


@lru_cache(maxsize=1)
def _lex() -> dict[str, re.Pattern | None]:
    out = {}
    for k, v in config()["kinds"].items():
        pats = v.get("lexicon") or []
        out[k] = re.compile("|".join(f"(?:{p})" for p in pats), re.I) if pats else None
    return out


def lexicon_counts(text: str) -> dict[str, int]:
    return {k: (len(rx.findall(text)) if rx else 0) for k, rx in _lex().items()}


@lru_cache(maxsize=1)
def _dir() -> dict[str, re.Pattern]:
    d = config()["direction"]
    return {k: re.compile("|".join(v), re.I) for k, v in d.items()}


@lru_cache(maxsize=1)
def _strong() -> re.Pattern:
    return re.compile("|".join(config()["strong"]), re.I)


def direction(text: str) -> str | None:
    """«up» / «down» по первому встреченному слову направления (рост, снижение…); None – не определено."""
    up, down = _dir()["up"].search(text), _dir()["down"].search(text)
    if up and down:
        return "up" if up.start() < down.start() else "down"
    return "up" if up else ("down" if down else None)


_NUM = r"(\d+(?:[.,]\d+)?)"
_PP = re.compile(_NUM + r"\s*п\.?\s*п", re.I)
_PCT = re.compile(r"(на|до|составил\w*|составит)?\s*" + _NUM + r"\s*(?:%|процент)", re.I)
_LEVEL = re.compile(r"(?:до|на уровне|составил\w*)\s+" + _NUM + r"\s*(?:руб|₽|долл|\$)", re.I)


def _f(s: str) -> float:
    return float(s.replace(",", "."))


def magnitude(text: str) -> dict:
    """Числа из заголовка: {pp, pct, pct_is_change, level}. Пусто, если чисел нет."""
    out: dict = {}
    m = _PP.search(text)
    if m:
        out["pp"] = _f(m.group(1))
    m = _PCT.search(text)
    if m:
        out["pct"] = _f(m.group(2))
        out["pct_is_change"] = (m.group(1) or "").lower() == "на"
    m = _LEVEL.search(text)
    if m:
        out["level"] = _f(m.group(1))
    return out


_DAMAGE = re.compile(r"пострадал|погиб|пожар|аварий|атак|обстрел|удар|отключен|обесточ|приостанов|ограничен|пробк|ДТП|жертв|ЧС\b|"
                     r"режим\w* чрезвычайн|подтоплен|эвакуац|затоплен", re.I)
_RUBLE = re.compile(r"курс\w* рубл|эффективн\w* курс\w* рубл|рубл[ья]\w* (?:укреп|вырос|подорож)|рубль\b.*\b(?:укреп|вырос)", re.I)
_FX_DOWN_RUB = re.compile(r"рубл\w* (?:ослаб|подешев|упал|обесцен)", re.I)
_BAN = re.compile(r"санкц\w* против российск\w* (?:банк|кредит|НПЗ|компан|предприят)|против российск\w* (?:банк|НПЗ|кредит)", re.I)


PRICE_WORDS = re.compile(r"стоимост|\bцен[аыуе]\b|тариф|подорож|подешев|бензин|дизел|топлив|нефт|Brent|Брент|горюч", re.I)


def sign(kind: str, text: str) -> int:
    d = direction(text)
    burden = bool(_dir()["burden"].search(text))
    relief = bool(_dir()["relief"].search(text))
    if kind == "key_rate":
        return -1 if d == "up" else (1 if d == "down" else 0)
    if kind == "fx":
        if _FX_DOWN_RUB.search(text):
            return -1
        if _RUBLE.search(text):
            return 1 if d == "up" else (-1 if d == "down" else 0)
        return -1 if d == "up" else (1 if d == "down" else 0)
    if kind in ("inflation", "tariffs"):
        return -1 if d == "up" else (1 if d == "down" else 0)
    if kind == "tax_law":
        if relief and not burden:
            return 1
        return -1 if (burden or d == "up") else 0
    if kind == "fuel_logistics":
        if burden or (d == "up" and PRICE_WORDS.search(text)) or re.search(r"подорвал|взрыв|удар по|атак", text, re.I):
            return -1
        return 1 if (d == "down" or relief) else 0
    if kind == "import_sanctions":
        return -1 if _BAN.search(text) else 0
    if kind == "regulation":
        if burden and not relief:
            return -1
        return 1 if relief and not burden else 0
    if kind == "demand":
        return 1 if d == "up" else (-1 if d == "down" else 0)
    if kind == "sme_support":
        return -1 if burden and not relief else 1
    if kind == "emergency":
        return -1 if _DAMAGE.search(text) else 0
    return 0


def strength(kind: str, text: str, sgn: int) -> int:
    """1–3 (0 для «прочее»)."""
    if kind == "other":
        return 0
    s = 1
    mag = magnitude(text)
    strong = bool(_strong().search(text))
    if kind == "key_rate" and re.search(r"ключев", text, re.I) and direction(text):
        s = 2
    if kind == "emergency" and sgn < 0 and re.search(r"пострадал|погиб|жертв|ЧС|чрезвычайн|эвакуац|предприят|газопровод|инфраструктур", text, re.I):
        s = 2
    if kind in ("inflation", "tariffs", "fuel_logistics", "demand", "regulation", "tax_law", "sme_support", "labor", "fx") and sgn != 0:
        s = 2 if (mag.get("pct", 0) >= 10 or mag.get("pp", 0) >= 1 or strong or kind == "tax_law") else 1
    if strong and s >= 2:
        s = 3 if (kind in ("key_rate", "emergency", "fuel_logistics") or mag.get("pct", 0) >= 20) else s
    if kind == "inflation" and mag.get("pct", 0) >= 7 and sgn < 0:
        s = max(s, 2)
    return min(3, s)


def fx_direction(text: str) -> str | None:
    """Куда пошла иностранная валюта: «up» – дорожает (рубль слабеет), «down» – дешевеет. «Рубль укрепился» = валюта вниз."""
    d = direction(text)
    if _FX_DOWN_RUB.search(text):
        return "up"
    if _RUBLE.search(text):
        return {"up": "down", "down": "up"}.get(d)
    return d
