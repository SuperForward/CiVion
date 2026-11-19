"""Бизнесы клиента, профиль, загрузка файлов, шаблоны, прогноз, чувствительность и денежный поток.

Доступ: пользователь видит и меняет только свои бизнесы, админ – все. Демо-бизнес (is_demo) доступен любому вошедшему
пользователю только для чтения. Чужой бизнес отвечает 404 (а не 403), чтобы не подтверждать, что он существует.
Изменяющие запросы требуют заголовок X-Requested-With: civion (CSRF), как и в api/auth.py."""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from functools import lru_cache

import yaml
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.auth import _audit, client_ip, current_user, get_db, require_csrf
from db.models import Business, BusinessProfile, Upload, User
from engine.business import demo as demo_mod
from engine.business import ingest, service, storage
from engine.business.parsers import KIND_NAMES
from engine.business.templates_xlsx import SPECS, build_template
from engine.config import CONFIGS_DIR

log = logging.getLogger("api.business")

SAFE = {"GET", "HEAD", "OPTIONS"}
LEGAL_FORMS = ("ИП", "ООО")
TAX_REGIMES = ("ОСНО", "УСН 6%", "УСН 15%", "АУСН", "ПСН", "НПД")
CCY = ("RUB", "USD", "CNY", "EUR")
COST_KEYS = ("purchases", "logistics", "rent", "payroll", "energy", "other")
SUM_TOL = 0.005


def csrf_unsafe(request: Request) -> None:
    if request.method not in SAFE:
        require_csrf(request)
        service.clear_pulse_cache()          # данные меняются – «Пульс» пересчитается заново


router = APIRouter(prefix="/api", tags=["бизнес"], dependencies=[Depends(csrf_unsafe)])


@lru_cache(maxsize=1)
def cities() -> dict[str, dict]:
    with open(CONFIGS_DIR / "cities.yaml", encoding="utf-8") as f:
        return {c["code"]: c for c in yaml.safe_load(f)["cities"]}


# ---------------------------------------------------------------- доступ

def get_business(db: Session, user: User, business_id: int, write: bool = False) -> Business:
    biz = db.get(Business, business_id)
    if biz is not None:
        if user.role == "admin" or biz.user_id == user.id:
            if write and biz.is_demo and user.role != "admin":
                raise HTTPException(403, "Демо-бизнес нельзя менять: он открыт только для просмотра.")
            return biz
        if biz.is_demo and not write:
            return biz
        if biz.is_demo and write:
            raise HTTPException(403, "Демо-бизнес нельзя менять: он открыт только для просмотра.")
    raise HTTPException(404, "Бизнес не найден.")


# ---------------------------------------------------------------- схемы

class BusinessIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(None, max_length=5000)
    city_id: str | None = None
    legal_form: str | None = None
    tax_regime: str | None = None
    employees: int | None = Field(None, ge=0, le=1_000_000)
    onboarding: dict | None = None
    okved_main: str | None = Field(None, max_length=16)
    okved_extra: list[str] | None = None


class BusinessPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=255)
    description: str | None = Field(None, max_length=5000)
    city_id: str | None = None
    legal_form: str | None = None
    tax_regime: str | None = None
    employees: int | None = Field(None, ge=0, le=1_000_000)
    onboarding: dict | None = None
    okved_main: str | None = Field(None, max_length=16)
    okved_extra: list[str] | None = None


class ProfileIn(BaseModel):
    purchase_ccy: dict[str, float] | None = None
    import_share: float | None = Field(None, ge=0, le=1)
    competitors_import_share: float | None = Field(None, ge=0, le=1)
    cost_shares: dict[str, float] | None = None
    credit: dict | None = None
    cash_balance: float | None = Field(None, ge=-1e12, le=1e12)
    cash_balance_at: date | None = None
    avg_check: float | None = Field(None, ge=0, le=1e9)


def _check_enum(value: str | None, allowed: tuple[str, ...], what: str) -> None:
    if value not in (None, "") and value not in allowed:
        raise HTTPException(422, f"{what}: допустимо {', '.join(allowed)}.")


def _check_shares(d: dict[str, float] | None, keys: tuple[str, ...], what: str) -> dict[str, float] | None:
    if d is None:
        return None
    if not d:
        return {}
    bad = [k for k in d if k not in keys]
    if bad:
        raise HTTPException(422, f"{what}: неизвестные статьи {', '.join(bad)}.")
    if any(v < 0 or v > 1 for v in d.values()):
        raise HTTPException(422, f"{what}: каждая доля от 0 до 100%.")
    if abs(sum(d.values()) - 1.0) > SUM_TOL:
        raise HTTPException(422, f"{what}: доли должны давать в сумме 100% (сейчас {sum(d.values()) * 100:.1f}%).")
    return {k: float(v) for k, v in d.items()}


def _check_okved(okved, code: str | None) -> str | None:
    c = (code or "").strip()
    if not c:
        return None
    if okved.info(c) is None:
        raise HTTPException(422, f"Код ОКВЭД {c} не найден в справочнике.")
    return c


def _apply_business(biz: Business, body: BusinessIn | BusinessPatch, fields: set[str]) -> None:
    if "legal_form" in fields:
        _check_enum(body.legal_form, LEGAL_FORMS, "Форма")
        biz.legal_form = body.legal_form or None
    if "tax_regime" in fields:
        _check_enum(body.tax_regime, TAX_REGIMES, "Налоговый режим")
        biz.tax_regime = body.tax_regime or None
    if "city_id" in fields:
        if body.city_id:
            c = cities().get(body.city_id)
            if c is None:
                raise HTTPException(422, "Город должен быть из списка CiVion.")
            biz.city_id, biz.region_code = c["code"], str(c["region"])
        else:
            biz.city_id = biz.region_code = None
    if "name" in fields and body.name is not None:
        if not body.name.strip():
            raise HTTPException(422, "Название не может быть пустым.")
        biz.name = body.name.strip()
    if "description" in fields:
        biz.description = (body.description or "").strip() or None
    if "employees" in fields:
        biz.employees = body.employees
    if "okved_main" in fields or "okved_extra" in fields:
        from engine.niches import okved
        if "okved_main" in fields:
            biz.okved_main = _check_okved(okved, body.okved_main)
        if "okved_extra" in fields:
            extra = [_check_okved(okved, c) for c in (body.okved_extra or [])][:5]
            biz.okved_extra = [c for c in dict.fromkeys(extra) if c and c != biz.okved_main]
    if "onboarding" in fields and body.onboarding is not None:
        ob = body.onboarding
        step = ob.get("step", (biz.onboarding or {}).get("step", 1))
        if not isinstance(step, int) or not 1 <= step <= 5:
            raise HTTPException(422, "Шаг анкеты – число от 1 до 5.")
        skipped = [s for s in (ob.get("skipped") or []) if isinstance(s, int) and 1 <= s <= 5]
        biz.onboarding = {"step": step, "skipped": sorted(set(skipped)), "done": bool(ob.get("done", False))}


def _profile_out(p: BusinessProfile | None) -> dict:
    if p is None:
        return {"purchase_ccy": {}, "import_share": None, "competitors_import_share": None, "cost_shares": {}, "credit": {},
                "cash_balance": None, "cash_balance_at": None, "avg_check": None}
    f = lambda v: None if v is None else float(v)  # noqa: E731
    return {"purchase_ccy": p.purchase_ccy or {}, "import_share": f(p.import_share),
            "competitors_import_share": f(p.competitors_import_share), "cost_shares": p.cost_shares or {},
            "credit": p.credit or {}, "cash_balance": f(p.cash_balance),
            "cash_balance_at": p.cash_balance_at.isoformat() if p.cash_balance_at else None, "avg_check": f(p.avg_check)}


def _business_out(db: Session, biz: Business, user: User | None = None) -> dict:
    ups = db.scalars(select(Upload).where(Upload.business_id == biz.id)).all()
    return {"id": biz.id, "name": biz.name, "description": biz.description, "city_id": biz.city_id, "region_code": biz.region_code,
            "legal_form": biz.legal_form, "tax_regime": biz.tax_regime, "employees": biz.employees, "okved_main": biz.okved_main, "okved_extra": biz.okved_extra or [],
            "is_demo": bool(biz.is_demo), "read_only": bool(biz.is_demo and not (user and user.role == "admin")),
            "onboarding": biz.onboarding or {"step": 1, "skipped": [], "done": False},
            "created_at": biz.created_at.isoformat() if biz.created_at else None,
            "profile": _profile_out(db.get(BusinessProfile, biz.id)), "uploads_count": len(ups)}


# ---------------------------------------------------------------- справочники

@router.get("/cities", summary="Города CiVion (13 стартовых)")
def list_cities(user: User = Depends(current_user)):
    return {"items": [{"code": c["code"], "name": c["name"], "region": str(c["region"])} for c in cities().values()]}


@router.get("/templates/{kind}.xlsx", summary="Шаблон xlsx: sales, purchases, expenses, staff")
def download_template(kind: str, user: User = Depends(current_user)):
    if kind not in SPECS:
        raise HTTPException(404, "Такого шаблона нет. Доступны: " + ", ".join(SPECS))
    return Response(build_template(kind), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="civion_{kind}.xlsx"',
                             "Cache-Control": "no-store"})


# ---------------------------------------------------------------- бизнесы

@router.get("/businesses", summary="Мои бизнесы (админ видит все)")
def list_businesses(user: User = Depends(current_user), db: Session = Depends(get_db)):
    q = select(Business).where(Business.is_demo.is_(False)).order_by(Business.id)
    if user.role != "admin":
        q = q.where(Business.user_id == user.id)
    return {"items": [_business_out(db, b, user) for b in db.scalars(q)]}


@router.post("/businesses", status_code=201, summary="Создать бизнес")
def create_business(body: BusinessIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if len(db.scalars(select(Business.id).where(Business.user_id == user.id)).all()) >= 20:
        raise HTTPException(422, "Слишком много бизнесов в одном аккаунте (максимум 20).")
    biz = Business(user_id=user.id, name=body.name.strip() or "Мой бизнес", onboarding={"step": 1, "skipped": [], "done": False})
    _apply_business(biz, body, body.model_fields_set - {"name"})
    db.add(biz)
    db.flush()
    _audit(db, "business_create", client_ip(request), user.id, str(biz.id))
    db.commit()
    return _business_out(db, biz, user)


@router.get("/businesses/{business_id}", summary="Бизнес с профилем")
def get_one(business_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _business_out(db, get_business(db, user, business_id), user)


@router.patch("/businesses/{business_id}", summary="Изменить бизнес (поля из тела запроса)")
def patch_business(business_id: int, body: BusinessPatch, user: User = Depends(current_user), db: Session = Depends(get_db)):
    biz = get_business(db, user, business_id, write=True)
    before = (biz.city_id, biz.okved_main)
    tax_before = (biz.legal_form, biz.tax_regime, biz.employees, biz.city_id, biz.okved_main)
    _apply_business(biz, body, body.model_fields_set)
    db.commit()
    if before != (biz.city_id, biz.okved_main):
        _enqueue_forecast(db, biz.id)
    if tax_before != (biz.legal_form, biz.tax_regime, biz.employees, biz.city_id, biz.okved_main):
        from engine.tax import service as tax_service
        tax_service.enqueue_recompute(db, biz.id)
    return _business_out(db, biz, user)


@router.delete("/businesses/{business_id}", summary="Удалить бизнес вместе с данными и файлами")
def delete_business(business_id: int, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    biz = get_business(db, user, business_id, write=True)
    for up in db.scalars(select(Upload).where(Upload.business_id == biz.id)):
        storage.remove(biz.id, up.sha256, storage.ext_of(up.filename))
    from engine.business import store
    _audit(db, "business_delete", client_ip(request), user.id, str(biz.id))
    db.delete(biz)
    db.commit()
    store.clear(business_id)
    return {"ok": True}


def _enqueue_forecast(db: Session, business_id: int) -> None:
    from engine.business import jobs
    jobs.enqueue(db, "business_forecast", {"business_id": business_id}, dedupe=True)


# ---------------------------------------------------------------- профиль

@router.get("/businesses/{business_id}/profile", summary="Профиль бизнеса: закупки, затраты, кредит, остаток денег")
def get_profile(business_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    biz = get_business(db, user, business_id)
    return _profile_out(db.get(BusinessProfile, biz.id))


def _save_profile(business_id: int, body: ProfileIn, user: User, db: Session) -> dict:
    biz = get_business(db, user, business_id, write=True)
    f = body.model_fields_set
    p = db.get(BusinessProfile, biz.id)
    if p is None:
        p = BusinessProfile(business_id=biz.id, purchase_ccy={}, cost_shares={}, credit={})
        db.add(p)
    if "purchase_ccy" in f:
        p.purchase_ccy = {k.upper(): v for k, v in (_check_shares({k.upper(): v for k, v in (body.purchase_ccy or {}).items()},
                                                                   CCY, "Доли валют закупок") or {}).items()}
    if "cost_shares" in f:
        p.cost_shares = _check_shares(body.cost_shares, COST_KEYS, "Структура затрат") or {}
    if "import_share" in f:
        p.import_share = None if body.import_share is None else Decimal(str(round(body.import_share, 4)))
    if "competitors_import_share" in f:
        p.competitors_import_share = (None if body.competitors_import_share is None
                                      else Decimal(str(round(body.competitors_import_share, 4))))
    if "credit" in f:
        cr = body.credit or {}
        if cr:
            try:
                amount = float(cr.get("amount") or 0)
                rate = float(cr.get("rate") or 0)
                term = cr.get("term_months")
                term = int(term) if term not in (None, "", 0) else None
            except (TypeError, ValueError):
                raise HTTPException(422, "Кредит: сумма, ставка и срок должны быть числами.") from None
            if amount < 0 or not 0 <= rate <= 1 or (term is not None and not 1 <= term <= 600):
                raise HTTPException(422, "Кредит: сумма не меньше 0, ставка от 0 до 100% годовых, срок 1–600 мес.")
            cr = {"amount": amount, "rate": rate, "floating": bool(cr.get("floating")), "term_months": term}
        p.credit = cr
    if "cash_balance" in f:
        p.cash_balance = None if body.cash_balance is None else Decimal(str(round(body.cash_balance, 2)))
        if "cash_balance_at" not in f:
            p.cash_balance_at = date.today() if body.cash_balance is not None else None
    if "cash_balance_at" in f:
        p.cash_balance_at = body.cash_balance_at
    if "avg_check" in f:
        p.avg_check = None if body.avg_check is None else Decimal(str(round(body.avg_check, 2)))
    db.commit()
    _enqueue_forecast(db, biz.id)
    return _profile_out(p)


@router.put("/businesses/{business_id}/profile", summary="Сохранить профиль (поля из тела запроса)")
def put_profile(business_id: int, body: ProfileIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _save_profile(business_id, body, user, db)


@router.patch("/businesses/{business_id}/profile", summary="Изменить часть профиля")
def patch_profile(business_id: int, body: ProfileIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _save_profile(business_id, body, user, db)


# ---------------------------------------------------------------- демо

@router.post("/demo", summary="Открыть демо-бизнес (создаётся при первом обращении), только чтение")
def open_demo(user: User = Depends(current_user), db: Session = Depends(get_db)):
    biz = demo_mod.find_demo(db)
    if biz is None:
        demo_mod.ensure_demo()
        biz = demo_mod.find_demo(db)
    if biz is None:
        raise HTTPException(503, "Не удалось подготовить демо. Попробуйте позже.")
    return _business_out(db, biz, user)


# ---------------------------------------------------------------- загрузки

def _upload_out(u: Upload) -> dict:
    return {"id": u.id, "business_id": u.business_id, "kind": u.kind, "kind_name": KIND_NAMES.get(u.kind, u.kind),
            "filename": u.filename, "status": u.status, "rows": u.rows, "errors": u.errors or [], "meta": u.meta or {},
            "size_bytes": u.size_bytes, "uploaded_at": u.uploaded_at.isoformat() if u.uploaded_at else None}


@router.post("/businesses/{business_id}/uploads", status_code=201,
             summary="Загрузить файл (.xlsx, .csv, .txt до 20 МБ); разбор идёт в фоне")
async def upload_file(business_id: int, request: Request, response: Response, file: UploadFile = File(...),
                      kind: str | None = Form(None), user: User = Depends(current_user), db: Session = Depends(get_db)):
    biz = get_business(db, user, business_id, write=True)
    try:
        ingest.validate_file(file.filename or "", 1)           # тип проверяем до чтения тела
        data = await file.read(storage.MAX_BYTES + 1)
        up, dup = ingest.create_upload(db, biz, file.filename or "файл", data, kind)
    except ingest.UploadRejected as e:
        raise HTTPException(e.status, e.message) from None
    _audit(db, "upload_duplicate" if dup else "upload", client_ip(request), user.id, f"{biz.id}:{up.id}")
    db.commit()
    if dup:
        response.status_code = 200
    return {"upload": _upload_out(up), "duplicate": dup}


@router.get("/businesses/{business_id}/uploads", summary="Загрузки бизнеса и статусы разбора")
def list_uploads(business_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    biz = get_business(db, user, business_id)
    ups = db.scalars(select(Upload).where(Upload.business_id == biz.id).order_by(Upload.id.desc())).all()
    return {"items": [_upload_out(u) for u in ups]}


def _get_upload(db: Session, biz: Business, upload_id: int) -> Upload:
    up = db.get(Upload, upload_id)
    if up is None or up.business_id != biz.id:
        raise HTTPException(404, "Загрузка не найдена.")
    return up


@router.get("/businesses/{business_id}/uploads/{upload_id}", summary="Одна загрузка")
def get_upload(business_id: int, upload_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    biz = get_business(db, user, business_id)
    return _upload_out(_get_upload(db, biz, upload_id))


@router.delete("/businesses/{business_id}/uploads/{upload_id}", summary="Удалить загрузку: ряды и файл удаляются")
def delete_upload(business_id: int, upload_id: int, request: Request, user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    biz = get_business(db, user, business_id, write=True)
    up = _get_upload(db, biz, upload_id)
    _audit(db, "upload_delete", client_ip(request), user.id, f"{biz.id}:{up.id}")
    ingest.delete_upload(db, up)
    return {"ok": True}


# ---------------------------------------------------------------- расчёты

@router.get("/businesses/{business_id}/forecast", summary="Прогноз выручки и маржи P10 / P50 / P90")
def forecast(business_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return service.get_forecast(db, get_business(db, user, business_id))


@router.get("/businesses/{business_id}/sensitivity", summary="Влияние курса, ставки, топлива, инфляции и зарплат на маржу, ₽")
def sensitivity(business_id: int, usd: float | None = Query(None, gt=0, lt=10000), cny: float | None = Query(None, gt=0, lt=10000),
                eur: float | None = Query(None, gt=0, lt=10000), key_rate: float | None = Query(None, ge=0, le=100),
                brent: float | None = Query(None, gt=0, lt=1000), user: User = Depends(current_user), db: Session = Depends(get_db)):
    wf = {"usd": usd, "cny": cny, "eur": eur, "key_rate": key_rate, "brent": brent}
    return service.get_sensitivity(db, get_business(db, user, business_id), {k: v for k, v in wf.items() if v is not None})


@router.get("/businesses/{business_id}/cashflow", summary="Денежный поток: Монте-Карло, вероятность кассового разрыва")
def cashflow(business_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return service.get_cashflow(db, get_business(db, user, business_id))


@router.get("/businesses/{business_id}/pulse", summary="Сводка для «Пульса бизнеса»")
def pulse(business_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return service.get_pulse(db, get_business(db, user, business_id))
