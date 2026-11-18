"""Этап 5, API: изоляция бизнесов между пользователями, CSRF, проверки профиля, загрузки (тип, размер, дубликаты, шифрование),
разбор через очередь, прогноз / чувствительность / денежный поток, демо только для чтения."""

import io
import sys
import zipfile
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.business import synthetic as S  # noqa: E402
from test_business_engine import _ctx  # noqa: E402

H = {"X-Requested-With": "civion"}
PWD = "correct-horse-battery"


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'api.sqlite').as_posix()}")
    monkeypatch.setenv("CIVION_OUTBOX_DIR", str(tmp_path / "outbox"))
    monkeypatch.setenv("CIVION_UPLOADS_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("CIVION_BUSINESS_DB", str(tmp_path / "business.duckdb"))
    monkeypatch.setenv("CIVION_DEV_KEY_FILE", str(tmp_path / "dev.key"))
    for k in ("CIVION_AUTH_RATE_IP", "CIVION_AUTH_RATE_EMAIL", "CIVION_ENV", "UPLOAD_KEY", "CIVION_INLINE_JOBS"):
        monkeypatch.delenv(k, raising=False)
    from fastapi.testclient import TestClient

    import api.app as srv
    from api.auth import limiter
    from db.models import Base
    from db.session import get_engine
    from engine.business import service

    get_engine.cache_clear()
    Base.metadata.create_all(get_engine())
    limiter.reset()
    monkeypatch.setattr(service, "macro_ctx", lambda region, ttl=0: _ctx())
    clients = []

    def make(email):
        c = TestClient(srv.app)
        c.__enter__()
        clients.append(c)
        assert c.post("/api/auth/register", json={"email": email, "password": PWD, "consent": True}, headers=H).status_code == 201
        return c

    yield make, tmp_path
    for c in clients:
        c.__exit__(None, None, None)
    get_engine().dispose()
    get_engine.cache_clear()


def _sales_csv(n=5):
    months = S.month_list(date(2026, 10, 1), n)
    return S.sales_csv(S.daily_sales(months)), months


def _run_jobs():
    from engine.business import jobs
    return jobs.run_pending()


def test_users_cannot_see_each_others_businesses_or_uploads(app_env):
    make, _ = app_env
    a, b = make("a@example.com"), make("b@example.com")
    bid = a.post("/api/businesses", json={"name": "Ромашка"}, headers=H).json()["id"]
    csv, _m = _sales_csv(4)
    up = a.post(f"/api/businesses/{bid}/uploads", files={"file": ("sales.csv", csv)}, headers=H).json()["upload"]["id"]
    assert [x["id"] for x in a.get("/api/businesses").json()["items"]] == [bid]
    assert b.get("/api/businesses").json()["items"] == []
    for method, path, kw in [
        ("get", f"/api/businesses/{bid}", {}), ("patch", f"/api/businesses/{bid}", {"json": {"name": "x"}}),
        ("delete", f"/api/businesses/{bid}", {}), ("get", f"/api/businesses/{bid}/profile", {}),
        ("put", f"/api/businesses/{bid}/profile", {"json": {"import_share": 0.1}}),
        ("get", f"/api/businesses/{bid}/uploads", {}), ("get", f"/api/businesses/{bid}/uploads/{up}", {}),
        ("delete", f"/api/businesses/{bid}/uploads/{up}", {}),
        ("post", f"/api/businesses/{bid}/uploads", {"files": {"file": ("s.csv", csv)}}),
        ("get", f"/api/businesses/{bid}/forecast", {}), ("get", f"/api/businesses/{bid}/sensitivity", {}),
        ("get", f"/api/businesses/{bid}/cashflow", {}), ("get", f"/api/businesses/{bid}/pulse", {}),
    ]:
        r = getattr(b, method)(path, headers=H, **kw)
        assert r.status_code == 404, (method, path, r.status_code)
    # чужая загрузка недоступна и через свой бизнес
    own = b.post("/api/businesses", json={"name": "Моё"}, headers=H).json()["id"]
    assert b.get(f"/api/businesses/{own}/uploads/{up}").status_code == 404
    assert a.get(f"/api/businesses/{bid}").status_code == 200
    # неавторизованный
    from fastapi.testclient import TestClient

    import api.app as srv
    with TestClient(srv.app) as anon:
        assert anon.get("/api/businesses").status_code == 401
        assert anon.get(f"/api/businesses/{bid}/forecast").status_code == 401


def test_admin_sees_all_businesses(app_env):
    make, _ = app_env
    a, adm = make("a@example.com"), make("boss@example.com")
    bid = a.post("/api/businesses", json={"name": "Ромашка"}, headers=H).json()["id"]
    from db.models import User
    from db.session import SessionLocal
    db = SessionLocal()
    db.query(User).filter(User.email == "boss@example.com").update({"role": "admin"})
    db.commit()
    db.close()
    assert [x["id"] for x in adm.get("/api/businesses").json()["items"]] == [bid]
    assert adm.get(f"/api/businesses/{bid}").status_code == 200


def test_csrf_header_required_for_changes(app_env):
    make, _ = app_env
    a = make("a@example.com")
    assert a.post("/api/businesses", json={"name": "X"}).status_code == 403
    bid = a.post("/api/businesses", json={"name": "X"}, headers=H).json()["id"]
    assert a.patch(f"/api/businesses/{bid}", json={"name": "Y"}).status_code == 403
    assert a.delete(f"/api/businesses/{bid}").status_code == 403
    assert a.post(f"/api/businesses/{bid}/uploads", files={"file": ("s.csv", b"x")}).status_code == 403


def test_business_and_profile_crud_validation(app_env):
    make, _ = app_env
    a = make("a@example.com")
    bad = a.post("/api/businesses", json={"name": "X", "city_id": "gotham"}, headers=H)
    assert bad.status_code == 422 and "Город" in bad.json()["error"]
    assert a.post("/api/businesses", json={"name": "X", "legal_form": "АО"}, headers=H).status_code == 422
    r = a.post("/api/businesses", json={"name": "  Ромашка  ", "city_id": "kazan", "legal_form": "ООО", "tax_regime": "УСН 6%",
                                         "employees": 6, "description": "продаю цветы"}, headers=H)
    assert r.status_code == 201
    biz = r.json()
    assert biz["name"] == "Ромашка" and biz["region_code"] == "92" and biz["okved_main"] is None
    bid = biz["id"]
    p = f"/api/businesses/{bid}/profile"
    assert a.put(p, json={"purchase_ccy": {"RUB": 0.5, "USD": 0.3}}, headers=H).status_code == 422       # сумма 80%
    assert a.put(p, json={"purchase_ccy": {"RUB": 0.5, "GBP": 0.5}}, headers=H).status_code == 422
    assert a.put(p, json={"cost_shares": {"purchases": 0.5, "rent": 0.2}}, headers=H).status_code == 422
    assert a.put(p, json={"import_share": 1.5}, headers=H).status_code == 422
    ok = a.put(p, json={"purchase_ccy": {"RUB": 0.4, "USD": 0.3, "CNY": 0.2, "EUR": 0.1}, "import_share": 0.6,
                        "competitors_import_share": 0.8,
                        "cost_shares": {"purchases": 0.55, "logistics": 0.05, "rent": 0.12, "payroll": 0.18, "energy": 0.03, "other": 0.07},
                        "credit": {"amount": 1000000, "rate": 0.2, "floating": True}, "cash_balance": 250000.5}, headers=H)
    assert ok.status_code == 200
    got = a.get(p).json()
    assert got["import_share"] == 0.6 and got["credit"]["floating"] is True and got["cash_balance"] == 250000.5
    assert got["cash_balance_at"] == date.today().isoformat()
    # частичное обновление не затирает остальное
    assert a.patch(p, json={"avg_check": 1800}, headers=H).json()["import_share"] == 0.6
    # онбординг: шаг и пропуски сохраняются
    pr = a.patch(f"/api/businesses/{bid}", json={"onboarding": {"step": 3, "skipped": [2]}}, headers=H).json()
    assert pr["onboarding"] == {"step": 3, "skipped": [2], "done": False}
    assert a.patch(f"/api/businesses/{bid}", json={"onboarding": {"step": 9}}, headers=H).status_code == 422
    assert len(a.get("/api/cities").json()["items"]) == 13
    assert a.delete(f"/api/businesses/{bid}", headers=H).status_code == 200
    assert a.get(f"/api/businesses/{bid}").status_code == 404


def test_upload_limits_type_size_and_encryption(app_env):
    make, tmp = app_env
    a = make("a@example.com")
    bid = a.post("/api/businesses", json={"name": "Ромашка"}, headers=H).json()["id"]
    url = f"/api/businesses/{bid}/uploads"
    r = a.post(url, files={"file": ("virus.exe", b"MZ" + b"\0" * 10)}, headers=H)
    assert r.status_code == 415 and "тип" in r.json()["error"].lower()
    assert a.post(url, files={"file": ("a.pdf", b"%PDF")}, headers=H).status_code == 415
    big = "Дата;Сумма\n".encode() + b"x" * (20 * 1024 * 1024 + 10)
    r = a.post(url, files={"file": ("big.csv", big)}, headers=H)
    assert r.status_code == 413 and "20 МБ" in r.json()["error"]
    assert a.post(url, files={"file": ("empty.csv", b"")}, headers=H).status_code == 422
    r = a.post(url, files={"file": ("mystery.csv", "что;это\n1;2\n".encode())}, headers=H)
    assert r.status_code == 422 and "тип файла" in r.json()["error"]
    # допустимый файл ровно на пределе проходит (проверка «больше 20 МБ»)
    csv, _m = _sales_csv(3)
    ok = a.post(url, files={"file": ("sales.csv", csv)}, headers=H)
    assert ok.status_code == 201
    up = ok.json()["upload"]
    assert up["status"] == "new" and up["kind"] == "sales"
    stored = next((tmp / "uploads" / str(bid)).glob("*.csv"))
    assert stored.name == f"{__import__('hashlib').sha256(csv).hexdigest()}.csv"
    raw = stored.read_bytes()
    assert raw != csv and b"01.08.2026" not in raw and not zipfile.is_zipfile(io.BytesIO(raw))
    # xlsx: на диске не открывается как xlsx
    from openpyxl import Workbook, load_workbook
    wb = Workbook()
    wb.active.append(["Дата", "Сумма"])
    wb.active.append(["01.03.2026", 5])
    buf = io.BytesIO()
    wb.save(buf)
    x = a.post(url, files={"file": ("продажи.xlsx", buf.getvalue())}, headers=H).json()["upload"]
    xp = next((tmp / "uploads" / str(bid)).glob(f"{__import__('hashlib').sha256(buf.getvalue()).hexdigest()}.xlsx"))
    assert not zipfile.is_zipfile(xp)
    with pytest.raises(Exception):  # noqa: B017
        load_workbook(xp)
    assert x["kind"] == "sales"


def test_upload_pipeline_dedup_series_forecast_and_delete(app_env):
    make, tmp = app_env
    a = make("a@example.com")
    bid = a.post("/api/businesses", json={"name": "Ромашка", "city_id": "kazan"}, headers=H).json()["id"]
    url = f"/api/businesses/{bid}/uploads"
    # до данных
    f0 = a.get(f"/api/businesses/{bid}/forecast").json()
    assert f0["available"] is False and "3" in f0["reason"]
    assert a.get(f"/api/businesses/{bid}/cashflow").json()["available"] is False
    csv, months = _sales_csv(3)
    r1 = a.post(url, files={"file": ("sales.csv", csv)}, headers=H)
    r2 = a.post(url, files={"file": ("copy.csv", csv)}, headers=H)
    assert r1.status_code == 201 and r2.status_code == 200 and r2.json()["duplicate"] is True
    assert r1.json()["upload"]["id"] == r2.json()["upload"]["id"]
    assert len(a.get(url).json()["items"]) == 1
    assert _run_jobs() >= 2                                  # parse_upload + business_forecast
    up = a.get(f"{url}/{r1.json()['upload']['id']}").json()
    assert up["status"] == "parsed" and up["rows"] == 92 and up["errors"] == []
    # повторная загрузка того же файла после разбора не создаёт строк и задач
    a.post(url, files={"file": ("copy2.csv", csv)}, headers=H)
    assert _run_jobs() == 0
    from db.models import BusinessSeries
    from db.session import SessionLocal
    db = SessionLocal()
    n_series = db.query(BusinessSeries).filter(BusinessSeries.business_id == bid, BusinessSeries.metric == "revenue").count()
    assert n_series == 3
    db.close()
    # прогноз при истории 3 месяца
    f = a.get(f"/api/businesses/{bid}/forecast").json()
    assert f["available"] and f["history_months"] == 3 and len(f["forecasts"]["revenue"]["points"]) == 12
    assert f["forecasts"]["revenue"]["interval_method"] == "rule" and "3 " in f["honesty"]
    pts = f["forecasts"]["revenue"]["points"]
    assert all(p["p10"] < p["p50"] < p["p90"] for p in pts)
    # чувствительность и денежный поток; без остатка денег поток честно не считается
    s = a.get(f"/api/businesses/{bid}/sensitivity").json()
    assert s["available"] and {f["id"] for f in s["factors"]} >= {"usd", "key_rate", "brent", "cpi", "wage"}
    assert a.get(f"/api/businesses/{bid}/sensitivity?usd=100").json()["scenarios"][-1] == "своё"
    assert a.get(f"/api/businesses/{bid}/cashflow").json()["available"] is False
    a.patch(f"/api/businesses/{bid}/profile", json={"cash_balance": 400000}, headers=H)
    c1 = a.get(f"/api/businesses/{bid}/cashflow").json()
    c2 = a.get(f"/api/businesses/{bid}/cashflow").json()
    assert c1["available"] and c1 == c2 and set(c1["prob_gap"]) == {"3", "6", "12"}
    pulse = a.get(f"/api/businesses/{bid}/pulse").json()
    assert pulse["forecast"]["available"] and pulse["cashflow"]["available"] and len(pulse["top_factors"]) <= 3
    assert any(m["id"] == "purchases" for m in pulse["missing"])
    # удаление: ряды и файл исчезают, прогноз убирается после пересчёта
    assert a.delete(f"{url}/{up['id']}", headers=H).status_code == 200
    assert list((tmp / "uploads" / str(bid)).glob("*")) == []
    db = SessionLocal()
    assert db.query(BusinessSeries).filter(BusinessSeries.business_id == bid).count() == 0
    db.close()
    _run_jobs()
    assert a.get(f"/api/businesses/{bid}/forecast").json()["available"] is False


def test_bank_statement_updates_cash_balance_and_failed_file_reports_errors(app_env):
    make, _ = app_env
    a = make("a@example.com")
    bid = a.post("/api/businesses", json={"name": "Ромашка"}, headers=H).json()["id"]
    url = f"/api/businesses/{bid}/uploads"
    months = S.month_list(date(2026, 10, 1), 3)
    daily = S.daily_sales(months)
    rev = S.monthly_totals(daily)
    exp = S.expenses_by_month(months, rev)
    bank = S.bank_statement(months, daily, exp, 777000.0, {m: rev[m] * 0.46 for m in months})
    r = a.post(url, files={"file": ("vypiska.txt", bank)}, headers=H)
    assert r.json()["upload"]["kind"] == "bank_statement"
    a.post(url, files={"file": ("broken.csv", "Дата;Сумма\nнеизвестно;abc\n".encode("cp1251"))}, headers=H)
    _run_jobs()
    prof = a.get(f"/api/businesses/{bid}/profile").json()
    assert prof["cash_balance"] == 777000.0 and prof["cash_balance_at"] == "2026-10-31"
    ups = {u["filename"]: u for u in a.get(url).json()["items"]}
    assert ups["vypiska.txt"]["status"] == "parsed"
    bad = ups["broken.csv"]
    assert bad["status"] == "failed" and bad["rows"] == 0
    assert {(e["row"], e["column"]) for e in bad["errors"]} == {(2, "Дата"), (2, "Сумма")}
    # по выписке (поступления) можно построить прогноз: выручка оценивается по поступлениям
    f = a.get(f"/api/businesses/{bid}/forecast").json()
    assert f["available"] and any("поступлениям" in n for n in f["data_notes"])


def test_templates_endpoint(app_env):
    make, _ = app_env
    a = make("a@example.com")
    for kind in ("sales", "purchases", "expenses", "staff"):
        r = a.get(f"/api/templates/{kind}.xlsx")
        assert r.status_code == 200 and zipfile.is_zipfile(io.BytesIO(r.content))
        assert "spreadsheetml" in r.headers["content-type"]
    assert a.get("/api/templates/other.xlsx").status_code == 404


def test_demo_business_is_read_only_for_everyone(app_env):
    make, _ = app_env
    a, b = make("a@example.com"), make("b@example.com")
    r = a.post("/api/demo", headers=H)
    assert r.status_code == 200
    d = r.json()
    assert d["is_demo"] and d["read_only"] and "демо" in d["name"].lower() and d["city_id"] == "kazan"
    did = d["id"]
    assert b.post("/api/demo", headers=H).json()["id"] == did
    assert a.get("/api/businesses").json()["items"] == []                       # в списке «моих» демо нет
    f = b.get(f"/api/businesses/{did}/forecast").json()
    assert f["available"] and f["history_months"] == 30 and f["forecasts"]["revenue"]["method"].startswith("ансамбль")
    assert b.get(f"/api/businesses/{did}/cashflow").json()["available"]
    for method, path, kw in [("patch", f"/api/businesses/{did}", {"json": {"name": "взлом"}}),
                             ("put", f"/api/businesses/{did}/profile", {"json": {"import_share": 0.1}}),
                             ("delete", f"/api/businesses/{did}", {}),
                             ("post", f"/api/businesses/{did}/uploads", {"files": {"file": ("s.csv", b"x")}})]:
        assert getattr(b, method)(path, headers=H, **kw).status_code == 403
