"""Нагрузочный тест CiVion (locust). Каждый виртуальный пользователь входит под load<i>@example.com (см. seed.py) и ходит по экранам.
Запуск без интерфейса, 200 пользователей, 3 минуты (сайт – Next.js на :3011, API – на :8010, 4 процесса: python -m api --workers 4):
    LOAD_WEB=http://127.0.0.1:3011 locust -f scripts/loadtest/locustfile.py --headless -u 200 -r 20 -t 3m --host http://127.0.0.1:8010 --csv reports/load/load
Как в проде: обратный прокси отдаёт /api/* прямо в API, остальное – в Next.js (см. docs/RUNBOOK.md). Страницы (лендинг, вход) идут на LOAD_WEB.
Через встроенный rewrite Next.js (--host на сайт) один процесс node становится узким местом (~35 запросов/с на этой машине): для нагрузки
такая схема не подходит."""

from __future__ import annotations

import itertools
import os
import random

from locust import HttpUser, between, task

PASSWORD = os.environ.get("LOAD_PASSWORD", "load-test-password")
N_USERS = int(os.environ.get("LOAD_USERS", "50"))
WEB = os.environ.get("LOAD_WEB", "").rstrip("/")          # адрес сайта для страниц; пусто – тот же --host
_counter = itertools.count()
TARGETS = ["cpi_yoy_ru", "key_rate", "usd", "unemployment_ru", "cpi_mom_region"]
H = {"X-Requested-With": "civion"}


class Visitor(HttpUser):
    wait_time = between(1, 3)

    def on_start(self) -> None:
        self.idx = next(_counter) % N_USERS
        self.bid = None
        r = self.client.post("/api/auth/login", json={"email": f"load{self.idx}@example.com", "password": PASSWORD}, headers=H, name="POST /api/auth/login")
        if r.status_code == 200:
            lst = self.client.get("/api/businesses", name="GET /api/businesses")
            if lst.status_code == 200 and lst.json().get("items"):
                self.bid = lst.json()["items"][0]["id"]

    @task(3)
    def landing(self) -> None:
        self.client.get(f"{WEB}/", name="GET / (лендинг)")

    @task(1)
    def login_page(self) -> None:
        self.client.get(f"{WEB}/login", name="GET /login")

    @task(4)
    def macro_targets(self) -> None:
        self.client.get("/api/macro/targets", name="GET /api/macro/targets")

    @task(4)
    def macro_forecast(self) -> None:
        with self.client.get(f"/api/macro/forecast/{random.choice(TARGETS)}", name="GET /api/macro/forecast/[id]", catch_response=True) as r:
            if r.status_code in (200, 404):
                r.success()

    @task(5)
    def pulse(self) -> None:
        if self.bid:
            self.client.get(f"/api/businesses/{self.bid}/pulse", name="GET /api/businesses/[id]/pulse")

    @task(2)
    def forecast(self) -> None:
        if self.bid:
            self.client.get(f"/api/businesses/{self.bid}/forecast", name="GET /api/businesses/[id]/forecast")

    @task(2)
    def cashflow(self) -> None:
        if self.bid:
            self.client.get(f"/api/businesses/{self.bid}/cashflow", name="GET /api/businesses/[id]/cashflow")

    @task(1)
    def notifications(self) -> None:
        self.client.get("/api/notifications/unread-count", name="GET /api/notifications/unread-count")
