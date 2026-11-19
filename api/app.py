"""Веб-API CiVion: REST поверх engine/app_service (прогнозы, модели, детекторы сдвигов).

Запуск:  python -m api            (http://127.0.0.1:8000, документация – /docs)
         python -m api --host 0.0.0.0 --port 8000 --allow-write

Данные – те же функции app_service, что и в старом проекте. Запись (ручной пересчёт,
автообновление) по умолчанию выключена: сервер только читает. Включается флагом
--allow-write – для своего компьютера, не для публичного адреса.
Веб-интерфейс (Next.js) появится на этапе 4.
"""
import json
import logging
import os
import threading
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from engine import app_service as svc
import structlog

from api.account import router as account_router
from api.admin import router as admin_router
from api.advice import router as advice_router
from api.auth import router as auth_router, router_read as auth_router_read
from api.businesses import router as business_router
from api.events import router as events_router
from api.help import router as help_router
from api.niches import router as niches_router
from api.notifications import router as notifications_router
from api.notifications import unsafe as notifications_unsafe_router
from api.reports import router as reports_router
from api.taxes import router as taxes_router

from engine.config import APP_NAME

log = logging.getLogger("api")
access_log = structlog.get_logger("api.access")
WRITE = os.environ.get("CIVION_ALLOW_WRITE") == "1"

@asynccontextmanager
async def _lifespan(_app):
    from engine.logs import setup_logging
    setup_logging("api", console_level=logging.INFO)      # идемпотентно; нужно дочерним процессам при --workers N
    # данные грузятся в фоне при запуске сервера, а не на первом запросе страницы
    threading.Thread(target=svc.warm, name="warm", daemon=True).start()
    stop = threading.Event()
    if os.environ.get("CIVION_INLINE_JOBS") == "1":
        # разработка и e2e: очередь задач разбирается потоком внутри API (в проде – отдельный процесс: python -m worker jobs)
        from engine.business import jobs
        threading.Thread(target=jobs.loop, kwargs={"poll": 0.5, "stop": stop, "nightly": False}, name="jobs", daemon=True).start()
    try:
        yield
    finally:
        stop.set()


app = FastAPI(
    lifespan=_lifespan,
    title=f"{APP_NAME} API",
    version="1.0",
    description=("Прогноз безналичных потребительских расходов по муниципалитетам и обнаружение "
                 "структурных сдвигов. Данные: СберИндекс, Росстат, ЦБ; прогнозы и детекторы "
                 "считает воркер (data/sberindex.duckdb). Только чтение, если сервер запущен "
                 "без --allow-write."),
)


app.include_router(auth_router)
app.include_router(auth_router_read)
app.include_router(business_router)
app.include_router(niches_router)
app.include_router(taxes_router)
app.include_router(events_router)
app.include_router(advice_router)
app.include_router(account_router)
app.include_router(admin_router)
app.include_router(notifications_router)
app.include_router(notifications_unsafe_router)
app.include_router(reports_router)
app.include_router(help_router)

_FRESH = {"at": None, "checked": 0.0}


def _ensure_fresh() -> None:
    """Кэш app_service – в памяти процесса сервера. Воркер мог опубликовать
    новые данные, пока сервер работал, а страницу открыли уже после этого:
    её сверка даты публикации изменения не увидит. Поэтому сверяет сам сервер
    (не чаще раза в 10 с) и при новой публикации перечитывает данные."""
    now = time.monotonic()
    if now - _FRESH["checked"] < 10:
        return
    _FRESH["checked"] = now
    at = svc.store.published_at()
    if _FRESH["at"] is not None and at != _FRESH["at"]:
        log.info("web_reload  новая публикация %s (была %s)", at, _FRESH["at"])
        svc.reload()
    _FRESH["at"] = at


def _json(fn, *args):
    """Ответ функции app_service как JSON; ошибка – {"error": …}, как в приложении."""
    t0 = time.perf_counter()
    _ensure_fresh()
    try:
        data = fn(*args)
        body = json.dumps(data, ensure_ascii=False, allow_nan=False)
    except svc.NoData as e:
        return JSONResponse({"error": str(e)}, status_code=503)
    except Exception as e:  # noqa: BLE001
        log.exception("web_api_failed  %s args=%s", fn.__name__, args)
        return JSONResponse({"error": f"{type(e).__name__}: {e}"}, status_code=500)
    ms = (time.perf_counter() - t0) * 1000
    slow = ms > 1000                 # как в приложении: медленный запрос – WARNING
    log.log(logging.WARNING if slow else logging.INFO, "web_api  %s args=%s bytes=%d%s", fn.__name__, args,
            len(body), "  МЕДЛЕННО" if slow else "", extra={"elapsed_ms": ms})
    return Response(content=body, media_type="application/json")   # уже готовый JSON, без повторной сериализации


# ---------------------------------------------------------------- чтение

@app.get("/api/summary", tags=["сводка"], summary="Ключевые цифры: МО, период, лучшая модель, выигрыш у Prophet")
def summary():
    return _json(svc.summary)


@app.get("/api/mo", tags=["МО"], summary="Поиск МО по названию или региону")
def search_mo(query: str = Query("", description="часть названия МО или региона")):
    return _json(svc.search_mo, query)


@app.get("/api/mo/{oktmo}", tags=["МО"], summary="Карточка МО: ряды расходов, события, кандидаты в шоки")
def mo_detail(oktmo: str):
    return _json(svc.mo_detail, oktmo)


@app.get("/api/mo/{oktmo}/forecast", tags=["МО"], summary="Прогнозы всех моделей по окнам backtest")
def mo_forecast(oktmo: str):
    return _json(svc.mo_forecast, oktmo)


@app.get("/api/export/{kind}", tags=["выгрузка"], summary="Таблица для выгрузки в CSV: {filename, csv}")
def export(kind: str, oktmo: str = Query("", description="ОКТМО – для forecast_mo")):
    return _json(svc.export_csv, kind, oktmo)


@app.get("/api/models", tags=["модели"], summary="Сравнение моделей прогноза (MAE, WAPE, R², оценка без подбора)")
def models():
    return _json(svc.model_metrics)


@app.get("/api/models/worst", tags=["модели"], summary="МО с наибольшей ошибкой модели")
def worst(model: str = Query("", description="код модели; пусто – лучшая")):
    return _json(svc.worst_mo, model)


@app.get("/api/horizons", tags=["модели"], summary="Точность на горизонтах 1, 3, 6, 12 месяцев")
def horizons():
    return _json(svc.horizons_overview)


@app.get("/api/shocks", tags=["шоки"], summary="Задокументированные события и кандидаты в шоки")
def shocks(type: str = "", year: int = 0, caution: bool = False):  # noqa: A002
    return _json(svc.shocks_overview, type, year, caution)


@app.get("/api/cpd", tags=["сдвиги"], summary="Сравнение детекторов сдвигов и МО с тревогами")
def cpd():
    return _json(svc.cpd_overview)


@app.get("/api/cpd/{oktmo}", tags=["сдвиги"], summary="Сигнал лучшего детектора по МО")
def cpd_mo(oktmo: str):
    return _json(svc.cpd_mo, oktmo)


@app.get("/api/news", tags=["новости"], summary="Новости о шоках: итоги проверки и лента (для МО – его и региона)")
def news(oktmo: str = Query("", description="ОКТМО; пусто – все")):
    return _json(svc.news_overview, oktmo)


@app.get("/api/results", tags=["результаты"], summary="Выводы, ограничения, воспроизводимость")
def results():
    return _json(svc.results_overview)


# ---------------------------------------------------------------- макропрогнозы (этап 3)

_MACRO_CACHE: dict[tuple, tuple[float, str]] = {}
MACRO_TTL = 60.0          # макроданные меняются раз в часы: каждое чтение открывало DuckDB (до 170 мс под нагрузкой)


def _macro(fn, *args, **kw):
    """Ответ функции engine.macro.serve как JSON; нет цели или региона – 404 с {"error": …}. Успешные ответы кэшируются на 60 с."""
    from engine.macro import serve
    key = (getattr(fn, "__name__", str(fn)), args, tuple(sorted(kw.items())))
    hit = _MACRO_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < MACRO_TTL:
        return Response(content=hit[1], media_type="application/json")
    try:
        body = json.dumps(fn(*args, **kw), ensure_ascii=False, allow_nan=False)
        if len(_MACRO_CACHE) > 300:
            _MACRO_CACHE.clear()
        _MACRO_CACHE[key] = (time.monotonic(), body)
    except serve.NotFound as e:
        return JSONResponse({"error": str(e)}, status_code=404)
    except Exception as e:  # noqa: BLE001
        log.exception("macro_api_failed  %s args=%s", getattr(fn, "__name__", fn), args)
        return JSONResponse({"error": f"{type(e).__name__}: {e}"}, status_code=500)
    return Response(content=body, media_type="application/json")


@app.get("/api/macro/targets", tags=["макро"], summary="Цели макропрогноза: название, уровень, последний период, свежесть")
def macro_targets():
    from engine.macro import serve
    return _macro(serve.targets)


@app.get("/api/macro/forecast/{target_id}", tags=["макро"],
         summary="Прогноз цели: история, P10/P50/P90, метрики моделей, источник и дата обновления")
def macro_forecast(target_id: str, entity: str = Query(None, description="код региона (ОКАТО); для страны не нужен")):
    from engine.macro import serve
    return _macro(serve.forecast, target_id, entity)


@app.get("/api/macro/scenarios/{target_id}", tags=["макро"],
         summary="Сценарии (низкий / базовый / высокий) для key_rate, usd, cny, eur, brent – не прогноз")
def macro_scenarios(target_id: str):
    from engine.macro import serve
    return _macro(serve.scenarios, target_id)


@app.get("/api/macro/entities/{target_id}", tags=["макро"], summary="Регионы, по которым есть данные цели")
def macro_entities(target_id: str):
    from engine.macro import serve
    return _macro(serve.entity_list, target_id)


@app.get("/api/status", tags=["данные"], summary="Состояние данных и воркера")
def status():
    resp = _json(svc.data_status)
    if resp.status_code == 200:
        data = json.loads(resp.body)
        data["read_only"] = not WRITE
        return JSONResponse(data)
    return resp


# ---------------------------------------------------------------- запись

def _guard():
    if not WRITE:
        raise HTTPException(status_code=403, detail="сервер запущен только для чтения (--allow-write выключен)")


@app.post("/api/recalc/{mode}", tags=["данные"], summary="Запустить пересчёт (только с --allow-write)")
def recalc(mode: str):
    _guard()
    return _json(svc.recalc_start, mode, "web")


@app.post("/api/reload", tags=["данные"], summary="Перечитать опубликованные данные")
def reload():
    return _json(svc.reload)


@app.post("/api/auto-update", tags=["данные"], summary="Такт автообновления (только с --allow-write)")
def auto_update():
    if not WRITE:
        return JSONResponse({"action": "off"})
    return _json(svc.auto_update_tick)


@app.post("/api/log", include_in_schema=False)
async def js_log(request: Request):
    """Ошибки и события интерфейса в браузере – в ui.log, как у приложения."""
    try:
        d = await request.json()
        level = getattr(logging, str(d.get("level", "info")).upper(), logging.INFO)
        log.log(level, "web_js  %s", str(d.get("message", ""))[:2000])
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True}


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    fields = ", ".join(sorted({str(e["loc"][-1]) for e in exc.errors() if e.get("loc")}))
    return JSONResponse({"error": f"Проверьте введённые данные{f' (поля: {fields})' if fields else ''}."}, status_code=422)


@app.exception_handler(StarletteHTTPException)
async def not_found(request: Request, exc: StarletteHTTPException):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)


# ---------------------------------------------------------------- служебное

DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")


def _security_headers(request: Request, resp: Response) -> None:
    """Заголовки безопасности API: ответы – JSON и файлы, встраивать их никуда не нужно. HSTS – только в проде (CIVION_ENV=prod)."""
    h = resp.headers
    h["X-Content-Type-Options"] = "nosniff"
    h["X-Frame-Options"] = "DENY"
    h["Referrer-Policy"] = "strict-origin-when-cross-origin"
    h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
    if request.url.path not in DOCS_PATHS:
        h["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
    if os.environ.get("CIVION_ENV", "dev").lower() == "prod":
        h["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"


@app.middleware("http")
async def request_context(request: Request, call_next):
    """request_id (uuid4) – в контекст логов, в заголовок X-Request-ID; метод, путь, статус, время – в лог."""
    request_id = str(uuid.uuid4())
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=request_id)
    t0 = time.perf_counter()
    status = 500
    try:
        resp = await call_next(request)
        status = resp.status_code
        resp.headers["X-Request-ID"] = request_id
        _security_headers(request, resp)
        return resp
    except Exception:
        access_log.exception("request_failed", method=request.method, path=request.url.path)
        raise
    finally:
        access_log.info("request", method=request.method, path=request.url.path, status=status,
                        duration_ms=round((time.perf_counter() - t0) * 1000, 1))
        structlog.contextvars.clear_contextvars()


@app.get("/health", tags=["служебное"], summary="Проверка работоспособности")
def health():
    return {"status": "ok", "app": APP_NAME}


@app.get("/", include_in_schema=False)
def index():
    return {"app": APP_NAME, "docs": "/docs", "health": "/health"}
