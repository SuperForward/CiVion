"""События и новости с влиянием на бизнес (этап 8).

GET /api/events?business_id=&kind=&region=&q=&sort=&cursor=&limit=   лента с постраничной выдачей (курсор)
GET /api/events/{id}?business_id=                                    одно событие: источники, регионы, влияние на бизнес

С business_id – только значимые для бизнеса события с блоком impact («Что это значит для вас»: оценка в ₽ или объяснение);
без него – общая лента классифицированных событий (без «прочего»). Хранятся только заголовки, ссылки и метаданные.
kind – идентификатор вида (key_rate, fx, …, other); region – код региона (reference/regions.csv) или country (общероссийские).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from api.auth import current_user, get_db
from api.businesses import csrf_unsafe, get_business
from db.models import User
from engine.events import kinds, service

router = APIRouter(prefix="/api", tags=["события"], dependencies=[Depends(csrf_unsafe)])


@router.get("/events", summary="Лента событий: фильтры по виду и региону, поиск, курсор")
def events(business_id: int | None = Query(None), kind: str | None = Query(None, max_length=32),
           region: str | None = Query(None, max_length=8), q: str | None = Query(None, max_length=100),
           sort: str = Query("time", pattern="^(time|relevance)$"), cursor: str | None = Query(None, max_length=200),
           limit: int = Query(20, ge=1, le=100), days: int | None = Query(None, ge=1, le=60),
           user: User = Depends(current_user), db: Session = Depends(get_db)):
    if business_id is not None:
        get_business(db, user, business_id)
    if kind and kind not in kinds.kind_ids():
        raise HTTPException(422, "Неизвестный вид события.")
    try:
        return service.feed(db, business_id, kind=kind, region=region, q=q, cursor=cursor, limit=limit, sort=sort, days=days)
    except ValueError:
        raise HTTPException(422, "Некорректный курсор.") from None


@router.get("/events/kinds", summary="Справочник видов событий")
def event_kinds(user: User = Depends(current_user)):
    return {"kinds": [{"id": k, "name": v["name"]} for k, v in kinds.config()["kinds"].items()]}


@router.get("/events/{event_id}", summary="Событие: источники, регионы и влияние на бизнес")
def event(event_id: str, business_id: int | None = Query(None), user: User = Depends(current_user),
          db: Session = Depends(get_db)):
    if business_id is not None:
        get_business(db, user, business_id)
    res = service.get_event(db, event_id, business_id)
    if res is None:
        raise HTTPException(404, "Событие не найдено.")
    return res
