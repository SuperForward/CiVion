"""Курсы ЦБ для пересчёта валютных закупок в рубли: ряды cbr.fx.usd / cny / eur из DuckDB (data/civion.duckdb)."""

from __future__ import annotations

import logging
from datetime import date

import pandas as pd

log = logging.getLogger("business.fx")
_SERIES = {"USD": "cbr.fx.usd", "CNY": "cbr.fx.cny", "EUR": "cbr.fx.eur"}


def load_fx() -> dict[str, pd.Series]:
    """Дневные курсы (последняя версия значения). Пусто, если хранилища нет – тогда валютные строки получат ошибку."""
    try:
        from engine.macro import panel as P
        con = P.connect(retries=3)
    except Exception as e:      # noqa: BLE001
        log.warning("fx_unavailable  %s", e)
        return {}
    out: dict[str, pd.Series] = {}
    try:
        for ccy, sid in _SERIES.items():
            df = con.execute("select period, arg_max(value, vintage_at) as v from series where series_id = ? "
                             "group by period order by period", [sid]).df()
            if len(df):
                out[ccy] = pd.Series(df["v"].astype(float).to_numpy(), index=pd.to_datetime(df["period"]))
    except Exception as e:      # noqa: BLE001
        log.warning("fx_failed  %s", e)
    finally:
        con.close()
    return out


def make_lookup(rates: dict[str, pd.Series] | None = None):
    """fx(ccy, date) -> курс на дату (последний известный на эту дату, иначе первый после неё) или None."""
    rates = load_fx() if rates is None else rates

    def lookup(ccy: str, d: date) -> float | None:
        s = rates.get(ccy)
        if s is None or s.empty:
            return None
        ts = pd.Timestamp(d)
        before = s[s.index <= ts]
        if len(before):
            return float(before.iloc[-1])
        return float(s.iloc[0])

    return lookup
