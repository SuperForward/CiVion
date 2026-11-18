"""Чтение месячных рядов бизнеса из business_series: выручка, закупки, затраты по статьям, штат.

Выручка: ряд revenue (продажи, чеки ОФД); если его нет – bank_income (поступления по выписке, это приближение).
Неполный последний месяц отбрасывается: если файл заканчивается раньше, чем за 3 дня до конца месяца
(по meta.date_to загрузок), этот месяц ещё идёт и занижал бы прогноз.
Дыры: 1–2 пропущенных месяца подряд заполняются линейной интерполяцией, длиннее – берётся только хвост ряда
после последней большой дыры (так учим модель только на непрерывной истории)."""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import BusinessSeries, Upload

COST_KEYS = ["purchases", "logistics", "rent", "payroll", "energy", "other", "taxes", "credit", "telecom"]
MAX_FILL = 2


@dataclass
class BusinessData:
    revenue: pd.Series | None = None
    revenue_source: str | None = None
    purchases: pd.Series | None = None
    costs: dict[str, pd.Series] = field(default_factory=dict)
    headcount: pd.Series | None = None
    checks: pd.Series | None = None
    last_month: date | None = None
    first_month: date | None = None
    notes: list[str] = field(default_factory=list)
    uploads: dict[str, int] = field(default_factory=dict)       # тип -> число загрузок со статусом parsed


def _month_end(d: date) -> date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def _to_series(rows: list[tuple[date, float]]) -> pd.Series:
    s = pd.Series({pd.Timestamp(p): float(v) for p, v in rows}).sort_index()
    s.index = pd.DatetimeIndex(s.index)
    return s


def clean_monthly(s: pd.Series, notes: list[str] | None = None, name: str = "ряд") -> pd.Series:
    """Непрерывный месячный ряд: короткие дыры интерполируются, после большой дыры берётся только хвост."""
    if s is None or s.empty:
        return s
    s = s.sort_index()
    full = pd.date_range(s.index[0], s.index[-1], freq="MS")
    s = s.reindex(full)
    isna = s.isna().to_numpy()
    if isna.any():
        # длины серий пропусков
        runs, i = [], 0
        while i < len(isna):
            if isna[i]:
                j = i
                while j < len(isna) and isna[j]:
                    j += 1
                runs.append((i, j))
                i = j
            else:
                i += 1
        big = [r for r in runs if r[1] - r[0] > MAX_FILL]
        if big:
            start = big[-1][1]
            s = s.iloc[start:]
            if notes is not None:
                notes.append(f"{name}: в данных есть пропуск длиннее {MAX_FILL} мес., использована история после него.")
        if s.isna().any():
            n = int(s.isna().sum())
            s = s.interpolate(limit_area="inside")
            if notes is not None:
                notes.append(f"{name}: {n} пропущ. мес. заполнены линейной интерполяцией.")
    return s


def load_data(db: Session, business_id: int) -> BusinessData:
    d = BusinessData()
    rows = db.execute(select(BusinessSeries.metric, BusinessSeries.period, BusinessSeries.value)
                      .where(BusinessSeries.business_id == business_id)).all()
    by: dict[str, list[tuple[date, float]]] = {}
    for m, p, v in rows:
        by.setdefault(m, []).append((p, float(v)))
    ups = db.scalars(select(Upload).where(Upload.business_id == business_id, Upload.status == "parsed")).all()
    for u in ups:
        d.uploads[u.kind] = d.uploads.get(u.kind, 0) + 1

    src = "revenue" if by.get("revenue") else ("bank_income" if by.get("bank_income") else None)
    if src is None:
        return d
    d.revenue_source = src
    kinds = {"revenue": ("sales", "ofd"), "bank_income": ("bank_statement",)}[src]
    ends = []
    for u in ups:
        if u.kind in kinds and (u.meta or {}).get("date_to"):
            try:
                ends.append(date.fromisoformat(u.meta["date_to"]))
            except ValueError:
                pass
    rev = _to_series(by[src])
    last = rev.index[-1].date()
    if ends:
        end = max(ends)
        if end.replace(day=1) == last and end < _month_end(last) - timedelta(days=3):
            rev = rev.iloc[:-1]
            d.notes.append(f"Последний месяц ({last.strftime('%m.%Y')}) в данных неполный – в прогноз не входит.")
    if rev.empty:
        return d
    rev = clean_monthly(rev, d.notes, "выручка")
    d.revenue = rev
    d.last_month, d.first_month = rev.index[-1].date(), rev.index[0].date()
    if src == "bank_income":
        d.notes.append("Выручка оценена по поступлениям на счёт из выписки (приближение): для точности загрузите продажи.")

    def get(metric: str) -> pd.Series | None:
        if not by.get(metric):
            return None
        s = _to_series(by[metric])
        s = s[s.index <= pd.Timestamp(d.last_month)]
        return s if len(s) else None

    d.purchases = get("purchases") if get("purchases") is not None else get("expense:purchases")
    for k in COST_KEYS:
        s = d.purchases if k == "purchases" else (get("payroll") if k == "payroll" and get("payroll") is not None
                                                    else get(f"expense:{k}"))
        if s is not None:
            d.costs[k] = s
    d.headcount = get("headcount")
    d.checks = get("checks")
    return d


def last_mean(s: pd.Series | None, n: int = 3) -> float | None:
    if s is None or s.empty:
        return None
    return float(np.mean(s.iloc[-n:]))
