# CiVion

CiVion – веб-приложение, которое прогнозирует макропоказатели, риски, ниши и налоги для малого бизнеса в России
и переводит их в понятные суммы в рублях и конкретные действия. Тяжёлые расчёты идут в фоновом воркере, сайт
показывает готовые результаты с интервалами, источниками и датами обновления.

Общая идея и метрики – [PLAN.md](PLAN.md), порядок работ – [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md).
Готовы этап 1 (фундамент: движок, воркер, API, операционная база, логи, CI) и этап 2 (платформа данных: коннекторы
источников, единое хранилище рядов, проверки качества и свежесть, см. [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md)).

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
