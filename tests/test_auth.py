"""Вход и сессии: регистрация, вход, выход, неверный пароль, ограничитель, сброс пароля, CSRF."""

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

H = {"X-Requested-With": "civion"}
PWD = "correct-horse-battery"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'auth.sqlite').as_posix()}")
    monkeypatch.setenv("CIVION_OUTBOX_DIR", str(tmp_path / "outbox"))
    monkeypatch.setenv("CIVION_PUBLIC_URL", "http://localhost:3000")
    for k in ("CIVION_AUTH_RATE_IP", "CIVION_AUTH_RATE_EMAIL", "CIVION_ENV"):
        monkeypatch.delenv(k, raising=False)
    from fastapi.testclient import TestClient

    import api.app as srv
    from api.auth import limiter
    from db.models import Base
    from db.session import get_engine

    get_engine.cache_clear()
    Base.metadata.create_all(get_engine())
    limiter.reset()
    with TestClient(srv.app) as c:
        yield c
    get_engine().dispose()
    get_engine.cache_clear()


def _register(c, email="user@example.com", password=PWD, consent=True):
    return c.post("/api/auth/register", json={"email": email, "password": password, "consent": consent}, headers=H)


def test_register_login_me_logout(client):
    r = _register(client)
    assert r.status_code == 201 and r.json()["user"]["email"] == "user@example.com"
    cookie = r.headers["set-cookie"].lower()
    assert "civion_session=" in cookie and "httponly" in cookie and "samesite=lax" in cookie and "secure" not in cookie
    assert client.get("/api/auth/me").json()["user"]["role"] == "user"

    assert client.post("/api/auth/logout", headers=H).status_code == 200
    assert client.get("/api/auth/me").status_code == 401

    r = client.post("/api/auth/login", json={"email": "USER@example.com", "password": PWD}, headers=H)
    assert r.status_code == 200
    assert client.get("/api/auth/me").status_code == 200


def test_session_stored_as_hash_and_audited(client):
    from sqlalchemy import select

    from db.models import AuditLog, User, UserSession
    from db.session import session_scope

    r = _register(client)
    token = client.cookies.get("civion_session")
    client.post("/api/auth/logout", headers=H)
    client.post("/api/auth/login", json={"email": "user@example.com", "password": "wrong-password-1"}, headers=H)
    with session_scope() as s:
        u = s.scalar(select(User))
        assert u.password_hash.startswith("$argon2") and u.consent_at is not None
        assert all(token not in (x.token_hash or "") for x in s.scalars(select(UserSession)))
        actions = [a.action for a in s.scalars(select(AuditLog))]
    assert r.status_code == 201
    assert actions == ["register", "logout", "login_failed"]


def test_register_validation(client):
    assert _register(client, password="short").status_code == 422
    assert _register(client, consent=False).status_code == 422
    assert _register(client, email="not-an-email").status_code == 422
    assert _register(client).status_code == 201
    assert _register(client).status_code == 409


def test_wrong_password(client):
    _register(client)
    client.post("/api/auth/logout", headers=H)
    r = client.post("/api/auth/login", json={"email": "user@example.com", "password": "wrong-password-1"}, headers=H)
    assert r.status_code == 401 and "Неверная" in r.json()["error"]
    r = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": PWD}, headers=H)
    assert r.status_code == 401 and "Неверная" in r.json()["error"]        # тот же ответ: адрес не раскрывается
    assert client.get("/api/auth/me").status_code == 401


def test_rate_limit_per_email(client):
    _register(client)
    client.post("/api/auth/logout", headers=H)
    codes = [client.post("/api/auth/login", json={"email": "user@example.com", "password": f"wrong-password-{i}"},
                         headers=H).status_code for i in range(7)]
    assert codes[:5] == [401] * 5 and codes[5:] == [429, 429]
    r = client.post("/api/auth/login", json={"email": "user@example.com", "password": PWD}, headers=H)
    assert r.status_code == 429 and "Слишком много" in r.json()["error"]


def test_rate_limit_per_ip(client, monkeypatch):
    monkeypatch.setenv("CIVION_AUTH_RATE_IP", "3")
    codes = [client.post("/api/auth/login", json={"email": f"u{i}@example.com", "password": "x"}, headers=H).status_code
             for i in range(5)]
    assert codes == [401, 401, 401, 429, 429]


def test_password_reset_flow(client, tmp_path):
    _register(client)
    client.post("/api/auth/logout", headers=H)
    msg = "Если такой аккаунт есть"
    r = client.post("/api/auth/password/forgot", json={"email": "user@example.com"}, headers=H)
    r2 = client.post("/api/auth/password/forgot", json={"email": "ghost@example.com"}, headers=H)
    assert r.status_code == r2.status_code == 200 and r.json() == r2.json() and msg in r.json()["message"]

    files = list((tmp_path / "outbox").glob("*.txt"))
    assert len(files) == 1 and "user_example.com" in files[0].name        # для неизвестного адреса письма нет
    token = re.search(r"/reset\?token=([\w-]+)", files[0].read_text(encoding="utf-8")).group(1)

    assert client.post("/api/auth/password/reset", json={"token": token, "password": "short"}, headers=H).status_code == 422
    assert client.post("/api/auth/password/reset", json={"token": "bad", "password": "new-password-123"}, headers=H).status_code == 400
    r = client.post("/api/auth/password/reset", json={"token": token, "password": "new-password-123"}, headers=H)
    assert r.status_code == 200
    # токен одноразовый
    assert client.post("/api/auth/password/reset", json={"token": token, "password": "another-password-1"}, headers=H).status_code == 400
    assert client.post("/api/auth/login", json={"email": "user@example.com", "password": PWD}, headers=H).status_code == 401
    assert client.post("/api/auth/login", json={"email": "user@example.com", "password": "new-password-123"}, headers=H).status_code == 200


def test_reset_token_expires(client, tmp_path):
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import update

    from db.models import PasswordReset
    from db.session import session_scope

    _register(client)
    client.post("/api/auth/password/forgot", json={"email": "user@example.com"}, headers=H)
    token = re.search(r"token=([\w-]+)", next((tmp_path / "outbox").glob("*.txt")).read_text(encoding="utf-8")).group(1)
    with session_scope() as s:
        s.execute(update(PasswordReset).values(expires_at=datetime.now(UTC) - timedelta(minutes=1)))
    r = client.post("/api/auth/password/reset", json={"token": token, "password": "new-password-123"}, headers=H)
    assert r.status_code == 400


def test_csrf_header_required(client):
    body = {"email": "user@example.com", "password": PWD, "consent": True}
    r = client.post("/api/auth/register", json=body)
    assert r.status_code == 403 and "CSRF" in r.json()["error"]
    r = client.post("/api/auth/register", json=body, headers={"X-Requested-With": "other"})
    assert r.status_code == 403
    assert _register(client).status_code == 201
    assert client.post("/api/auth/logout").status_code == 403           # cookie есть, заголовка нет – отказ
    assert client.get("/api/auth/me").status_code == 200                # сессия при этом цела


def test_session_expiry_and_sliding(client):
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select

    from db.models import UserSession
    from db.session import session_scope

    _register(client)
    with session_scope() as s:
        row = s.scalar(select(UserSession))
        row.last_seen_at = datetime.now(UTC) - timedelta(hours=2)
        row.expires_at = datetime.now(UTC) + timedelta(days=1)
    r = client.get("/api/auth/me")
    assert r.status_code == 200 and "civion_session=" in r.headers.get("set-cookie", "")   # продлили
    with session_scope() as s:
        row = s.scalar(select(UserSession))
        assert row.expires_at.replace(tzinfo=UTC) > datetime.now(UTC) + timedelta(days=29)
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    assert client.get("/api/auth/me").status_code == 401
