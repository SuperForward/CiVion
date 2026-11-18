"""Ниши: подбор ОКВЭД по описанию, карточка ниши, карта ниш (этап 6). Доступ – вошедшему пользователю.

POST /api/niches/match           {text} -> топ-5 кодов ОКВЭД с названиями и оценками (лексика + эмбеддинги e5)
GET  /api/niches/map?city=       все ниши города с индексами (для диаграммы рассеяния)
GET  /api/niches/{okved}?city=   карточка: индексы, сезонность, смежные ниши, конкуренция, источники
Таблицы ниш лежат в data/niches.duckdb (отдельный файл, переживает публикацию рядов): пустых данных нет –
ответ честно говорит, какой шаг пересчитать."""

from __future__ import annotations

import json
import logging
from datetime import date
from functools import lru_cache

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from api.auth import current_user, get_db
from api.businesses import cities, csrf_unsafe, get_business
from db.models import BusinessProfile, User
from engine.niches import adjacency, competition, indices, links, match, okved, season, store

log = logging.getLogger("api.niches")
router = APIRouter(prefix="/api", tags=["ниши"], dependencies=[Depends(csrf_unsafe)])
DEFAULT_CITY = "moscow"
INDEX_NAMES = {"demand": "Спрос", "margin_pressure": "Давление на маржу", "competition": "Конкуренция",
               "pricing_window": "Окно ценового манёвра", "season_phase": "Фаза сезона"}


class MatchIn(BaseModel):
    text: str = Field(min_length=2, max_length=2000)


def _city(city: str | None) -> str:
    c = city or DEFAULT_CITY
    if c not in cities():
        raise HTTPException(422, "Город должен быть из списка CiVion.")
    return c


def _check_code(code: str) -> str:
    info = okved.info(code.strip())
    if info is None:
        raise HTTPException(404, "Такого кода ОКВЭД нет в справочнике.")
    return okved.niche_of(code.strip())


@router.post("/niches/match", summary="Подобрать ОКВЭД по описанию бизнеса своими словами: топ-5")
def niches_match(body: MatchIn, user: User = Depends(current_user)):
    r = match.match(body.text, k=5)
    return {"mode": r["mode"], "items": [{"okved": i["okved"], "name": i["name"], "label": adjacency.label(i["okved"]),
                                          "score": i["score"], "matched": i["matched"]} for i in r["items"]]}


@lru_cache(maxsize=64)
def _map_cached(city: str, stamp: float) -> list[dict]:
    idx = store.read("select okved, index_id, value from niche_index where city_id = ?", [city])
    if idx.empty:
        return []
    wide = idx.pivot(index="okved", columns="index_id", values="value")
    comp = store.read("select okved, n, density, percentile from niche_competition where city_id = ?", [city])
    comp = comp.set_index("okved") if not comp.empty else pd.DataFrame(columns=["n", "density", "percentile"])
    out = []
    for code, r in wide.iterrows():
        if code not in comp.index:
            continue                         # без реестра МСП точка на карте ничего не значит
        c = comp.loc[code]
        if c["n"] < 20:
            continue
        out.append({"okved": code, "name": okved.name(code), "label": adjacency.label(code), "terms": adjacency.search_terms(code), "section": (okved.info(code) or {}).get("section", ""),
                    "demand": float(r.get("demand", 50)), "margin_pressure": float(r.get("margin_pressure", 50)),
                    "competition": float(r.get("competition", 50)), "pricing_window": float(r.get("pricing_window", 50)),
                    "season_phase": float(r.get("season_phase", 50)), "count": int(c["n"]), "per_10k": round(float(c["density"]), 2)})
    return out


@router.get("/niches/map", summary="Карта ниш города: индексы всех ниш (диаграмма спрос × давление на маржу, пузырь – конкуренция)")
def niches_map(city: str | None = Query(None), user: User = Depends(current_user)):
    c = _city(city)
    p = store.db_path()
    items = _map_cached(c, p.stat().st_mtime if p.exists() else 0.0)
    return {"city": c, "city_name": cities()[c]["name"], "items": items, "empty": not items,
            "hint": "Данные ниш ещё не рассчитаны: python -m engine.niches.run nightly" if not items else None}


def _events_for(niche: str) -> list[dict]:
    cfg = season._events_cfg()
    keys = [k for k in cfg["niches"] if niche.startswith(k)]
    if not keys:
        return []
    key = max(keys, key=len)
    out = []
    for rule in cfg["niches"][key]["rules"]:
        ev = cfg["events"][rule["event"]]
        out.append({"id": rule["event"], "name": ev["name"], "months": [int(m) for m in ev["months"]], "uplift": rule["uplift"]})
    return out


@router.get("/niches/{code}", summary="Карточка ниши: индексы, сезонность, смежные ниши, конкуренция, источники")
def niche_card(code: str, city: str | None = Query(None), business_id: int | None = Query(None), user: User = Depends(current_user),
               db: Session = Depends(get_db)):
    niche = _check_code(code)
    c = _city(city)
    prof = season.profile(niche, c)
    idx = indices.get(niche, c)
    link = links.link_for(niche)
    cur_month = date.today().month
    info = okved.info(niche)
    card = {
        "okved": niche, "name": okved.name(niche), "label": adjacency.label(niche), "section": info["section"],
        "section_name": okved.SECTIONS[info["section"]][0] if info["section"] in okved.SECTIONS else "",
        "city": c, "city_name": cities()[c]["name"], "current_month": cur_month,
        "indices": [{"id": i, "name": INDEX_NAMES[i], **idx[i]} for i in indices.INDEX_IDS if i in idx],
        "seasonality": {**prof.to_dict(), "flat": prof.is_flat, "events": _events_for(niche)},
        "adjacent": adjacency.adjacent(niche),
        "competition": competition.get(niche, c),
        "links": None if link is None else {"sber_category": link.sber_category, "sber_category_name": links.SBER[link.sber_category],
                                           "cpi_output": list(link.cpi_output), "cpi_input": list(link.cpi_input), "costs": link.costs,
                                           "import_intensity": link.import_intensity, "justification": link.justification},
        "computed": bool(idx),
        "hint": None if idx else "Индексы ниши ещё не рассчитаны: python -m engine.niches.run nightly",
    }
    if business_id is not None and idx.get("pricing_window"):
        card["pricing_window_personal"] = _personal_window(db, business_id, user, idx["pricing_window"], niche, c)
    return card


def _personal_window(db: Session, business_id: int, user: User, base: dict, niche: str, city: str) -> dict | None:
    """Окно ценового манёвра с поправкой на импорт бизнеса и конкурентов: (доля импорта конкурентов − своя) × рост курса."""
    d = store.read("select details from niche_index where okved = ? and city_id = ? and index_id = 'pricing_window'", [niche, city])
    if d.empty:
        return None
    det = json.loads(d["details"].iloc[0] or "{}")
    fx12 = det.get("fx12")
    biz = get_business(db, user, business_id)
    p = db.get(BusinessProfile, biz.id)
    own, comp = (p.import_share if p else None), (p.competitors_import_share if p else None)
    if fx12 is None or own is None or comp is None:
        return None
    delta = 300 * (float(comp) - float(own)) * float(fx12)
    return {"value": round(max(0.0, min(100.0, base["value"] + delta)), 1),
            "explanation": f"с поправкой на ваш импорт ({float(own):.0%}) и импорт конкурентов ({float(comp):.0%}) при курсе {fx12:+.1%} за 12 мес."}
