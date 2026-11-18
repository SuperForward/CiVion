"""Запуск этапа 3.

    python -m engine.macro.run backtest [--only id,id] [--jobs N]   бэктест, метрики, отчёт reports/macro/metrics.md
    python -m engine.macro.run forecast [--only id,id]               прогноз вперёд, сценарии, публикация в DuckDB
    python -m engine.macro.run publish                               пересоздать таблицы DuckDB из reports/macro/*.parquet

Результаты шагов лежат в reports/macro/ (их бэкапит и откатывает воркер):
    backtest_points.parquet – точки бэктеста (target_id, model, entity, origin, h, date, y, yhat)
    model_metrics.parquet, backtest_report.json, metrics.md
    forecasts.parquet, scenarios.parquet, forecast_report.json
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import datetime

import pandas as pd

from engine.macro import backtest as bt
from engine.macro import forecast as fc
from engine.macro import nowcast, report, scenarios, store
from engine.macro import panel as P
from engine.macro import registry as R

log = logging.getLogger("macro")
OUT = store.REPORT_DIR


def _atomic_parquet(df: pd.DataFrame, name: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    tmp = OUT / (name + ".tmp")
    df.to_parquet(tmp, index=False)
    tmp.replace(OUT / name)


def _json(name: str, obj) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def _selected(only: str | None, ts: list[R.Target]) -> list[R.Target]:
    if not only:
        return ts
    want = set(only.split(","))
    unknown = want - {t.id for t in ts}
    if unknown:
        raise SystemExit(f"неизвестные цели: {sorted(unknown)}")
    return [t for t in ts if t.id in want]


def cmd_backtest(only: str | None, n_jobs: int) -> int:
    t0 = time.time()
    cfg, all_t = R.load()
    targets = _selected(only, [t for t in all_t if t.enabled and t.kind == "forecast"])
    con = P.connect()
    try:
        cov = P.covariates(cfg, con)
        prev_pts = pd.read_parquet(OUT / "backtest_points.parquet") if only and (OUT / "backtest_points.parquet").exists() else None
        prev_met = pd.read_parquet(OUT / "model_metrics.parquet") if only and (OUT / "model_metrics.parquet").exists() else None
        prev_rep = json.loads((OUT / "backtest_report.json").read_text(encoding="utf-8")) if only and (OUT / "backtest_report.json").exists() else {}
        pts, met, reps = [], [], dict(prev_rep)
        for t in targets:
            ts = time.time()
            try:
                td = P.load_target(t, con)
                res = bt.run(t, td, cov, cfg.get("model_params", {}), n_jobs)
            except Exception as e:                     # noqa: BLE001  цель без данных не должна ронять остальные
                log.exception("macro_backtest_failed  %s", t.id)
                reps[t.id] = {"error": f"{type(e).__name__}: {e}"}
                print(f"[{t.id}] ОШИБКА: {e}")
                continue
            pts.append(res["points"])
            met.append(res["metrics"])
            reps[t.id] = res["report"]
            print(f"[{t.id}] точек {len(res['points'])}, моделей {len(res['report']['members'])}, {time.time() - ts:.0f} с")
        nres = {}
        if not only or "cpi_mom_ru" in {t.id for t in targets}:
            nres = nowcast.run(con, cfg, cov, run_forward=False)
            reps["nowcast"] = nres.get("report", {})
            if nres.get("points") is not None and len(nres["points"]):
                pts.append(nres["points"])
                met.append(nowcast.evaluate(nres["points"]["target_id"].iloc[0], nres["points"], cfg["defaults"].get("min_cal", 8)))
                print(f"[nowcast] точек {len(nres['points'])}")
            else:
                print(f"[nowcast] пропущен: {reps['nowcast']}")
    finally:
        con.close()
    if not pts:
        print("нет результатов бэктеста", file=sys.stderr)
        return 1
    new_pts = pd.concat(pts, ignore_index=True)
    new_met = pd.concat(met, ignore_index=True)
    if prev_pts is not None:                           # частичный пересчёт: остальные цели остаются
        keep = ~prev_pts["target_id"].isin(new_pts["target_id"].unique())
        new_pts = pd.concat([prev_pts[keep], new_pts], ignore_index=True)
        new_met = pd.concat([prev_met[~prev_met["target_id"].isin(new_met["target_id"].unique())], new_met], ignore_index=True)
    new_met["run_id"] = store.new_run_id()
    _atomic_parquet(new_pts, "backtest_points.parquet")
    _atomic_parquet(new_met, "model_metrics.parquet")
    _json("backtest_report.json", reps)
    disabled = [t for t in all_t if not t.enabled]
    shown = [t for t in all_t if t.enabled and t.kind == "forecast"]
    md = report.render(shown, new_met, reps, disabled, datetime.now().strftime("%d.%m.%Y %H:%M"))
    (OUT / "metrics.md").write_text(md, encoding="utf-8")
    print(f"готово за {time.time() - t0:.0f} с: {OUT / 'metrics.md'}")
    return 0


def cmd_forecast(only: str | None, n_jobs: int) -> int:
    t0 = time.time()
    cfg, all_t = R.load()
    run_id = store.new_run_id()
    pts_file = OUT / "backtest_points.parquet"
    if not pts_file.exists():
        print("нет reports/macro/backtest_points.parquet – сначала macro_backtest", file=sys.stderr)
        return 1
    points = pd.read_parquet(pts_file)
    targets = _selected(only, [t for t in all_t if t.enabled and t.kind == "forecast"])
    con = P.connect()
    rows, reps = [], {}
    try:
        cov = P.covariates(cfg, con)
        for t in targets:
            ts = time.time()
            if t.id not in set(points["target_id"]):
                reps[t.id] = {"error": "нет бэктеста"}
                print(f"[{t.id}] пропущен: нет бэктеста")
                continue
            try:
                td = P.load_target(t, con)
                out, rep = fc.forward(t, td, cov, points, cfg.get("model_params", {}), run_id, n_jobs)
            except Exception as e:                     # noqa: BLE001
                log.exception("macro_forecast_failed  %s", t.id)
                reps[t.id] = {"error": f"{type(e).__name__}: {e}"}
                print(f"[{t.id}] ОШИБКА: {e}")
                continue
            rows.append(out)
            reps[t.id] = rep
            print(f"[{t.id}] строк {len(out)}, {time.time() - ts:.0f} с")
        nres = nowcast.run(con, cfg, cov, run_forward=True)
        reps["nowcast"] = nres.get("report", {})
        nrows = fc.nowcast_rows(nres, points, cfg, run_id)
        if len(nrows):
            rows.append(nrows)
            print(f"[nowcast] {nrows['period'].iloc[0]:%Y-%m}: " +
                  ", ".join(f"{r.model}={r.p50:.2f}" for r in nrows.itertuples()))
        scen, errs = scenarios.build(cfg, [t for t in all_t if t.kind == "scenario"], con)
        for k, v in errs.items():
            print(f"[сценарий {k}] ОШИБКА: {v}")
        reps["scenarios"] = {"errors": errs, "targets": sorted(scen["target_id"].unique()) if len(scen) else []}
    finally:
        con.close()
    forecasts = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()
    if only and (OUT / "forecasts.parquet").exists():          # частичный пересчёт: остальные цели остаются
        old = pd.read_parquet(OUT / "forecasts.parquet")
        forecasts = pd.concat([old[~old["target_id"].isin(forecasts["target_id"].unique())], forecasts], ignore_index=True)
    if forecasts.empty:
        print("нет прогнозов", file=sys.stderr)
        return 1
    scen["run_id"] = run_id
    forecasts["run_id"] = forecasts["run_id"].fillna(run_id)
    _atomic_parquet(forecasts, "forecasts.parquet")
    _atomic_parquet(scen, "scenarios.parquet")
    _json("forecast_report.json", reps)
    runs = store.log_run("macro_forecast", "ok", t0, len(forecasts), f"прогнозов {len(forecasts)}, сценариев {len(scen)}", run_id)
    store.publish_from_reports(runs)
    print(f"готово за {time.time() - t0:.0f} с: прогнозов {len(forecasts)}, сценариев {len(scen)}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["backtest", "forecast", "publish"])
    ap.add_argument("--only", help="id целей через запятую")
    ap.add_argument("--jobs", type=int, default=-1)
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if a.cmd == "backtest":
        return cmd_backtest(a.only, a.jobs)
    if a.cmd == "forecast":
        return cmd_forecast(a.only, a.jobs)
    store.publish_from_reports()
    return 0


if __name__ == "__main__":
    sys.exit(main())
