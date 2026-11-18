# CiVion

CiVion – веб-приложение, которое прогнозирует макропоказатели, риски, ниши и налоги для малого бизнеса в России
и переводит их в понятные суммы в рублях и конкретные действия. Тяжёлые расчёты идут в фоновом воркере, сайт
показывает готовые результаты с интервалами, источниками и датами обновления.

Общая идея и метрики – [PLAN.md](PLAN.md), порядок работ – [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md).
Сейчас готов этап 1 (фундамент): движок, воркер, API, операционная база, логи, CI.

## Быстрый старт (Windows, Git Bash или PowerShell)

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt
.venv/Scripts/alembic upgrade head       # создать таблицы
.venv/Scripts/python -m api              # http://127.0.0.1:8000  (/health, /docs)
.venv/Scripts/python -m worker status    # состояние шагов конвейера
.venv/Scripts/python -m pytest -q        # тесты (без данных часть тестов пропускается)
.venv/Scripts/python -m ruff check .     # линтер
```

Тяжёлые модели (Chronos, TimesFM, эмбеддинги новостей) – необязательно: `pip install -r requirements-ml.txt`,
затем `python -m worker models`.

Без `.env` используется SQLite в `data/civion.sqlite`. Всё вместе с PostgreSQL: `cp .env.example .env`, задайте пароль, затем `docker compose up --build`.

## Структура

| папка | что внутри |
|---|---|
| `engine/` | движок: данные, признаки, модели прогноза, детекторы сдвигов, новости, метрики |
| `engine/jobs/` | шаги конвейера: загрузчики источников, сборка данных, бэктесты |
| `worker/` | воркер: расписание, проверки качества, откат к хорошим данным, журнал запусков |
| `api/` | FastAPI: `python -m api` |
| `db/` | модели SQLAlchemy и миграции Alembic (SQLite в разработке, PostgreSQL в проде) |
| `configs/` | настройки конвейера, моделей, источников |
| `reference/` | справочники и разметка |
| `tests/` | pytest |
| `prototype/` | прототип лендинга |
| `web/` | веб-приложение (появится на этапе 4) |

Логи – `logs/<служба>.jsonl` (JSON, у запросов API есть `request_id`), данные – `data/`, отчёты – `reports/`.

## Происхождение движка

Прогнозный движок (конвейер воркера, проверки качества, модели, детекторы сдвигов, загрузчики) перенесён из
прежнего проекта автора – sberindex-forecast. Данные СберИндекса, Росстата, ЦБ и других источников используются
по их лицензиям.
