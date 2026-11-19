"""Регистрация, вход и сессии. Пароли – argon2, сессии – на сервере (в базе хэш токена),
cookie civion_session: httpOnly, SameSite=Lax, Secure в проде, скользящий срок 30 дней.

CSRF: все изменяющие запросы требуют заголовок X-Requested-With: civion (чужой сайт не может
выставить его без разрешения CORS). Ограничитель попыток – в памяти процесса (на один сервер)."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from api.mailer import get_mailer
from db.models import AuditLog, PasswordReset, User, UserSession
from db.session import SessionLocal

log = logging.getLogger("api.auth")

COOKIE = "civion_session"
SESSION_DAYS = 30
RESET_HOURS = 1
MIN_PASSWORD = 10
GUEST_EMAIL = "guest@civion.invalid"
GUEST_WRITE_OK = {"/api/demo"}             # гость может только открыть демо-бизнес
GUEST_HOURS = 24
CSRF_HEADER = "x-requested-with"
CSRF_VALUE = "civion"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")

_hasher = PasswordHasher()
_DUMMY_HASH = _hasher.hash("civion-dummy-password")   # вход с неизвестным адресом занимает столько же времени


# ---------------------------------------------------------------- настройки

def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _is_prod() -> bool:
    return os.environ.get("CIVION_ENV", "dev").lower() == "prod"


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(dt: datetime) -> datetime:
    """SQLite отдаёт время без пояса – считаем, что это UTC."""
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---------------------------------------------------------------- ограничитель попыток

class RateLimiter:
    """N попыток за окно по ключу (адрес, IP). В памяти процесса – для одного сервера этого достаточно."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window: float) -> bool:
        """Записать попытку; False – лимит исчерпан (попытка не засчитывается)."""
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._hits.clear()
            else:
                self._hits.pop(key, None)


limiter = RateLimiter()
TOO_MANY = "Слишком много попыток. Подождите несколько минут и попробуйте снова."


def _check_rate(scope: str, ip: str, email: str | None) -> None:
    window = _env_int("CIVION_AUTH_RATE_WINDOW", 15 * 60)
    ok = limiter.hit(f"{scope}:ip:{ip}", _env_int("CIVION_AUTH_RATE_IP", 20), window)
    if ok and email:
        ok = limiter.hit(f"{scope}:email:{email}", _env_int("CIVION_AUTH_RATE_EMAIL", 5), window)
    if not ok:
        raise HTTPException(status_code=429, detail=TOO_MANY)


def client_ip(request: Request) -> str:
    if os.environ.get("CIVION_TRUST_PROXY") == "1":
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()[:64]
    return (request.client.host if request.client else "unknown")[:64]


# ---------------------------------------------------------------- зависимости

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def require_csrf(request: Request) -> None:
    if request.headers.get(CSRF_HEADER, "").lower() != CSRF_VALUE:
        raise HTTPException(status_code=403, detail="Запрос отклонён: нет заголовка защиты от подделки запросов (CSRF).")


router = APIRouter(prefix="/api/auth", tags=["вход"], dependencies=[Depends(require_csrf)])
# GET /api/auth/me безопасен и CSRF не требует – он в отдельном роутере
router_read = APIRouter(prefix="/api/auth", tags=["вход"])


def _audit(db: Session, action: str, ip: str, user_id: int | None = None, obj: str | None = None) -> None:
    db.add(AuditLog(user_id=user_id, action=action, object=obj, ip=ip))


def _public(u: User) -> dict:
    return {"id": u.id, "email": u.email, "role": u.role, "tour_done": u.tour_done_at is not None or u.role == "guest"}


def _set_cookie(resp: Response, token: str) -> None:
    resp.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax",
                    secure=_is_prod(), path="/")


def _clear_cookie(resp: Response) -> None:
    resp.delete_cookie(COOKIE, path="/", httponly=True, samesite="lax", secure=_is_prod())


def _open_session(db: Session, user: User, request: Request, resp: Response, days: int = SESSION_DAYS) -> None:
    token = secrets.token_urlsafe(32)
    now = _now()
    db.add(UserSession(token_hash=_hash(token), user_id=user.id, created_at=now, last_seen_at=now,
                       expires_at=now + timedelta(days=days), ip=client_ip(request),
                       user_agent=(request.headers.get("user-agent") or "")[:512] or None))
    _set_cookie(resp, token)


def _session_user(db: Session, request: Request, resp: Response | None = None) -> tuple[User, UserSession] | None:
    """Пользователь по cookie. Скользящий срок: не чаще раза в час продлеваем сессию и cookie."""
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    s = db.scalar(select(UserSession).where(UserSession.token_hash == _hash(token)))
    if s is None:
        return None
    now = _now()
    if _aware(s.expires_at) <= now:
        db.delete(s)
        db.commit()
        return None
    user = db.get(User, s.user_id)
    if user is None or not user.is_active:
        return None
    if now - _aware(s.last_seen_at) > timedelta(hours=1):
        s.last_seen_at = now
        s.expires_at = now + timedelta(days=SESSION_DAYS)
        db.commit()
        if resp is not None:
            _set_cookie(resp, token)
    return user, s


def current_user(request: Request, response: Response, db: Session = Depends(get_db)) -> User:
    """Зависимость для остальных ручек API: 401, если нет действующей сессии."""
    got = _session_user(db, request, response)
    if got is None:
        raise HTTPException(status_code=401, detail="Нужно войти в аккаунт.")
    user = got[0]
    if user.role == "guest" and request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path not in GUEST_WRITE_OK:
        raise HTTPException(status_code=403, detail="Демо открыто только для просмотра. Зарегистрируйтесь, чтобы работать со своими данными.")
    return user


# ---------------------------------------------------------------- схемы

class RegisterIn(BaseModel):
    email: str
    password: str
    consent: bool = False


class LoginIn(BaseModel):
    email: str
    password: str


class ForgotIn(BaseModel):
    email: str


class ResetIn(BaseModel):
    token: str
    password: str


def _norm_email(email: str) -> str:
    e = (email or "").strip().lower()
    if len(e) > 320 or not EMAIL_RE.match(e):
        raise HTTPException(status_code=422, detail="Введите корректный адрес электронной почты.")
    return e


def _check_password(p: str) -> None:
    if len(p or "") < MIN_PASSWORD:
        raise HTTPException(status_code=422, detail=f"Пароль должен быть не короче {MIN_PASSWORD} символов.")
    if len(p) > 200:
        raise HTTPException(status_code=422, detail="Пароль слишком длинный.")


# ---------------------------------------------------------------- ручки

@router.post("/register", status_code=201, summary="Регистрация (нужно согласие на обработку данных)")
def register(body: RegisterIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = client_ip(request)
    email = _norm_email(body.email)
    _check_rate("register", ip, email)
    _check_password(body.password)
    if not body.consent:
        raise HTTPException(status_code=422, detail="Нужно согласие на обработку персональных данных.")
    if db.scalar(select(User).where(User.email == email)) is not None:
        raise HTTPException(status_code=409, detail="Аккаунт с таким адресом уже есть. Войдите или восстановите пароль.")
    user = User(email=email, password_hash=_hasher.hash(body.password), role="user", consent_at=_now())
    db.add(user)
    db.flush()
    _audit(db, "register", ip, user.id, email)
    _open_session(db, user, request, response)
    db.commit()
    return {"user": _public(user)}


@router.post("/login", summary="Вход по почте и паролю")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = client_ip(request)
    email = (body.email or "").strip().lower()[:320]
    _check_rate("login", ip, email)
    user = db.scalar(select(User).where(User.email == email))
    ok = False
    try:
        ok = _hasher.verify(user.password_hash if user else _DUMMY_HASH, body.password or "") and user is not None
    except (VerificationError, InvalidHashError):
        ok = False
    if not ok or user is None:
        _audit(db, "login_failed", ip, user.id if user else None, email)
        db.commit()
        raise HTTPException(status_code=401, detail="Неверная почта или пароль.")
    if not user.is_active:
        _audit(db, "login_blocked", ip, user.id, None)
        db.commit()
        raise HTTPException(status_code=403, detail="Аккаунт отключён администратором.")
    limiter.reset(f"login:email:{email}")
    if _hasher.check_needs_rehash(user.password_hash):
        user.password_hash = _hasher.hash(body.password)
    _audit(db, "login", ip, user.id, email)
    _open_session(db, user, request, response)
    db.commit()
    return {"user": _public(user)}


@router.post("/demo", summary="Гостевой вход: только просмотр демо-бизнеса, без регистрации")
def guest_demo(request: Request, response: Response, db: Session = Depends(get_db)):
    ip = client_ip(request)
    _check_rate("guest", ip, None)
    guest = db.scalar(select(User).where(User.email == GUEST_EMAIL))
    if guest is None:
        guest = User(email=GUEST_EMAIL, password_hash=_hasher.hash(secrets.token_urlsafe(32)), role="guest")
        db.add(guest)
        db.flush()
    _open_session(db, guest, request, response, days=1)
    db.commit()
    return {"user": _public(guest)}


@router.post("/logout", summary="Выход: сессия удаляется на сервере")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    got = _session_user(db, request)
    if got is not None:
        user, s = got
        _audit(db, "logout", client_ip(request), user.id, user.email)
        db.delete(s)
        db.commit()
    _clear_cookie(response)
    return {"ok": True}


@router_read.get("/me", summary="Текущий пользователь")
def me(request: Request, response: Response, db: Session = Depends(get_db)):
    got = _session_user(db, request, response)
    if got is None:
        raise HTTPException(status_code=401, detail="Нужно войти в аккаунт.")
    return {"user": _public(got[0])}


@router.post("/password/forgot", summary="Письмо со ссылкой для сброса пароля (ответ одинаков для любого адреса)")
def password_forgot(body: ForgotIn, request: Request, db: Session = Depends(get_db)):
    ip = client_ip(request)
    email = (body.email or "").strip().lower()[:320]
    _check_rate("forgot", ip, email or None)
    generic = {"ok": True, "message": "Если такой аккаунт есть, мы отправили на почту ссылку для сброса пароля."}
    user = db.scalar(select(User).where(User.email == email)) if email else None
    if user is not None:
        token = secrets.token_urlsafe(32)
        db.add(PasswordReset(token_hash=_hash(token), user_id=user.id, expires_at=_now() + timedelta(hours=RESET_HOURS)))
        _audit(db, "password_reset_request", ip, user.id, email)
        db.commit()
        base = os.environ.get("CIVION_PUBLIC_URL", "http://localhost:3000").rstrip("/")
        get_mailer().send(email, "CiVion: сброс пароля",
                          f"Чтобы задать новый пароль, откройте ссылку (действует {RESET_HOURS} ч, одноразовая):\n"
                          f"{base}/reset?token={token}\n\nЕсли вы не запрашивали сброс, просто проигнорируйте письмо.")
    else:
        _audit(db, "password_reset_request_unknown", ip, None, None)
        db.commit()
    return generic


@router.post("/password/reset", summary="Новый пароль по токену из письма")
def password_reset(body: ResetIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = client_ip(request)
    _check_rate("reset", ip, None)
    _check_password(body.password)
    row = db.scalar(select(PasswordReset).where(PasswordReset.token_hash == _hash(body.token or "")))
    bad = HTTPException(status_code=400, detail="Ссылка недействительна или устарела. Запросите сброс пароля заново.")
    if row is None or row.used_at is not None or _aware(row.expires_at) <= _now():
        raise bad
    user = db.get(User, row.user_id)
    if user is None:
        raise bad
    user.password_hash = _hasher.hash(body.password)
    row.used_at = _now()
    db.execute(delete(UserSession).where(UserSession.user_id == user.id))   # старые сессии закрываем
    _audit(db, "password_reset", ip, user.id, user.email)
    db.commit()
    _clear_cookie(response)
    return {"ok": True, "message": "Пароль изменён. Войдите с новым паролем."}
