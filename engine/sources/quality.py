"""Проверки качества рядов. Ряд, не прошедший проверку, не публикуется (и пишется в лог),
остальные ряды публикуются как обычно.

Проверки по каждому ряду:
  period   – период разбирается как дата;
  numeric  – значение числовое и конечное;
  dup      – нет дублей (series_id, period);
  jumps    – доля скачков месяц к месяцу больше 100% не выше порога (только для строго положительных
             рядов; сезонные величины вроде осадков исключены шаблонами quality.jump_skip в sources.yaml);
  stale    – последний период не старше предела для частоты (stale_days в sources.yaml; для источника
             можно задать свои пределы).
"""

from __future__ import annotations

import logging
import fnmatch
from collections import defaultdict

import numpy as np
import pandas as pd

from engine.logs import get as slog

log = logging.getLogger("sources")
DEFAULTS = {
    "max_jump_share": 0.05,
    "jump_min_points": 8,
    "stale_days": {"D": 14, "W": 45, "M": 130, "Q": 250, "Y": 800},
}


def _jump_share(s: pd.Series, freq: str) -> float | None:
    """Доля переходов, где значение изменилось больше чем на 100% (месяц к месяцу)."""
    if freq in ("D", "W"):
        s = s.resample("MS").mean()
    s = s.dropna()
    if len(s) < 2 or (s <= 0).any():
        return None
    ch = s.pct_change().abs().dropna()
    return float((ch > 1).mean()) if len(ch) else None


def check(df: pd.DataFrame, freq_of: dict[str, str], cfg: dict | None = None, today=None,
          stale: bool = True, jumps: bool = True, source_of: dict[str, str] | None = None) -> dict[str, list[str]]:
    """Возвращает {series_id: [причины]} только для рядов, не прошедших проверку."""
    cfg = {**DEFAULTS, **(cfg or {})}
    today = pd.Timestamp(today or pd.Timestamp.today()).normalize()
    problems: dict[str, list[str]] = defaultdict(list)
    if df.empty:
        return {}
    sid = df["series_id"]
    period = pd.to_datetime(df["period"], errors="coerce")
    for s in sid[period.isna()].unique():
        problems[s].append("period: период не разбирается как дата")
    val = pd.to_numeric(df["value"], errors="coerce")
    for s in sid[val.isna() | np.isinf(val)].unique():
        problems[s].append("numeric: нечисловое значение")
    for s in sid[df.duplicated(["series_id", "period"], keep=False)].unique():
        problems[s].append("dup: дубли (series_id, period)")

    ok = df.assign(period=period, value=val)
    ok = ok[~ok["series_id"].isin(problems) & ok["period"].notna() & ok["value"].notna()]
    stale_days = cfg["stale_days"]
    for s, g in ok.groupby("series_id", sort=False):
        freq = freq_of.get(s, "M")
        g = g.sort_values("period")
        skip = any(fnmatch.fnmatch(s, pat) for pat in cfg.get("jump_skip") or [])
        if jumps and len(g) >= cfg["jump_min_points"] and not skip:
            share = _jump_share(g.set_index("period")["value"], freq)
            limit = (cfg.get("jump_override") or {}).get((source_of or {}).get(s, ""), cfg["max_jump_share"])
            if share is not None and share > limit:
                problems[s].append(f"jumps: доля скачков м/м > 100% = {share:.3f} (порог {limit})")
        if stale:
            limits = {**stale_days, **((cfg.get("stale_override") or {}).get((source_of or {}).get(s, ""), {}))}
            age = (today - g["period"].iloc[-1]).days
            if age > limits.get(freq, 400):
                problems[s].append(f"stale: последний период {g['period'].iloc[-1]:%Y-%m-%d}, "
                                   f"прошло {age} дн. (предел для {freq}: {limits.get(freq)})")
    for s, why in problems.items():
        slog("sources").warning("series_failed_quality", series_id=s, reasons=why)
    return dict(problems)
