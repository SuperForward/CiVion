# CiVion

CiVion – веб-приложение, которое прогнозирует макропоказатели, риски, ниши и налоги для малого бизнеса в России
и переводит их в понятные суммы в рублях и конкретные действия. Тяжёлые расчёты идут в фоновом воркере, сайт
показывает готовые результаты с интервалами, источниками и датами обновления.

Общая идея и метрики – [PLAN.md](PLAN.md), порядок работ – [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md).
Готовы этапы 1–10: фундамент, платформа данных ([docs/DATA_SOURCES.md](docs/DATA_SOURCES.md)), макропрогнозы, веб, профиль бизнеса,
ниши, налоги, события, план действий, отчёты, уведомления, админка, помощь и безопасность. Что менялось – [CHANGELOG.md](CHANGELOG.md),
инструкция для пользователей – [docs/USER_GUIDE.md](docs/USER_GUIDE.md), эксплуатация – [docs/RUNBOOK.md](docs/RUNBOOK.md),
безопасность – [docs/SECURITY.md](docs/SECURITY.md).

## Быстрый старт (Windows, Git Bash или PowerShell)

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt
.venv/Scripts/alembic upgrade head       # создать таблицы
.venv/Scripts/python -m api              # http://127.0.0.1:8000  (/health, /docs)
.venv/Scripts/python -m worker status    # состояние шагов конвейера и свежесть источников данных
.venv/Scripts/python -m worker run --fetch  # скачать все источники, проверить, опубликовать ряды в data/civion.duckdb
.venv/Scripts/python -m pytest -q        # тесты (без данных часть тестов пропускается)
.venv/Scripts/python -m ruff check .     # линтер
```

### Веб (Next.js, нужен Node 22+)

```bash
.venv/Scripts/alembic upgrade head                 # таблицы пользователей и сессий (миграция 0002)
.venv/Scripts/python -m api                        # API на :8000 (другой порт: --port 8010)
cd web && npm install
npm run dev                                        # сайт на http://localhost:3000 (/api/* проксируется на API_ORIGIN)
API_ORIGIN=http://127.0.0.1:8000 npm run build && npm start   # боевая сборка; адрес API фиксируется при сборке
npm run lint && npm run e2e                        # линтер; Playwright (нужны запущенные сайт и API, E2E_BASE_URL, Edge/Chrome)
```

Письма (сброс пароля) в разработке пишутся файлами в `logs/outbox/`, настоящая почта не отправляется.
Для запуска через Docker: `docker compose up --build`, сайт – http://localhost:3000.

Тяжёлые модели (Chronos, TimesFM, эмбеддинги новостей) – необязательно: `pip install -r requirements-ml.txt`,
затем `python -m worker models`.

Без `.env` используется SQLite в `data/civion.sqlite`. Всё вместе с PostgreSQL: `cp .env.example .env`, задайте пароль, затем `docker compose up --build`.

## Развёртывание

Коротко (подробно – [docs/RUNBOOK.md](docs/RUNBOOK.md)): VPS в России с Docker, домен и обратный прокси с TLS.

```bash
cp .env.example .env     # задайте POSTGRES_PASSWORD, SECRET_KEY, UPLOAD_KEY, CIVION_ENV=prod, CIVION_PUBLIC_URL, SMTP_*
chown -R 1000:1000 data uploads reports logs      # контейнеры работают не от root
docker compose up -d --build                      # postgres, api (миграции при старте), worker, jobs, web
docker compose --profile telegram up -d           # бот уведомлений (нужен TELEGRAM_BOT_TOKEN)
scripts/backup.sh                                 # резервная копия (cron раз в сутки); Windows – scriptsackup.ps1
```

Без `.env` всё работает локально на SQLite; письма при пустом `SMTP_HOST` пишутся файлами в `logs/outbox/`.
PDF-отчёты печатает установленный Edge, Chrome или Chromium (в Docker-образе – chromium; путь можно задать в `CIVION_BROWSER`).
Дополнительные процессы воркера: `python -m worker jobs` (очередь: файлы, прогнозы, отчёты, рассылка), `python -m worker telegram` (бот),
`python -m worker notify` (разовая рассылка), `python -m worker report <id бизнеса>` (PDF за текущий месяц).
Нагрузочный тест: `scripts/loadtest` (locust). Проверки зависимостей: `pip-audit`, `npm audit --omit=dev`.

## Автотесты интерфейса (Playwright)

Нужны установленный Edge или Chrome (`E2E_CHANNEL`, по умолчанию msedge), собранный и запущенный сайт и API. Порядок:

```bash
# 1. API с отдельной тестовой базой; лимиты входа подняты, очередь задач разбирается внутри API
export DATABASE_URL=sqlite:///data/e2e.sqlite CIVION_INLINE_JOBS=1 CIVION_AUTH_RATE_IP=500 CIVION_AUTH_RATE_EMAIL=500
.venv/Scripts/alembic upgrade head
.venv/Scripts/python -m scripts.e2e_seed          # тестовые пользователи, алерты, демо-бизнес; можно запускать перед каждым прогоном
.venv/Scripts/python -m api --port 8010 &
# 2. сайт (API_ORIGIN фиксируется при сборке)
cd web && API_ORIGIN=http://127.0.0.1:8010 npm run build && npx next start -p 3011 &
# 3. тесты
E2E_BASE_URL=http://127.0.0.1:3011 npm run e2e
```

`scripts/e2e_seed.py` идемпотентен и создаёт: администратора `e2e-admin@example.com`, пользователя `e2e-notify@example.com` с бизнесом и
четырьмя непрочитанными алертами (при каждом запуске они снова становятся непрочитанными, настройки и отчёты пользователя сбрасываются) и демо-бизнес.
Пароль – `E2E_PASSWORD` (по умолчанию `e2e-password-123`, это тестовое значение; спецификации используют его же). При `CIVION_ENV=prod` скрипт отказывается работать.
Переменные: `E2E_BASE_URL` (адрес сайта, по умолчанию http://127.0.0.1:3010), `E2E_CHANNEL`, `CIVION_AUTH_RATE_IP` / `CIVION_AUTH_RATE_EMAIL`
(иначе ограничитель попыток входа остановит регистрации в тестах), при необходимости `CIVION_BUSINESS_DB`, `CIVION_EVENTS_DB`, `CIVION_UPLOADS_DIR`,
`CIVION_REPORTS_DIR`, `CIVION_DEV_KEY_FILE` – чтобы не трогать рабочие данные. Образцы файлов для загрузки сценарии читают из `../tests/fixtures`
относительно `web/` (то есть из `tests/fixtures` в корне; при сборке сайта в другой папке эта структура должна сохраняться).
Сценарий отчётов печатает PDF установленным браузером, поэтому он идёт около минуты.

## Структура

| папка | что внутри |
|---|---|
| `engine/` | движок: данные, признаки, модели прогноза, детекторы сдвигов, новости, метрики |
| `engine/sources/` | коннекторы источников (ЦБ, Мосбиржа, ФНС, ЕМИСС, Росстат, погода, календарь, новости и др.), хранилище рядов, проверки качества |
| `engine/jobs/` | шаги конвейера: загрузчики источников, сборка данных, бэктесты |
| `worker/` | воркер: расписание, проверки качества, откат к хорошим данным, журнал запусков |
| `api/` | FastAPI: `python -m api` |
| `db/` | модели SQLAlchemy и миграции Alembic (SQLite в разработке, PostgreSQL в проде) |
| `configs/` | настройки конвейера, моделей, источников |
| `reference/` | справочники и разметка |
| `tests/` | pytest |
| `prototype/` | прототип лендинга |
| `web/` | веб-приложение: Next.js 15, лендинг `/`, вход, приложение `/app/*`, раздел «Рынок и макро» |

Логи – `logs/<служба>.jsonl` (JSON, у запросов API есть `request_id`), данные – `data/`, отчёты – `reports/`.

## Происхождение движка

Прогнозный движок (конвейер воркера, проверки качества, модели, детекторы сдвигов, загрузчики) перенесён из
прежнего проекта автора – sberindex-forecast. Данные СберИндекса, Росстата, ЦБ и других источников используются
по их лицензиям.
