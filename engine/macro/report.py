"""Отчёт reports/macro/metrics.md: по таблице на цель (MAE / WAPE / MASE по горизонтам, покрытие 80%)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from engine.macro.registry import Target

MAIN = ["naive", "seasonal_naive", "seasonal_naive_drift", "ets", "sarimax", "theta", "prophet", "gbm_global", "var", "bvar",
        "chronos", "timesfm", "nowcast_dfm", "nowcast_bridge", "mean_all"]


def _f(x, nd=3) -> str:
    return "–" if x is None or (isinstance(x, float) and not np.isfinite(x)) else f"{x:.{nd}f}"


def _pct(x) -> str:
    return "–" if x is None or not np.isfinite(x) else f"{100 * x:.0f}%"


def verdict(m: pd.DataFrame) -> str:
    """Короткий вывод по цели: бьёт ли mean_all сезонный наивный и Prophet на каждом горизонте."""
    out = []
    for h, g in m.groupby("horizon"):
        g = g.set_index("model")
        if "mean_all" not in g.index:
            continue
        mae = g["mae"]
        bits = []
        if "seasonal_naive" in g.index:
            bits.append(f"{'лучше' if mae['mean_all'] < mae['seasonal_naive'] else 'хуже'} сезонного наивного ({mae['mean_all'] / mae['seasonal_naive'] - 1:+.0%})")
        if "prophet" in g.index:
            bits.append(f"{'лучше' if mae['mean_all'] < mae['prophet'] else 'хуже'} Prophet ({mae['mean_all'] / mae['prophet'] - 1:+.0%})")
        best = mae.idxmin()
        out.append(f"h={h}: mean_all " + ", ".join(bits) + f"; лучшая по MAE – {best}")
    return "\n".join(f"- {x}" for x in out)


def render(targets: list[Target], metrics: pd.DataFrame, reports: dict, disabled: list[Target], generated: str) -> str:
    L = ["# Макропрогнозы: качество на бэктесте", "",
         f"Сформирован {generated}. Файл генерируется воркером (шаг `macro_backtest`), в git не хранится.", "",
         "Бэктест скользящим origin без утечек, оценка на общих точках (entity, origin, h): MAE и WAPE в единицах цели, "
         "MASE = MAE модели / MAE сезонного наивного на тех же точках, coverage80 – покрытие честного конформного интервала "
         "80% (калибровка только по остаткам, известным на дату origin). `mean_all` – простое среднее всех членов набора.", ""]
    for t in targets:
        m = metrics[metrics["target_id"] == t.id]
        if m.empty:
            continue
        r = reports.get(t.id, {})
        L += [f"## {t.id} – {t.name}", "",
              f"Единицы: {t.unit or '–'}; уровень: {t.level}; origin: {r.get('origins', '–')} ({r.get('n_origins', '–')}), "
              f"общих точек на модель: {r.get('common_points', '–')}; версий данных (дней загрузки): {r.get('n_vintage_days', '–')}.", ""]
        if r.get("dropped"):
            L.append("Исключены из ансамбля: " + "; ".join(f"{k} ({v})" for k, v in r["dropped"].items()) + ".")
        if r.get("skipped"):
            L.append("Пропущены: " + "; ".join(f"{k} ({v})" for k, v in r["skipped"].items()) + ".")
        bad = {k: n for k, n in (r.get("failed") or {}).items() if n[0]}
        if bad:
            L.append("Сбои моделей (прогнозов не получено): " + "; ".join(f"{k}: {n[0]} (напр. {n[1]})" for k, n in bad.items()) + ".")
        L.append("")
        hs = sorted(m["horizon"].unique())
        head = "| модель | " + " | ".join(f"h={h}: MAE / WAPE / MASE / cov80" for h in hs) + " |"
        L += [head, "|---|" + "---|" * len(hs)]
        order = [x for x in MAIN if x in set(m["model"])] + sorted(set(m["model"]) - set(MAIN))
        for model in order:
            cells = []
            for h in hs:
                g = m[(m["model"] == model) & (m["horizon"] == h)]
                if g.empty:
                    cells.append("–")
                    continue
                g = g.iloc[0]
                cells.append(f"{_f(g['mae'], 3)} / {_pct(g['wape']) if g['wape'] >= 0.01 else _f(g['wape'] * 100, 2) + '%'} / "
                             f"{_f(g['mase'], 2)} / {_pct(g['coverage80'])}")
            L.append(f"| {'**' + model + '**' if model == 'mean_all' else model} | " + " | ".join(cells) + " |")
        L += ["", verdict(m), ""]
        cal = m[m["model"] == "mean_all"][["horizon", "cal_window", "q_lo", "q_hi", "n_eval_cov"]]
        if len(cal):
            L.append("Калибровка интервала mean_all (окно, смещения P10/P90, остатков в проверке покрытия): " +
                     "; ".join(f"h={int(r.horizon)}: {r.cal_window}, [{_f(r.q_lo, 3)}; {_f(r.q_hi, 3)}], {int(r.n_eval_cov)}"
                               for r in cal.itertuples()) + ".")
            L.append("")
    if disabled:
        L += ["## Выключенные цели", ""]
        L += [f"- **{t.id}** – {t.name}. {' '.join(t.reason.split())}" for t in disabled]
        L.append("")
    return "\n".join(L)
