"""Сборка ленты событий: сбор из источников -> склейка дублей -> тип, регионы, ОКВЭД, знак, сила -> таблица events.

Запуск: python -m engine.jobs.build_events   (шаг build_events конвейера, группа data, раз в час по свежести RSS).
Отчёт о сборке (сколько собрано по источникам, сколько после склейки, примеры склеек): reports/events/build.json.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime

import numpy as np
import pandas as pd

from engine.config import REPORTS_DIR, load_config
from engine.events import classify as C
from engine.events import collect, dedup, kinds, okved, regions, store
from engine.events import text as T

log = logging.getLogger("events.build")

_CCY = (("cny", re.compile(r"юан", re.I)), ("eur", re.compile(r"\bевро\b", re.I)), ("usd", re.compile(r"доллар|\$|USD", re.I)))


def currency_of(text: str) -> str | None:
    for c, rx in _CCY:
        if rx.search(text):
            return c
    return None


def factor_of(kind: str, text: str) -> str | None:
    f = kinds.config()["kinds"][kind].get("factor")
    if kind == "fx":
        return "fx:" + (currency_of(text) or "usd")
    if kind == "import_sanctions":
        return None            # санкции сами по себе не количественный фактор; влияние – через курс и цены, если они названы
    if kind == "inflation" and not re.search(r"инфляц|ИПЦ|потребительск\w* цен", text, re.I):
        return None            # цена конкретного товара – не общий ИПЦ
    return f


def enrich(df: pd.DataFrame, emb: np.ndarray | None) -> pd.DataFrame:
    """Добавить вид, вероятность, регионы, ОКВЭД, знак, силу, уверенность, фактор и величину сдвига."""
    titles = df["title"].tolist()
    preds = C.classify(titles, emb)
    kw, sim = okved.okveds_for(titles, emb)
    rows = []
    for t, p, k_ok, s_ok in zip(titles, preds, kw, sim, strict=True):
        sg = kinds.sign(p.kind, t)
        mag = kinds.magnitude(t)
        d = kinds.direction(t)
        if d:
            mag["direction"] = d
        cur = currency_of(t)
        if cur and p.kind in ("fx", "import_sanctions"):
            mag["currency"] = cur
        rows.append({"kind": p.kind, "kind_prob": round(p.prob, 4), "regions": regions.find_regions(t), "okveds": k_ok,
                     "okveds_sim": s_ok, "sign": sg, "strength": kinds.strength(p.kind, t, sg),
                     "factor": factor_of(p.kind, t), "magnitude": mag})
    x = pd.DataFrame(rows, index=df.index)
    out = pd.concat([df, x], axis=1)
    out["confidence"] = [round(min(1.0, float(p) + 0.03 * (int(n) - 1)), 4) for p, n in zip(out["kind_prob"], out["n_sources"], strict=True)]
    return out


def build(days: int | None = None, write: bool = True, now: datetime | None = None) -> dict:
    cfg = load_config("events")
    days = days or int(cfg["window_days"])
    raw, rep = collect.collect_all(days, now)
    result: dict = {"built_at": (now or datetime.now(UTC)).isoformat(), "window_days": days, "collected": rep,
                    "raw_items": int(len(raw))}
    if raw.empty:
        result.update({"events": 0, "note": "нет данных ни в одном источнике"})
        if write:
            _report(result)
        return result
    raw = raw.assign(title=raw["title"].map(T.clean_title))
    emb = T.embed(raw["title"].tolist())
    merged = dedup.merge(raw, emb)
    # эмбеддинги строк после склейки – из кэша (заголовок -> вектор), пересчёта нет
    emb2 = T.embed(merged["title"].tolist()) if emb is not None else None
    ev = enrich(merged, emb2)
    by_src_raw = raw["source"].value_counts()
    by_src_after = ev["source"].value_counts()
    multi = ev[ev["n_sources"] > 1].sort_values(["n_sources", "published_at"], ascending=[False, False])
    result.update({
        "events": int(len(ev)), "duplicates_merged": int(len(raw) - len(ev)),
        "distinct_titles_raw": int(raw["title"].nunique()),
        "per_source": {s: {"collected": int(by_src_raw.get(s, 0)), "kept_as_first": int(by_src_after.get(s, 0))} for s in by_src_raw.index},
        "multi_source_events": int(len(multi)),
        "kind_counts": {k: int(v) for k, v in ev["kind"].value_counts().items()},
        "with_region": int((ev["regions"].map(len) > 0).sum()),
        "with_okved": int((ev["okveds"].map(len) > 0).sum()),
        "e5": emb is not None,
        "dedup_examples": [
            {"title": r.title, "first_source": r.source, "first_published": r.published_at.isoformat(), "url": r.url,
             "also_in": [{"source": a["source"], "title": a["title"], "url": a["url"], "published_at": a["published_at"]} for a in r.also_in]}
            for r in multi.head(5).itertuples()],
    })
    if write:
        store.save_events(ev)
        _report(result)
    log.info("build_events  raw=%s events=%s merged=%s", result["raw_items"], result["events"], result["duplicates_merged"])
    return result


def _report(result: dict) -> None:
    out = REPORTS_DIR / "events"
    out.mkdir(parents=True, exist_ok=True)
    (out / "build.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
