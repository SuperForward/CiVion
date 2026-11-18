"""Один источник: скачать, разобрать, проверить, дописать в хранилище рядов.

Запуск: python -m engine.jobs.run_source <имя>   (имена – configs/sources.yaml)

Код выхода 3 – источник недоступен (воркер считает это «отложено», а не сбоем): прошлые данные
остаются как были.
"""

import argparse
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from engine.logs import get as slog  # noqa: E402
from engine.sources import quality, registry, store  # noqa: E402
from engine.sources.base import SourceUnavailable  # noqa: E402

UNAVAILABLE = 3
log = logging.getLogger("sources")


def run(name: str) -> int:
    cfg = registry.load()
    ents = registry.entries(cfg)
    if name not in ents:
        print(f"неизвестный источник {name}: есть {', '.join(ents)}")
        return 2
    e = ents[name]
    now = pd.Timestamp.now().replace(microsecond=0)
    if not e.enabled:
        slog("sources").info("source_disabled", source=name, reason=e.note or "enabled: false в configs/sources.yaml")
        print(f"{name}: источник отключён ({e.note or 'enabled: false'}), пропускаю")
        store.write_status(name, state="disabled")
        return 0
    src = registry.build(e)
    ctx = src.context()
    t0 = time.perf_counter()
    store.write_status(name, last_attempt=str(now))
    try:
        res = src.fetch(ctx)
        df = src.parse(ctx)
        metas = src.meta()
    except SourceUnavailable as ex:
        store.write_status(name, state="failed", error=str(ex)[:500])
        slog("sources").warning("source_unavailable", source=name, error=str(ex)[:500])
        print(f"{name}: источник недоступен, скачивание отложено: {ex}")
        return UNAVAILABLE
    except Exception as ex:  # noqa: BLE001  сбой разбора: прошлые данные остаются, причина – в статусе и логе
        store.write_status(name, state="failed", error=f"{type(ex).__name__}: {ex}"[:500])
        slog("sources").exception("source_failed", source=name)
        raise
    # структурные проверки (период, число, дубли): плохой ряд не попадает в хранилище; скачки и свежесть
    # проверяются при публикации (publish_series), чтобы ряд оставался в хранилище, а не терялся навсегда
    freq_of = {m.series_id: m.freq for m in metas}
    bad = quality.check(df, freq_of, registry.quality_cfg(cfg), stale=False, jumps=False)
    if bad:
        print(f"{name}: рядов не прошло проверку {len(bad)}: {sorted(bad)[:5]}")
        df = df[~df["series_id"].isin(bad)]
    known = set(freq_of)
    unknown = set(df["series_id"]) - known
    if unknown:
        raise RuntimeError(f"{name}: нет описания (meta) для рядов {sorted(unknown)[:5]}")
    info = store.ingest(name, df, [m for m in metas if m.series_id in set(df["series_id"])], e.lag_days, now)
    store.write_status(name, state="ok", error="", last_success=str(now), rows=info["rows"], series=info["series"],
                       new_rows=info["new_rows"], excluded=len(bad), changed_files=len(res.changed),
                       notes=res.notes[:10], duration_s=round(time.perf_counter() - t0, 1),
                       last_period=str(info["last_period"]), next_expected=str(info["next_expected_median"]))
    slog("sources").info("source_ok", source=name, rows=info["rows"], series=info["series"], new_rows=info["new_rows"],
                         changed_files=len(res.changed), notes=res.notes[:10])
    print(f"{name}: рядов {info['series']}, наблюдений {info['rows']} (новых {info['new_rows']}), "
          f"файлов изменилось {len(res.changed)}, без изменений {len(res.unchanged)}"
          + (f"; замечания: {res.notes[:5]}" if res.notes else ""))
    return 0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("name")
    code = run(ap.parse_args().name)
    if code:
        raise SystemExit(code)


if __name__ == "__main__":
    from engine.runlog import run_logged  # noqa: E402
    run_logged("run_source", "sources", main)
