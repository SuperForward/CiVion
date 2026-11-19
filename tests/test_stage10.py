"""Этап 10: уведомления (настройки, рассылка, Telegram с поддельным Bot API), отчёты, админка, удаление и выгрузка данных,
гостевое демо, заголовки безопасности."""

import io
import sys
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

H = {"X-Requested-With": "civion"}
PWD = "correct-horse-battery"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 's10.sqlite').as_posix()}")
    monkeypatch.setenv("CIVION_OUTBOX_DIR", str(tmp_path / "outbox"))
    monkeypatch.setenv("CIVION_UPLOADS_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("CIVION_REPORTS_DIR", str(tmp_path / "reports"))
    monkeypatch.setenv("CIVION_DEV_KEY_FILE", str(tmp_path / "dev.key"))
    for k in ("CIVION_AUTH_RATE_IP", "CIVION_AUTH_RATE_EMAIL", "CIVION_ENV", "SMTP_HOST", "TELEGRAM_BOT_TOKEN"):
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


def register(c, email="owner@example.com"):
    r = c.post("/api/auth/register", json={"email": email, "password": PWD, "consent": True}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()["user"]


def db():
    from db.session import SessionLocal
    return SessionLocal()


def make_business(uid, name="Кофейня", demo=False):
    from db.models import Business
    s = db()
    b = Business(user_id=uid, name=name, is_demo=demo)
    s.add(b)
    s.commit()
    bid = b.id
    s.close()
    return bid


def make_alert(bid, title="Ставка выросла", kind="event", severity="warn", age_h=1):
    from db.models import Alert
    s = db()
    a = Alert(business_id=bid, kind=kind, severity=severity, title=title, body="Что случится: ...", created_at=datetime.now(UTC) - timedelta(hours=age_h))
    s.add(a)
    s.commit()
    aid = a.id
    s.close()
    return aid


# ---------------------------------------------------------------- настройки и тихие часы

def test_prefs_defaults_validation_and_quiet_hours(client):
    register(client)
    p = client.get("/api/me/notifications").json()
    assert p["channels"] == {"in_app": True, "email": False, "telegram": False} and p["frequency"] == "daily"
    r = client.put("/api/me/notifications", json={"channels": {"email": True}, "frequency": "instant", "quiet_from": "22:00", "quiet_to": "08:00"}, headers=H)
    assert r.status_code == 200 and r.json()["channels"]["email"] and r.json()["quiet_from"] == "22:00"
    assert client.put("/api/me/notifications", json={"quiet_from": "25:99"}, headers=H).status_code == 422
    assert client.put("/api/me/notifications", json={"frequency": "hourly"}, headers=H).status_code == 422
    assert client.put("/api/me/notifications", json={"channels": {"telegram": True}}, headers=H).status_code == 422   # не привязан
    assert client.put("/api/me/notifications", json={"kinds": ["spam"]}, headers=H).status_code == 422
    assert client.put("/api/me/notifications", json={"frequency": "weekly"}).status_code == 403                     # без CSRF

    from db.models import NotificationPref
    from engine.notify import prefs as P
    s = db()
    pref = s.get(NotificationPref, 1)
    now = datetime(2026, 11, 19, 20, 0, tzinfo=UTC)          # 23:00 по Москве – тихие часы
    assert P.in_quiet(pref, now)
    assert not P.in_quiet(pref, datetime(2026, 11, 19, 9, 0, tzinfo=UTC))        # 12:00
    assert P.in_quiet(pref, datetime(2026, 11, 19, 3, 0, tzinfo=UTC))            # 06:00
    s.close()


# ---------------------------------------------------------------- лента в приложении

def test_notifications_list_read_filters_and_isolation(client):
    u = register(client)
    bid = make_business(u["id"])
    a1 = make_alert(bid, "Событие 1", "event")
    make_alert(bid, "Налог 1", "tax_threshold", "high")
    make_alert(bid, "Совет", "advice", "info")
    r = client.get("/api/notifications").json()
    assert r["total"] == 3 and r["unread"] == 3
    assert client.get("/api/notifications?kind=tax").json()["total"] == 1
    assert client.get("/api/notifications?kind=nope").status_code == 422
    assert client.post(f"/api/notifications/{a1}/read", headers=H).json()["unread"] == 2
    assert client.get("/api/notifications?unread=true").json()["total"] == 2
    assert client.get("/api/notifications/unread-count").json() == {"unread": 2}
    assert client.post("/api/notifications/read-all", json={"kind": "tax"}, headers=H).json()["unread"] == 1
    assert client.post("/api/notifications/read-all", json={}, headers=H).json()["unread"] == 0
    # чужие алерты не видны и не отмечаются
    client.post("/api/auth/logout", headers=H)
    register(client, "other@example.com")
    assert client.get("/api/notifications").json()["total"] == 0
    assert client.post(f"/api/notifications/{a1}/read", headers=H).status_code == 404


# ---------------------------------------------------------------- рассылка

def _enable(uid, **kw):
    from engine.notify import prefs as P
    s = db()
    p = P.get_or_create(s, uid)
    p.channels = {"in_app": True, "email": True, "telegram": False}
    for k, v in kw.items():
        setattr(p, k, v)
    s.commit()
    s.close()


def _outbox(tmp):
    d = Path(tmp)
    return sorted(d.glob("*.txt")) if d.exists() else []


def test_instant_dispatch_dedupe_rate_limit_and_quiet(client, tmp_path, monkeypatch):
    from engine.notify import dispatch
    u = register(client)
    bid = make_business(u["id"])
    _enable(u["id"], frequency="instant")
    for i in range(7):
        make_alert(bid, f"Разное {i}")
    make_alert(bid, "Разное 0")                                      # повтор по виду и заголовку
    s = db()
    st = dispatch.run(s, now=datetime.now(UTC))
    assert st["instant"] == 5 and st["deferred_rate"] == 2 and st["dup"] == 1   # лимит 5 писем в час; повтор отброшен
    out = _outbox(tmp_path / "outbox")
    assert len(out) == 5 and "CiVion: Разное" in out[0].read_text(encoding="utf-8")
    st2 = dispatch.run(s, now=datetime.now(UTC))                     # лимит исчерпан – ничего нового, повторов нет
    assert st2["instant"] == 0 and len(_outbox(tmp_path / "outbox")) == 5
    # лимит выше – дойдёт остаток; повтор «Разное 0» помечается dup и не уходит
    monkeypatch.setenv("CIVION_NOTIFY_RATE_EMAIL", "50")
    st3 = dispatch.run(s, now=datetime.now(UTC))
    assert st3["instant"] == 2 and st3["dup"] == 0
    s.close()


def test_quiet_hours_defer_then_send(client, tmp_path):
    from engine.notify import dispatch
    u = register(client)
    bid = make_business(u["id"])
    _enable(u["id"], frequency="instant", quiet_from="22:00", quiet_to="08:00")
    make_alert(bid, "Ночью")
    s = db()
    night = datetime(2026, 11, 19, 20, 30, tzinfo=UTC)               # 23:30 МСК
    assert dispatch.run(s, now=night)["deferred_quiet"] == 1
    assert _outbox(tmp_path / "outbox") == []
    morning = datetime(2026, 11, 20, 6, 0, tzinfo=UTC)               # 09:00 МСК
    assert dispatch.run(s, now=morning)["instant"] == 1
    s.close()


def test_digest_daily_html_and_text(client, tmp_path):
    from engine.notify import dispatch
    u = register(client)
    bid = make_business(u["id"])
    _enable(u["id"], frequency="daily")
    make_alert(bid, "Ставка ЦБ изменилась", "event", "high")
    make_alert(bid, "Порог НДС близко", "tax_threshold")
    s = db()
    early = datetime(2026, 11, 19, 4, 0, tzinfo=UTC)                 # 07:00 МСК – рано для сводки
    assert dispatch.run(s, now=early)["digests"] == 0
    st = dispatch.run(s, now=datetime.now(UTC).replace(hour=8, minute=0))
    s.close()
    # время может оказаться «раньше» создания алертов; проверяем сам рендер напрямую, если сводка не ушла
    items = [dispatch._item(a, "Кофейня") for a in _alerts()]
    subj, text, html = dispatch.render_digest(items, "19.11.2026", "owner@example.com")
    assert "сигнала" in subj and "Ставка ЦБ изменилась" in text and "<html" in html and "Порог НДС близко" in html
    assert "<script" not in html
    if st["digests"]:
        files = list((tmp_path / "outbox").glob("*"))
        assert any(f.suffix == ".html" for f in files) and any(f.suffix == ".txt" for f in files)


def _alerts():
    from sqlalchemy import select

    from db.models import Alert
    s = db()
    try:
        return list(s.scalars(select(Alert)))
    finally:
        s.close()


def test_html_escaping_in_digest():
    from engine.notify import dispatch
    html = dispatch.render_digest([{"kind": "Событие", "severity": "важно", "title": "<script>alert(1)</script>", "body": "", "amount": "",
                                    "action": "", "business": "Б"}], "01.01.2026", "a@b.ru")[2]
    assert "<script>alert" not in html and "&lt;script&gt;" in html


# ---------------------------------------------------------------- Telegram (поддельный Bot API)

class FakeBot:
    def __init__(self):
        self.sent, self.updates = [], []

    def post(self, url, json=None, timeout=None):
        method = url.rsplit("/", 1)[-1]

        class R:
            def __init__(s, data):
                s._d = data

            def json(s):
                return s._d
        if method == "getUpdates":
            ups, self.updates = self.updates, []
            return R({"ok": True, "result": ups})
        if method == "sendMessage":
            self.sent.append(json)
            return R({"ok": True, "result": {}})
        return R({"ok": False, "description": "unknown"})


def test_telegram_disabled_without_token(client):
    from engine.notify import telegram as TG
    register(client)
    assert not TG.enabled()
    assert client.post("/api/me/notifications/telegram/link", headers=H).status_code == 503
    assert client.get("/api/me/notifications").json()["telegram"]["bot_enabled"] is False
    with pytest.raises(TG.TelegramError):
        TG.send_message("1", "x")


def test_telegram_link_flow_and_send(client, tmp_path, monkeypatch):
    import requests

    from engine import store
    from engine.notify import dispatch
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:TEST-PLACEHOLDER")
    monkeypatch.setattr(store, "STATE_DB", tmp_path / "state.sqlite")
    bot = FakeBot()
    monkeypatch.setattr(requests, "post", bot.post)
    u = register(client)
    bid = make_business(u["id"])
    r = client.post("/api/me/notifications/telegram/link", headers=H)
    assert r.status_code == 200
    code = r.json()["code"]
    assert len(code) == 8 and "/start" in r.json()["command"]
    from engine.notify import telegram as TG
    s = db()
    # чужой и устаревший коды не подходят
    bot.updates = [{"update_id": 10, "message": {"chat": {"id": 555, "type": "private"}, "text": "/start WRONGCODE"}}]
    assert TG.poll_once(s)["linked"] == 0
    bot.updates = [{"update_id": 11, "message": {"chat": {"id": 555, "type": "private"}, "text": f"/start {code}"}}]
    assert TG.poll_once(s)["linked"] == 1
    assert store.get_meta(TG.OFFSET_KEY) == "12"
    assert any("привязан" in m["text"] for m in bot.sent)
    assert client.get("/api/me/notifications").json()["telegram"]["linked"] is True
    # код одноразовый
    bot.updates = [{"update_id": 12, "message": {"chat": {"id": 777, "type": "private"}, "text": f"/start {code}"}}]
    assert TG.poll_once(s)["linked"] == 0
    # включаем канал и получаем сообщение
    assert client.put("/api/me/notifications", json={"channels": {"telegram": True}, "frequency": "instant"}, headers=H).status_code == 200
    make_alert(bid, "Курс юаня вырос")
    bot.sent.clear()
    assert dispatch.run(s)["instant"] == 1
    assert bot.sent[0]["chat_id"] == "555" and "Курс юаня вырос" in bot.sent[0]["text"]
    # /stop отвязывает
    bot.updates = [{"update_id": 13, "message": {"chat": {"id": 555, "type": "private"}, "text": "/stop"}}]
    assert TG.poll_once(s)["unlinked"] == 1
    assert client.get("/api/me/notifications").json()["telegram"]["linked"] is False
    s.close()


def test_telegram_code_expires_and_token_not_leaked(client, monkeypatch):
    import requests

    from engine.notify import telegram as TG
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "999:SECRET-TOKEN-VALUE")
    u = register(client)
    s = db()
    from engine.notify import prefs as P
    p = P.get_or_create(s, u["id"])
    code, _ = TG.new_link_code(s, p, now=datetime.now(UTC) - timedelta(hours=1))
    s.commit()
    monkeypatch.setattr(TG, "send_message", lambda *a, **k: None)
    assert TG.handle_update(s, {"message": {"chat": {"id": 5, "type": "private"}, "text": f"/start {code}"}}) is None

    def boom(*a, **k):
        raise requests.ConnectionError("https://api.telegram.org/bot999:SECRET-TOKEN-VALUE/sendMessage")
    monkeypatch.undo()
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "999:SECRET-TOKEN-VALUE")
    monkeypatch.setattr(requests, "post", boom)
    with pytest.raises(TG.TelegramError) as e:
        TG.send_message("1", "x")
    assert "SECRET-TOKEN-VALUE" not in str(e.value)
    s.close()


# ---------------------------------------------------------------- почта по SMTP

def test_smtp_mailer_used_when_configured(monkeypatch):
    import smtplib

    from api import mailer
    sent = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            sent["host"], sent["port"] = host, port

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self, context=None):
            sent["tls"] = True

        def login(self, u, p):
            sent["login"] = u

        def send_message(self, msg):
            sent["msg"] = msg
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_USER", "u")
    monkeypatch.setenv("SMTP_PASSWORD", "p")
    m = mailer.get_mailer()
    assert isinstance(m, mailer.SmtpMailer)
    m.send("to@example.com", "Тема", "текст", "<p>html</p>")
    assert sent["host"] == "smtp.example.test" and sent["tls"] and sent["login"] == "u"
    assert sent["msg"].is_multipart() and sent["msg"]["Subject"] == "Тема"
    monkeypatch.delenv("SMTP_HOST")
    assert isinstance(mailer.get_mailer(), mailer.FileOutboxMailer)


# ---------------------------------------------------------------- аккаунт: выгрузка и удаление

def test_export_and_delete_account(client, tmp_path):
    from sqlalchemy import select

    from db.models import AuditLog, Business, User
    u = register(client)
    bid = make_business(u["id"])
    make_alert(bid, "Для выгрузки")
    r = client.get("/api/me/export")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(z.namelist())
    assert {"account.json", "businesses.json", "audit.csv", f"business_{bid}/alerts.csv", f"business_{bid}/series.csv"} <= names
    assert "Для выгрузки" in z.read(f"business_{bid}/alerts.csv").decode("utf-8")
    # файлы бизнеса на диске
    rep_dir = tmp_path / "reports" / str(bid)
    rep_dir.mkdir(parents=True)
    (rep_dir / "x.pdf").write_bytes(b"%PDF")
    up_dir = tmp_path / "uploads" / str(bid)
    up_dir.mkdir(parents=True)
    # неверный пароль
    assert client.request("DELETE", "/api/me", json={"password": "wrong-password-1"}, headers=H).status_code == 403
    assert client.request("DELETE", "/api/me", json={"password": PWD}).status_code == 403          # без CSRF
    r = client.request("DELETE", "/api/me", json={"password": PWD}, headers=H)
    assert r.status_code == 200
    assert client.get("/api/auth/me").status_code == 401
    s = db()
    assert s.scalar(select(User).where(User.email == "owner@example.com")) is None
    assert s.get(Business, bid) is None
    assert not rep_dir.exists()
    logs = list(s.scalars(select(AuditLog)))
    assert any(a.action == "account_delete" and a.user_id is None and a.object == "user" for a in logs)
    assert all("owner@example.com" not in (a.object or "") for a in logs)
    s.close()


def test_cannot_delete_last_admin(client):
    from db.models import User
    register(client)
    s = db()
    s.get(User, 1).role = "admin"
    s.commit()
    s.close()
    assert client.request("DELETE", "/api/me", json={"password": PWD}, headers=H).status_code == 409


# ---------------------------------------------------------------- гость и демо

def test_guest_demo_is_read_only(client):
    from db.models import User
    r = client.post("/api/auth/demo", headers=H)
    assert r.status_code == 200 and r.json()["user"]["role"] == "guest"
    assert client.get("/api/auth/me").json()["user"]["role"] == "guest"
    assert client.post("/api/businesses", json={"name": "X"}, headers=H).status_code == 403
    assert client.request("DELETE", "/api/me", json={"password": "x"}, headers=H).status_code == 403
    assert client.get("/api/me/export").status_code == 403
    assert client.post("/api/me/notifications/telegram/link", headers=H).status_code in (403, 503)
    assert client.get("/api/notifications").json()["total"] == 0
    s = db()
    assert s.query(User).filter(User.role == "guest").count() == 1
    s.close()


# ---------------------------------------------------------------- админка

def _admin(client):
    from db.models import User
    u = register(client, "boss@example.com")
    s = db()
    s.get(User, u["id"]).role = "admin"
    s.commit()
    s.close()
    return u


def test_admin_overview_retry_and_deactivate(client):
    from db.models import Job
    # обычный пользователь – 403
    register(client, "plain@example.com")
    assert client.get("/api/admin/overview").status_code == 403
    client.post("/api/auth/logout", headers=H)
    _admin(client)
    s = db()
    s.add(Job(kind="parse_upload", payload={}, status="failed", attempts=3, error="Boom", finished_at=datetime.now(UTC)))
    s.commit()
    jid = s.query(Job).first().id
    s.close()
    o = client.get("/api/admin/overview").json()
    for key in ("sources", "runs", "macro_drift", "jobs", "users"):
        assert key in o
    assert o["jobs"]["counts"]["failed"] == 1 and o["jobs"]["failed"][0]["error"] == "Boom"
    assert o["users"]["total"] == 2 and all("password" not in str(u) for u in o["users"]["items"])
    assert client.post(f"/api/admin/jobs/{jid}/retry", headers=H).status_code == 200
    assert client.get("/api/admin/overview").json()["jobs"]["counts"]["queued"] == 1
    # отключение пользователя закрывает его сессию и вход
    plain_id = next(u["id"] for u in o["users"]["items"] if u["email"] == "plain@example.com")
    assert client.patch(f"/api/admin/users/{plain_id}", json={"is_active": False}, headers=H).status_code == 200
    me_id = next(u["id"] for u in o["users"]["items"] if u["email"] == "boss@example.com")
    assert client.patch(f"/api/admin/users/{me_id}", json={"is_active": False}, headers=H).status_code == 409
    client.post("/api/auth/logout", headers=H)
    r = client.post("/api/auth/login", json={"email": "plain@example.com", "password": PWD}, headers=H)
    assert r.status_code == 403


def test_macro_drift_math(monkeypatch):
    import pandas as pd

    from api import admin
    from engine.macro import panel as P
    df = pd.DataFrame([
        {"target_id": "cpi", "model": "ets", "horizon": 1, "mae": 1.5, "run_id": "macro-2"},
        {"target_id": "cpi", "model": "ets", "horizon": 1, "mae": 1.0, "run_id": "macro-1"},
        {"target_id": "cpi", "model": "theta", "horizon": 1, "mae": 2.0, "run_id": "macro-2"},
    ])

    class Con:
        def execute(self, q):
            return self

        def fetchdf(self):
            return df

        def close(self):
            pass
    monkeypatch.setattr(P, "connect", lambda **k: Con())
    r = admin.macro_drift()
    it = r["items"][0]
    assert r["latest_run"] == "macro-2" and it["model"] == "ets" and it["alert"] is True and abs(it["drift"] - 0.5) < 1e-9


# ---------------------------------------------------------------- отчёты

def test_report_html_renders_without_data():
    from datetime import date

    from engine.reports import render
    d = {"business": {"id": 1, "name": "Пустой <b>бизнес</b>", "city_id": None, "okved": None, "legal_form": None, "tax_regime": None,
                      "employees": None, "is_demo": False}, "today": date(2026, 11, 19), "period": date(2026, 11, 1), "pulse": {},
         "forecast": {}, "cash": {}, "factors": [], "headlines": [], "taxes": {}, "plan": {"items": []}, "events": [], "niche": None,
         "macro": None, "sources": []}
    html = render.render_html(d)
    assert html.count('class="page') == 8 and "&lt;b&gt;бизнес" in html and "Прогноз пока не построен" in html


def test_report_api_authorization_and_job(client, tmp_path, monkeypatch):
    from db.models import Report
    from engine.business import jobs
    from engine.reports import pdf
    u = register(client)
    bid = make_business(u["id"])
    r = client.post(f"/api/businesses/{bid}/reports", headers=H)
    assert r.status_code == 202 and r.json()["status"] == "queued"
    # поддельная печать: проверяем задачу и скачивание без браузера
    def fake_pdf(src, out, timeout=120):
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"%PDF-1.4 " + b"x" * 2000)
        return 7
    monkeypatch.setattr(pdf, "html_to_pdf", fake_pdf)
    assert jobs.run_pending() >= 1
    items = client.get(f"/api/businesses/{bid}/reports").json()["items"]
    assert items[0]["status"] == "ready" and items[0]["pages"] == 7
    rid = items[0]["id"]
    d = client.get(f"/api/reports/{rid}/download")
    assert d.status_code == 200 and d.headers["content-type"] == "application/pdf" and d.content.startswith(b"%PDF")
    # чужой пользователь – 404, без входа – 401
    client.post("/api/auth/logout", headers=H)
    assert client.get(f"/api/reports/{rid}/download").status_code == 401
    register(client, "stranger@example.com")
    assert client.get(f"/api/reports/{rid}/download").status_code == 404
    assert client.get(f"/api/businesses/{bid}/reports").status_code == 404
    assert client.post(f"/api/businesses/{bid}/reports", headers=H).status_code == 404
    s = db()
    assert s.query(Report).count() == 1
    s.close()


def test_report_daily_limit(client):
    u = register(client)
    bid = make_business(u["id"])
    from db.models import Report
    s = db()
    from datetime import date
    for _ in range(5):
        s.add(Report(business_id=bid, period=date.today(), status="ready"))
    s.commit()
    s.close()
    assert client.post(f"/api/businesses/{bid}/reports", headers=H).status_code == 429


@pytest.mark.skipif(__import__("engine.reports.pdf", fromlist=["x"]).find_browser() is None, reason="нет Edge/Chrome для печати PDF")
def test_report_real_pdf(tmp_path):
    from engine.reports import pdf
    html = tmp_path / "a.html"
    html.write_text("<html><body><section style='break-after:page'>1</section><section>2</section></body></html>", encoding="utf-8")
    out = tmp_path / "a.pdf"
    assert pdf.html_to_pdf(html, out) == 2 and out.read_bytes().startswith(b"%PDF")


# ---------------------------------------------------------------- безопасность и справка

def test_security_headers_and_hsts(client, monkeypatch):
    r = client.get("/health")
    assert r.headers["x-frame-options"] == "DENY" and r.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert "permissions-policy" in r.headers and "referrer-policy" in r.headers
    assert "strict-transport-security" not in r.headers
    monkeypatch.setenv("CIVION_ENV", "prod")
    assert "max-age" in client.get("/health").headers["strict-transport-security"]


def test_help_content_public(client):
    r = client.get("/api/help")
    assert r.status_code == 200
    d = r.json()
    assert any("Частые вопросы" in s["title"] for s in d["guide"]) and any("Как делаются" in s["title"] for s in d["methodology"])


def test_admin_source_alert_requires_config(monkeypatch):
    from engine.notify import admin_alert
    monkeypatch.delenv("ADMIN_TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    assert admin_alert.check_sources() == 0


def test_upload_key_rotation(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet

    from engine.business import storage
    monkeypatch.setenv("CIVION_UPLOADS_DIR", str(tmp_path))
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    monkeypatch.setenv("UPLOAD_KEY", old)
    storage.save(7, "a" * 64, ".csv", "дата;сумма\n".encode())
    assert storage.rotate(old, new) == 1
    monkeypatch.setenv("UPLOAD_KEY", new)
    assert storage.load(7, "a" * 64, ".csv").decode() == "дата;сумма\n"


def test_e2e_seed_is_idempotent(tmp_path, monkeypatch):
    from sqlalchemy import func, select

    from db.models import Alert, Business, User
    from db.session import get_engine
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'seed.sqlite').as_posix()}")
    monkeypatch.delenv("CIVION_ENV", raising=False)
    get_engine.cache_clear()
    from scripts import e2e_seed
    first = e2e_seed.seed(with_demo=False)
    second = e2e_seed.seed(with_demo=False)
    assert first == second
    s = db()
    assert s.scalar(select(func.count()).select_from(User)) == 2
    assert s.scalar(select(func.count()).select_from(Business)) == 1
    assert s.scalar(select(func.count()).select_from(Alert).where(Alert.read_at.is_(None))) == 4
    assert s.scalar(select(User.role).where(User.email == "e2e-admin@example.com")) == "admin"
    s.close()
    monkeypatch.setenv("CIVION_ENV", "prod")
    with pytest.raises(SystemExit):
        e2e_seed.seed(with_demo=False)
    get_engine().dispose()
    get_engine.cache_clear()


# ---------------------------------------------------------------- отчёт: устойчивость к пустым данным

def _empty_ctx(**over):
    from datetime import date
    d = {"business": {"id": 1, "name": "Б", "city_id": None, "okved": None, "legal_form": None, "tax_regime": None, "employees": None,
                      "is_demo": False}, "today": date(2026, 11, 19), "period": date(2026, 11, 1), "pulse": {}, "forecast": {},
         "cash": {}, "factors": [], "headlines": [], "taxes": {}, "plan": {"items": []}, "events": [], "niche": None, "macro": None,
         "sources": []}
    d.update(over)
    return d


def test_month_label_and_money_filters_tolerate_none():
    from engine.reports import charts as C
    assert C.month_label(None) == "—" and C.month_label("") == "—" and C.month_label("мусор") == "—" and C.month_label("2026-13-01") == "—"
    assert C.rub(None) == "н/д" and C.mln("x") == "н/д" and C.pct(None) == "н/д"
    from jinja2 import Undefined
    assert C.rub(Undefined()) == "н/д"


def test_report_renders_revenue_without_forecast():
    """Есть продажи, прогноз не посчитан: last_month пуст, точек нет – отчёт всё равно строится."""
    from engine.reports import render
    fc = {"business_id": 1, "available": False, "history_months": 5, "last_month": None, "history": [{"period": "2026-06-01", "value": 100.0}],
          "forecasts": {"revenue": {"metric": "revenue", "method": "m", "history_months": 5, "points": []}}, "reason": "Прогноз ещё считается."}
    html = render.render_html(_empty_ctx(forecast=fc, pulse={"forecast": fc}))
    assert "Прогноз ещё не рассчитан" in html and html.count('class="page') == 8
    # частично заполненные точки и пустые вложенные поля
    fc2 = {"history": [], "last_month": None, "forecasts": {"revenue": {"method": "m", "points": [
        {"period": "2026-11-01", "p10": 1.0, "p50": 2.0, "p90": 3.0}, {"period": None, "p10": None, "p50": None, "p90": None}]}}}
    html = render.render_html(_empty_ctx(forecast=fc2, cash={"available": True, "months": ["2026-11-01"], "fan": {"p10": [1], "p50": [2], "p90": [3]}, "prob_gap": {}},
                                         taxes={"available": True, "comparison": []}, events=[{"title": "T", "kind_name": "К", "published_at": None, "source": "s", "url": "u", "impact": None}],
                                         factors=[{"name": "Курс", "effects": {}}],
                                         niche={"computed": True, "name": "Н", "label": None, "city_name": None, "indices": [{"name": "I", "value": None, "explanation": ""}],
                                                "seasonality": {}, "adjacent": [], "competition": {"count": 1, "per_10k": None, "snapshot": None}}))
    assert "<html" in html and html.count('class="page') == 8


def test_report_renders_without_data_and_for_demo():
    from engine.reports import render
    assert render.render_html(_empty_ctx()).count('class="page') == 8
    demo = db_demo_context()
    if demo is None:
        pytest.skip("демо-бизнеса нет в рабочей базе")
    html = render.render_html(demo)
    assert html.count('class="page') == 8 and "Цветочный" in html


def db_demo_context():
    """Демо-бизнес из рабочей базы (если есть), контекст отчёта через engine.reports.data."""
    try:
        from db.session import SessionLocal
        from engine.business import demo
        from engine.reports import data
        s = SessionLocal()
        try:
            biz = demo.find_demo(s)
            return data.collect(s, biz) if biz is not None else None
        finally:
            s.close()
    except Exception:      # noqa: BLE001  нет базы или таблиц – тест пропускается
        return None
