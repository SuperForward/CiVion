"""Группы ОКВЭД, которых касается событие: ключевые слова заголовка (сильный сигнал) и сходство e5 с названиями групп
reference/okved2.csv (слабый сигнал, дополняет словарь). Совпадение с бизнесом – по префиксу кода: «47» относится к «47.76»."""

from __future__ import annotations

import re
from functools import lru_cache

import numpy as np
import pandas as pd

from engine.config import DATA_DIR, ROOT, load_config
from engine.events import kinds, text as T

CACHE = DATA_DIR / ".cache" / "okved_e5.npz"


@lru_cache(maxsize=1)
def _kw() -> list[tuple[re.Pattern, list[str]]]:
    return [(re.compile(x["rx"], re.I), [str(c) for c in x["okved"]]) for x in kinds.config().get("okved_keywords", [])]


def by_keywords(title: str) -> list[str]:
    out: list[str] = []
    for rx, codes in _kw():
        if rx.search(title):
            out += [c for c in codes if c not in out]
    return out


@lru_cache(maxsize=1)
def groups() -> pd.DataFrame:
    """Классы (xx) и группы (xx.x) ОКВЭД-2 с названиями."""
    d = pd.read_csv(ROOT / "reference" / "okved2.csv", dtype=str)
    return d[d["level"].isin(["class", "group"])][["code", "name", "level"]].reset_index(drop=True)


@lru_cache(maxsize=1)
def name_of() -> dict[str, str]:
    d = pd.read_csv(ROOT / "reference" / "okved2.csv", dtype=str)
    return dict(zip(d["code"], d["name"], strict=True))


def _group_emb() -> np.ndarray | None:
    g = groups()
    if CACHE.exists():
        try:
            z = np.load(CACHE, allow_pickle=False)
            if int(z["n"]) == len(g):
                return z["emb"].astype(np.float32)
        except Exception:       # noqa: BLE001
            pass
    from engine.news import model as M
    ok, _ = M.available()
    if not ok:
        return None
    emb = M.embed(g["name"].tolist())
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(CACHE, n=len(g), emb=emb.astype(np.float16))
    return emb


def by_similarity(emb: np.ndarray | None, cos: float | None = None, top_k: int | None = None) -> list[list[str]]:
    """По строке эмбеддингов заголовков – до top_k групп с косинусом >= cos (дополняют ключевые слова)."""
    cfg = load_config("events")["okved"]
    cos = cfg["cosine"] if cos is None else cos
    top_k = top_k or cfg["top_k"]
    ge = _group_emb()
    if emb is None or ge is None or len(emb) == 0:
        return [[] for _ in range(0 if emb is None else len(emb))]
    g = groups()
    S = emb @ ge.T
    out = []
    for row in S:
        idx = np.argsort(-row)[:top_k]
        out.append([g["code"].iloc[i] for i in idx if row[i] >= cos])
    return out


def okveds_for(titles: list[str], emb: np.ndarray | None = None) -> tuple[list[list[str]], list[list[str]]]:
    """-> (по словарю, по сходству e5) для каждого заголовка."""
    kw = [by_keywords(T.clean_title(t)) for t in titles]
    sim = by_similarity(emb)
    if len(sim) != len(titles):
        sim = [[] for _ in titles]
    return kw, [[c for c in s if c not in k] for s, k in zip(sim, kw, strict=True)]


def matches(event_code: str, business_code: str | None) -> bool:
    """Код события – префикс кода бизнеса (47 ~ 47.76; 47.7 ~ 47.76) или наоборот (бизнес указан шире события)."""
    if not business_code:
        return False
    b, e = str(business_code).strip(), str(event_code).strip()
    return b.startswith(e) or e.startswith(b)
