"""Шаги этапа 6 из командной строки (и для воркера): python -m engine.niches.run <шаг> [--fetch]

  registry     разобрать архивы реестра МСП из data/raw/msp (--fetch: сначала скачать свежий срез и срез годом раньше);
               уже разобранные срезы пропускаются
  okved        собрать reference/okved2.csv из названий в реестре
  trends       Google Trends по нишам (вежливо, останавливается на 429; --limit N – не больше N запросов; --regions – ещё и регионы)
  seasonality  сезонные профили всех ниш и городов -> niche_seasonality
  adjacency    смежные ниши -> niche_adjacent
  competition  плотность МСП -> niche_competition
  indices      индексы -> niche_index
  nightly      competition, seasonality, adjacency, indices (без скачивания и разбора реестра)
Код возврата 3 – источник недоступен (шаг «отложено»)."""

from __future__ import annotations

import argparse
import json
import logging
import sys

import yaml

from datetime import datetime

from engine.config import CONFIGS_DIR, REPORTS_DIR
from engine.niches import adjacency, competition, indices, okved, registry, season, trends

log = logging.getLogger("niches")


def city_ids() -> list[str]:
    with open(CONFIGS_DIR / "cities.yaml", encoding="utf-8") as f:
        return [c["code"] for c in yaml.safe_load(f)["cities"]]


def step_registry(fetch: bool = False, force: bool = False) -> dict:
    from engine.sources.base import SourceUnavailable
    zips = []
    if fetch:
        try:
            zips = registry.fetch_needed()
        except SourceUnavailable as e:
            log.warning("registry_fetch_failed  %s", e)
            if not list(registry.MSP_DIR.glob("data-*.zip")):
                raise
    zips = zips or sorted(registry.MSP_DIR.glob("data-*.zip"), key=registry.snapshot_name)
    done = set(registry.available_snapshots())
    out = {}
    for z in zips:
        snap = registry.snapshot_name(z)
        if snap in done and not force:
            out[snap] = "уже разобран"
            continue
        out[snap] = registry.parse_archive(z)
    return out


def mark(step: str, result: dict) -> None:
    """Отметка о выполненном шаге: reports/niches/<шаг>.json (по ней воркер видит, что шаг свежий; на неё опираются следующие шаги)."""
    d = REPORTS_DIR / "niches"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{step}.json").write_text(json.dumps({"step": step, "at": datetime.now().isoformat(timespec="seconds"), "result": result},
                                               ensure_ascii=False, default=str, indent=1), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=["registry", "okved", "trends", "seasonality", "adjacency", "competition", "indices", "nightly"])
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--force", action="store_true", help="registry: разобрать заново, даже если срез уже разобран")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--regions", action="store_true")
    ap.add_argument("--pause", type=float, default=None)
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    from engine.sources.base import SourceUnavailable
    try:
        steps = {"nightly": ["competition", "seasonality", "adjacency", "indices"]}.get(a.step, [a.step])
        for s in steps:
            if s == "registry":
                res = step_registry(a.fetch, a.force)
            elif s == "okved":
                res = {"rows": len(okved.build())}
            elif s == "trends":
                geos = ["RU"] + ([trends.REGION_GEO[c] for c in city_ids()] if a.regions else [])
                res = trends.collect(geos=geos, max_requests=a.limit, pause_s=a.pause)
            elif s == "seasonality":
                res = season.compute_all(city_ids())
            elif s == "adjacency":
                res = adjacency.run()
            elif s == "competition":
                res = competition.run()
            else:
                res = indices.run(city_ids())
            print(s, json.dumps(res, ensure_ascii=False, default=str), flush=True)
            mark(s, res)
    except SourceUnavailable as e:
        print(f"отложено: {e}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
