"""Публикация рядов: проверки качества -> data/series/*.parquet -> data/civion.duckdb (атомарно).

Запуск: python -m engine.jobs.publish_series [--force]
Ряд, не прошедший проверку, не публикуется и пишется в лог; остальные публикуются. Сбой публикации
оставляет прошлые хорошие файлы нетронутыми.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine.sources import registry, store  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="опубликовать, даже если рядов стало сильно меньше")
    args = ap.parse_args()
    rep = store.publish({"quality": registry.quality_cfg()}, force=args.force)
    print(f"опубликовано рядов {rep['series']}, наблюдений {rep['rows']}; по источникам {rep['series_by_source']}")
    if rep["excluded"]:
        print(f"исключено по качеству: {len(rep['excluded'])} (см. data/series/publish_report.json)")


if __name__ == "__main__":
    from engine.runlog import run_logged  # noqa: E402
    run_logged("publish_series", "sources", main)
