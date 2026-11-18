"""Веб-сервер: REST API отвечает, запись закрыта по умолчанию."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import store  # noqa: E402

HAS_DATA = not store.load("spending_mo").empty


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("CIVION_ALLOW_WRITE", raising=False)
    from fastapi.testclient import TestClient
    import api.app as srv
    monkeypatch.setattr(srv, "WRITE", False)
    return TestClient(srv.app)


def test_write_is_closed_by_default(client):
    r = client.post("/api/recalc/auto")
    assert r.status_code == 403 and "только для чтения" in r.json()["error"]
    assert client.post("/api/auto-update").json() == {"action": "off"}


def test_health_and_docs(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok", "app": "CiVion"}
    assert client.get("/docs").status_code == 200
    assert "/api/summary" in client.get("/openapi.json").json()["paths"]


def test_request_id_header(client):
    rid = client.get("/health").headers["X-Request-ID"]
    assert len(rid) == 36 and rid != client.get("/health").headers["X-Request-ID"]


@pytest.mark.skipif(not HAS_DATA, reason="нужны данные")
def test_read_endpoints(client):
    for url in ["/api/summary", "/api/models", "/api/horizons", "/api/cpd", "/api/results", "/api/status",
                "/api/mo?query=Орск", "/api/mo/53723000", "/api/mo/53723000/forecast", "/api/cpd/53723000"]:
        r = client.get(url)
        assert r.status_code == 200 and "error" not in r.json(), (url, r.text[:200])
    assert client.get("/api/status").json()["read_only"] is True
    assert client.get("/api/mo", params={"query": "Орск"}).json()["items"][0]["oktmo"] == "53723000"
