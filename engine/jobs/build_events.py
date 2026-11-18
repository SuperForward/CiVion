"""Единая лента событий: RSS, Telegram, акты pravo.gov.ru, налоговые законы, GDELT -> таблица events (data/events.duckdb).

Запуск: python -m engine.jobs.build_events

Склейка дублей между источниками, тип события, регионы, группы ОКВЭД, знак и сила – engine/events/build.py.
Отчёт: reports/events/build.json. После сборки ставит в очередь пересчёт значимости для бизнесов (score_events).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine.events import build  # noqa: E402


def main() -> None:
    r = build.build()
    if not r.get("events"):
        print("лента пуста:", r.get("note", "нет данных"))
        return
    print(f"собрано {r['raw_items']} записей, историй после склейки {r['events']} (склеено {r['duplicates_merged']}); "
          f"с регионом {r['with_region']}, с группой ОКВЭД {r['with_okved']}")
    print("по видам:", r["kind_counts"])
    try:
        from db.session import SessionLocal
        from engine.events import service
        db = SessionLocal()
        try:
            n = service.enqueue_all(db)
        finally:
            db.close()
        print(f"поставлено задач score_events: {n}")
    except Exception as e:      # noqa: BLE001  нет базы операционных данных – оценку посчитает ночной проход
        print(f"оценка значимости не поставлена в очередь: {type(e).__name__}: {e}")


if __name__ == "__main__":
    from engine.runlog import run_logged  # noqa: E402
    run_logged("build_events", "events", main)
