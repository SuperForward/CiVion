#!/usr/bin/env bash
# Резервная копия CiVion: операционная база (PostgreSQL через pg_dump или копия SQLite), файлы DuckDB и зашифрованные загрузки.
# Запуск:  scripts/backup.sh            (из корня проекта; можно из cron)
# Настройки (переменные окружения или .env в корне):
#   BACKUP_DIR       куда складывать архивы            (по умолчанию ./backups)
#   RETENTION_DAYS   сколько дней хранить архивы        (по умолчанию 14)
#   DATABASE_URL     postgresql://... или sqlite:///... (по умолчанию data/civion.sqlite)
# Ключи UPLOAD_KEY и SECRET_KEY в архив НЕ входят: храните их отдельно (без ключа загрузки не расшифровать).
# Восстановление – docs/RUNBOOK.md, раздел «Резервные копии».
set -euo pipefail
cd "$(dirname "$0")/.."

if [ -f .env ]; then set -a; . ./.env; set +a; fi
BACKUP_DIR="${BACKUP_DIR:-./backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
DATABASE_URL="${DATABASE_URL:-sqlite:///data/civion.sqlite}"
STAMP="$(date +%Y%m%d-%H%M%S)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$BACKUP_DIR" "$WORK/pack"

case "$DATABASE_URL" in
  postgres*)
    command -v pg_dump >/dev/null || { echo "pg_dump не найден: установите postgresql-client" >&2; exit 1; }
    URL="${DATABASE_URL/postgresql+psycopg:/postgresql:}"
    pg_dump --format=custom --no-owner --file="$WORK/pack/civion.pgdump" "$URL"
    echo "PostgreSQL: дамп готов"
    ;;
  sqlite*)
    DB="${DATABASE_URL#sqlite:///}"
    if [ -f "$DB" ]; then
      if command -v sqlite3 >/dev/null; then sqlite3 "$DB" ".backup '$WORK/pack/civion.sqlite'"; else cp "$DB" "$WORK/pack/civion.sqlite"; fi
      echo "SQLite: копия готова"
    else
      echo "SQLite: файл $DB не найден, пропускаю" >&2
    fi
    ;;
  *) echo "Неизвестный DATABASE_URL, базу не копирую" >&2 ;;
esac

# DuckDB: ряды, макро, бизнес, ниши, события (копирование файла; воркер пишет атомарно, при активной записи повторите)
mkdir -p "$WORK/pack/data"
for f in data/*.duckdb; do [ -f "$f" ] && cp "$f" "$WORK/pack/data/"; done
# загрузки клиентов уже зашифрованы Fernet; отчёты PDF – по желанию
[ -d uploads ] && cp -r uploads "$WORK/pack/uploads"
if [ -d reports/business ]; then mkdir -p "$WORK/pack/reports" && cp -r reports/business "$WORK/pack/reports/business"; fi

BACKUP_DIR="$(cd "$BACKUP_DIR" && pwd)"
ARCHIVE="$BACKUP_DIR/civion-$STAMP.tar.gz"
# архив пишется из каталога назначения с относительным именем (tar в Git Bash принимает «C:» за имя хоста)
(cd "$BACKUP_DIR" && tar -czf "civion-$STAMP.tar.gz" -C "$WORK/pack" .)
chmod 600 "$ARCHIVE" 2>/dev/null || true
echo "Готово: $ARCHIVE ($(du -h "$ARCHIVE" | cut -f1))"

# хранение: удаляем архивы старше RETENTION_DAYS
find "$BACKUP_DIR" -maxdepth 1 -name 'civion-*.tar.gz' -mtime +"$RETENTION_DAYS" -print -delete
