# Руководство по эксплуатации CiVion

Для администратора: развёртывание на VPS в России, настройка окружения, миграции, резервные копии, ротация ключей, действия при инциденте и чек-лист того, что осталось до настоящего запуска.

## 1. Состав и требования

| Сервис | Что делает | Образ / команда |
|---|---|---|
| `postgres` | операционная база: пользователи, бизнесы, задачи, уведомления | `postgres:16` |
| `api` | FastAPI, `:8000` (наружу не публикуется) | `python -m api --host 0.0.0.0` |
| `worker` | расписание данных и пересчётов | `python -m worker loop` |
| `jobs` | очередь задач: разбор файлов, прогнозы, отчёты PDF, рассылка уведомлений | `python -m worker jobs` |
| `telegram` | long-poll бота для привязки чатов (по желанию) | `python -m worker telegram` |
| `web` | Next.js, `:3000` | `next start` |
| обратный прокси | TLS, публичный домен | nginx или Caddy на хосте |

VPS: от 2 vCPU, 4 ГБ ОЗУ, 40 ГБ диска (Ubuntu 22.04/24.04, Docker Engine с плагином compose). Тяжёлые модели (`requirements-ml.txt`) требуют ещё ~4 ГБ диска и ОЗУ: без них CiVion работает на базовых моделях.

## 2. Развёртывание с нуля

```bash
git clone <адрес репозитория> civion && cd civion
cp .env.example .env
# отредактируйте .env (см. раздел 3): пароль базы, SECRET_KEY, UPLOAD_KEY, CIVION_ENV=prod, CIVION_PUBLIC_URL
docker compose up -d --build
docker compose ps            # все сервисы healthy / running
curl -s http://127.0.0.1:8000/health
```

Первый запуск: `api` сам выполняет `alembic upgrade head`. Данные ряда загружаются воркером (`docker compose logs -f worker`); первый полный пересчёт занимает от десятков минут. Чтобы не ждать, можно взять снимок данных: `docker compose exec worker python -m worker snapshot fetch`.

Первого администратора назначьте вручную после регистрации:

```bash
docker compose exec api python -c "from db.session import SessionLocal; from db.models import User; from sqlalchemy import select; s=SessionLocal(); u=s.scalar(select(User).where(User.email=='admin@вашдомен.ru')); u.role='admin'; s.commit()"
```

Обратный прокси (пример Caddy, TLS получается автоматически):

```
civion.example.ru {
    handle /api/* {
        reverse_proxy 127.0.0.1:8000      # API напрямую: через встроенный rewrite Next.js один процесс node упирается примерно в 35 запросов/с
    }
    handle {
        reverse_proxy 127.0.0.1:3000
    }
}
```

API стоит запускать в несколько процессов: `CIVION_API_WORKERS=4` в `.env` (кэши и ограничитель попыток – свои в каждом процессе). Пул соединений с базой – `CIVION_DB_POOL` (по умолчанию 20) и `CIVION_DB_OVERFLOW` (40): суммарно по всем процессам не больше `max_connections` PostgreSQL (по умолчанию 100).

В `.env` задайте `CIVION_TRUST_PROXY=1`, чтобы лимиты попыток входа считались по настоящему IP. Заголовки безопасности (CSP, HSTS, X-Frame-Options, Referrer-Policy, Permissions-Policy) выставляют сами сайт и API; HSTS включается при `CIVION_ENV=prod`.

## 3. Переменные окружения

См. `.env.example`: каждая переменная описана. Обязательные в проде: `CIVION_ENV=prod`, `POSTGRES_PASSWORD`, `DATABASE_URL`, `SECRET_KEY`, `UPLOAD_KEY` (без него приложение в проде не стартует), `CIVION_PUBLIC_URL`. Для почты – `SMTP_*`; для Telegram – `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME`; сообщения администратору – `ADMIN_TELEGRAM_CHAT_ID`. Секреты хранятся только в `.env` на сервере (права `600`), в git их нет.

## 4. Миграции и обновление

```bash
git pull
docker compose build
docker compose up -d            # api применяет миграции при старте
docker compose exec api alembic current
```

Перед обновлением с миграциями – резервная копия (раздел 5). Откат одной миграции: `docker compose exec api alembic downgrade -1` (данные таблиц этапа, которых нет в старой схеме, будут потеряны).

## 5. Резервные копии

Скрипт `scripts/backup.sh` (Linux) или `scripts/backup.ps1` (Windows) делает архив: дамп PostgreSQL (`pg_dump`, если `DATABASE_URL` указывает на PostgreSQL) или копия SQLite; файлы DuckDB из `data/`; зашифрованные загрузки `uploads/`; PDF-отчёты. Хранение – `RETENTION_DAYS` (по умолчанию 14 дней). Ключи `UPLOAD_KEY` и `SECRET_KEY` в архив не входят: храните их отдельно (менеджер паролей, второй носитель).

Ежедневно по cron на хосте (внутри контейнера `postgres` нет `bash`-скрипта, поэтому запуск – на хосте, нужен `postgresql-client`):

```
15 3 * * *  cd /opt/civion && BACKUP_DIR=/var/backups/civion ./scripts/backup.sh >> /var/log/civion-backup.log 2>&1
```

Копии стоит выгружать на другой сервер или в объектное хранилище (rclone, rsync): копия на том же диске не защищает от потери диска.

### Восстановление

```bash
docker compose down
mkdir /tmp/restore && tar -xzf civion-YYYYMMDD-HHMMSS.tar.gz -C /tmp/restore
docker compose up -d postgres
# PostgreSQL:
docker compose exec -T postgres pg_restore --clean --if-exists --no-owner -U civion -d civion < /tmp/restore/civion.pgdump
# SQLite (dev):  cp /tmp/restore/civion.sqlite data/civion.sqlite
cp /tmp/restore/data/*.duckdb data/
cp -r /tmp/restore/uploads ./uploads          # те же ключи UPLOAD_KEY, что при копировании
docker compose up -d
```

Раз в квартал проверяйте восстановление на тестовом сервере: копия, которую не пробовали восстановить, копией не считается.

## 6. Ротация ключей

* **SECRET_KEY** (подпись служебных токенов). Сгенерируйте новый (`python -c "import secrets; print(secrets.token_urlsafe(48))"`), поменяйте в `.env`, `docker compose up -d`. Сессии входа хранятся в базе (хэш токена), поэтому пользователей это не разлогинивает.
* **UPLOAD_KEY** (шифрование загруженных файлов, Fernet). Ключ менять нельзя «просто так»: старые файлы перестанут расшифровываться. Порядок: 1) сделайте копию; 2) остановите `api` и `jobs`; 3) выполните перешифровку `python -m engine.business.storage rotate --old СТАРЫЙ --new НОВЫЙ` (перешифровывает все файлы в `uploads/`); 4) пропишите новый ключ в `.env`; 5) запустите сервисы и проверьте разбор любого файла. Старый ключ храните до проверки.
* **Пароль PostgreSQL**: `ALTER USER civion PASSWORD '...'`, затем `.env` (`POSTGRES_PASSWORD`, `DATABASE_URL`), `docker compose up -d`.
* **Токен Telegram-бота**: перевыпустите у BotFather (`/revoke`), обновите `.env`, перезапустите `telegram` и `jobs`.
* **Пароль SMTP**: смените у провайдера, обновите `.env`, перезапустите `jobs`.

## 7. Мониторинг и ежедневная проверка

* `/app/admin` (роль admin): свежесть источников, последние запуски воркера и сбои, дрейф точности макромоделей, очередь задач (упавшие задачи можно повторить), пользователи, очередь изменений налогового законодательства.
* `docker compose ps`, `docker compose logs --tail=100 api worker jobs`.
* Логи – `logs/<служба>.jsonl` (JSON, у запросов есть `request_id`), хранятся 30 дней.
* Сообщения администратору в Telegram о сбое источника дольше двух интервалов опроса: задайте `ADMIN_TELEGRAM_CHAT_ID`.

## 8. Чек-лист при инциденте

1. **Зафиксировать:** время, что видит пользователь, `request_id` из логов.
2. **Оценить:** сайт недоступен / данные не обновляются / подозрение на утечку или взлом.
3. **Недоступность:** `docker compose ps`; `curl http://127.0.0.1:8000/health`; перезапуск `docker compose restart api web`; место на диске (`df -h`), память (`free -m`).
4. **Данные не обновляются:** админка → источники; `docker compose logs worker`; повторить `docker compose exec worker python -m worker run --fetch`.
5. **Упавшие задачи:** админка → очередь → «Повторить»; ошибка видна в таблице.
6. **Подозрение на компрометацию:** сменить `SECRET_KEY`, пароль базы, токены; отключить подозрительные аккаунты в админке (сессии закрываются сразу); проверить `audit_log` (вход, удаление, выгрузка, скачивание отчётов); при подтверждении утечки персональных данных уведомить Роскомнадзор в течение 24 часов (первичное) и 72 часов (результаты расследования) по ч. 3.1 ст. 21 152-ФЗ, пользователей – по закону.
7. **Восстановление из копии:** раздел 5.
8. **После:** разбор причин, запись в журнал инцидентов, исправление, при необходимости тест, правка этого документа.

## 9. Безопасность

Чек-лист статусов – [SECURITY.md](SECURITY.md). Все изменяющие запросы требуют заголовок `X-Requested-With: civion`; пароли хранятся как argon2; загрузки шифруются Fernet; сессии на сервере; удаление аккаунта (`DELETE /api/me` с паролем) стирает пользователя, бизнесы, ряды, загрузки, прогнозы, отчёты и сессии.

## 10. Что осталось до настоящего запуска (чек-лист)

- [ ] **Хостинг:** арендовать VPS в РФ (152-ФЗ: персональные данные граждан РФ хранятся в РФ), Docker, фаервол (открыть только 22, 80, 443), SSH по ключам, автообновления безопасности.
- [ ] **Домен и TLS:** купить домен, A-запись на VPS, обратный прокси с сертификатом, `CIVION_PUBLIC_URL=https://…`, `CIVION_ENV=prod`, `CIVION_TRUST_PROXY=1`.
- [ ] **SMTP:** завести почтовый сервис (Яндекс 360, Mail.ru для бизнеса или SMTP-провайдер), SPF/DKIM/DMARC для домена; заполнить `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`; проверить письмо сброса пароля и сводку.
- [ ] **Telegram-бот:** создать бота у BotFather, записать `TELEGRAM_BOT_TOKEN` и `TELEGRAM_BOT_USERNAME`, запустить сервис `telegram`; узнать свой chat id для `ADMIN_TELEGRAM_CHAT_ID`.
- [ ] **Telegram api_id / api_hash** (для источника каналов, `my.telegram.org`): `TELEGRAM_API_ID`, `TELEGRAM_API_HASH`, авторизованная сессия `TELEGRAM_SESSION`; источник выключен по умолчанию (`enabled: false`).
- [ ] **Ключи:** сгенерировать `UPLOAD_KEY`, `SECRET_KEY`, пароль PostgreSQL; сохранить копию ключей отдельно от серверов.
- [ ] **Резервные копии:** cron на `scripts/backup.sh`, выгрузка на внешнее хранилище, пробное восстановление.
- [ ] **Юридическое:** оферта и политика конфиденциальности (проверить юристом), согласие на обработку ПД, уведомление Роскомнадзора об обработке ПД, назначение ответственного, лицензии данных (СберИндекс CC BY-SA – указание источника).
- [ ] **Данные:** первый полный пересчёт, проверка свежести источников в админке, при необходимости `requirements-ml.txt` и `python -m worker models`.
- [ ] **Наблюдаемость:** внешняя проверка доступности (UptimeRobot или аналог) на `/health`, ротация логов.
- [ ] **Нагрузка и безопасность:** повторить нагрузочный тест (`scripts/loadtest`) на боевом сервере; `pip-audit` и `npm audit --omit=dev` перед каждым релизом.
- [ ] **Закрытая бета:** 5–10 тестовых пользователей, сбор отзывов, включение платных тарифов позже.
