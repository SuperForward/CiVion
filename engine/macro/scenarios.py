"""Сценарии (не точечные прогнозы) по ключевой ставке, курсам USD / CNY / EUR и Brent на 1–12 месяцев.

Ключевая ставка.
  базовый – рыночный путь: форвардные ставки из кривой бескупонной доходности ОФЗ Мосбиржи (moex.zcyc.*, последняя дата).
            Форвард на месяц m – из спот-ставок с непрерывным начислением, спот между сроками 0,25–3 года интерполируется линейно,
            короче 0,25 года – плоско. Путь отсчитывается от текущей ставки ЦБ: K0 + (форвард m − самая короткая спот-ставка кривой).
            В форварде есть премия за срок, поэтому это «ожидание рынка с поправкой на премию», а не прогноз решений ЦБ;
  низкий / высокий – 10-й и 90-й процентили исторических изменений ставки за m месяцев (месячные значения cbr.key_rate
            за последние history_years лет) от текущей ставки; низкий не выше базового, высокий не ниже.
Курсы и Brent.
  базовый – последнее значение. Форвардов и фьючерсов на курсы в данных нет (на Мосбирже загружены только спот-курсы),
            по Brent – один ближайший фьючерс, без кривой сроков: поправки на форвард нет, база – случайное блуждание;
  низкий / высокий – последнее значение × exp(10-й / 90-й процентиль исторических log-доходностей за m месяцев),
            месячные значения за последние history_years лет.
Значения на конец месяца m = 1…12 после последней даты данных. Это сценарии «если разброс будет как в истории»,
а не вероятностные прогнозы.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from engine.macro import panel as P
from engine.macro.registry import Target

NAMES = {"low": "низкий", "base": "базовый", "high": "высокий"}
TENORS = {"moex.zcyc.0_25y": 0.25, "moex.zcyc.0_5y": 0.5, "moex.zcyc.0_75y": 0.75, "moex.zcyc.1y": 1.0,
          "moex.zcyc.2y": 2.0, "moex.zcyc.3y": 3.0}


def _daily(con, series_id: str, scale: float = 1.0) -> pd.Series:
    d = con.execute("select period, value from series_latest where series_id = ? order by period", [series_id]).df()
    if d.empty:
        raise ValueError(f"нет ряда {series_id}")
    return d.set_index("period")["value"].astype(float) * scale


def _periods(last: pd.Timestamp, n: int) -> list[pd.Timestamp]:
    m0 = last.to_period("M").to_timestamp()
    return [m0 + pd.DateOffset(months=h) for h in range(1, n + 1)]


def forward_path(curve: dict[float, float], n: int) -> np.ndarray:
    """Форвардные ставки (% годовых) за каждый месяц 1…n из спот-кривой {срок в годах: ставка %}."""
    ts = np.array(sorted(curve))
    rs = np.array([curve[t] for t in ts])

    def spot(T: float) -> float:
        return float(np.interp(T, ts, rs))                # короче первого срока и длиннее последнего – плоско
    out = []
    for m in range(1, n + 1):
        t1, t0 = m / 12, (m - 1) / 12
        T1 = spot(t1) * t1
        T0 = spot(t0) * t0 if t0 > 0 else 0.0
        out.append((T1 - T0) / (t1 - t0))
    return np.array(out)


def hist_changes(s: pd.Series, h: int, years: int, log: bool) -> np.ndarray:
    m = s.resample("ME").last().dropna()
    m = m[m.index >= m.index[-1] - pd.DateOffset(years=years)]
    d = np.log(m).diff(h) if log else m.diff(h)
    return d.dropna().to_numpy()


def key_rate(con, cfg: dict, t: Target) -> pd.DataFrame:
    sc = cfg["scenarios"]
    n, (qlo, qhi) = sc["horizons"], sc["quantiles"]
    kr = _daily(con, t.series[0], t.scale)
    k0, last = float(kr.iloc[-1]), kr.index[-1]
    rows = con.execute("select series_id, value, period from series_latest where series_id glob 'moex.zcyc.*' and period = "
                       "(select max(period) from series_latest where series_id = 'moex.zcyc.1y')").df()
    curve = {TENORS[r.series_id]: r.value for r in rows.itertuples() if r.series_id in TENORS}
    cdate = rows["period"].max() if len(rows) else None
    periods = _periods(last, n)
    hist_years = sc["key_rate"].get("history_years", 3)
    if len(curve) >= 3:
        f = forward_path(curve, n)
        front = curve[min(curve)]
        base = k0 + (f - front) - sc["key_rate"].get("spread_bp", 0) / 100
        why = f"базовый – форвардные ставки кривой ОФЗ на {cdate:%d.%m.%Y} от текущей ставки ЦБ {k0:.2f}% (включают премию за срок)"
    else:
        base = np.full(n, k0)
        why = f"кривой ОФЗ в данных нет – базовый: ставка остаётся {k0:.2f}%"
    base = np.maximum(base, 0.0)
    out = []
    for h in range(1, n + 1):
        d = hist_changes(kr, h, hist_years, log=False)
        lo = min(base[h - 1], k0 + np.quantile(d, qlo)) if len(d) >= 12 else base[h - 1]
        hi = max(base[h - 1], k0 + np.quantile(d, qhi)) if len(d) >= 12 else base[h - 1]
        for key, v in (("low", max(lo, 0.0)), ("base", base[h - 1]), ("high", hi)):
            out.append((NAMES[key], periods[h - 1], float(v)))
    method = {"низкий": f"{why}; низкий – не выше базового и не выше ставки {k0:.2f}% + 10-й процентиль изменений за m мес. "
                        f"({hist_years} г. истории ЦБ)",
              "базовый": why,
              "высокий": f"{why}; высокий – не ниже базового и не ниже ставки {k0:.2f}% + 90-й процентиль изменений за m мес. "
                         f"({hist_years} г.)"}
    return pd.DataFrame([{"target_id": t.id, "scenario": s, "period": p, "value": v, "method": method[s]} for s, p, v in out])


def market(con, cfg: dict, t: Target, note: str) -> pd.DataFrame:
    """Курс или Brent: база – последнее значение, низкий / высокий – 10 / 90 процентили исторических log-доходностей."""
    sc = cfg["scenarios"]
    n, (qlo, qhi) = sc["horizons"], sc["quantiles"]
    s = _daily(con, t.series[0], t.scale)
    last, v0 = s.index[-1], float(s.iloc[-1])
    years = sc.get("history_years", 8)
    periods = _periods(last, n)
    method = {"базовый": f"{note}; последнее значение {v0:.2f} на {last:%d.%m.%Y}",
              "низкий": f"последнее значение × exp(10-й процентиль log-доходности за m мес., {years} л. истории)",
              "высокий": f"последнее значение × exp(90-й процентиль log-доходности за m мес., {years} л. истории)"}
    rows = []
    for h in range(1, n + 1):
        d = hist_changes(s, h, years, log=True)
        qs = ({"низкий": np.quantile(d, qlo), "базовый": 0.0, "высокий": np.quantile(d, qhi)} if len(d) >= 12
              else {"низкий": 0.0, "базовый": 0.0, "высокий": 0.0})
        for name, q in qs.items():
            rows.append({"target_id": t.id, "scenario": name, "period": periods[h - 1], "value": v0 * float(np.exp(q)),
                         "method": method[name]})
    return pd.DataFrame(rows)


def build(cfg: dict, targets: list[Target], con=None) -> tuple[pd.DataFrame, dict]:
    """Сценарии по всем целям kind=scenario. Возвращает (таблица, {id: ошибка})."""
    own = con is None
    con = con or P.connect()
    frames, errors = [], {}
    try:
        for t in targets:
            if t.kind != "scenario" or not t.enabled:
                continue
            try:
                if t.id == "key_rate":
                    frames.append(key_rate(con, cfg, t))
                elif t.id == "brent":
                    frames.append(market(con, cfg, t, "фьючерс Brent: только ближайший контракт, без кривой сроков, "
                                                      "поправки на форвард нет"))
                else:
                    frames.append(market(con, cfg, t, "форвардов на курс в данных нет (на Мосбирже загружены спот-курсы), "
                                                      "база – случайное блуждание"))
            except Exception as e:                  # noqa: BLE001
                errors[t.id] = f"{type(e).__name__}: {e}"
    finally:
        if own:
            con.close()
    cols = ["target_id", "scenario", "period", "value", "method"]
    return (pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=cols)), errors
