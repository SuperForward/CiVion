"""Свежесть источников для `python -m worker status`.

Статус источника:
  ok        – последняя попытка удалась, следующее наблюдение ещё не просрочено;
  late      – данных ещё не было, или следующее наблюдение ждали раньше (next_expected + допуск),
              или давно не было удачного скачивания;
  failing   – последняя попытка скачивания не удалась (нет сети, сайт недоступен, изменилась страница);
  disabled  – выключен в configs/sources.yaml.
"""

from __future__ import annotations

import pandas as pd

from engine.sources import registry, store

GRACE_DAYS = {"D": 3, "W": 7, "M": 15, "Q": 30, "Y": 60}      # допуск сверх next_expected_at


def rows(now: pd.Timestamp | None = None) -> list[dict]:
    now = now or pd.Timestamp.now()
    out = []
    for name, e in registry.entries().items():
        st = store.read_status(name)
        series, meta = store.load_source(name)
        cur = store.latest(series)
        row = {"source": name, "last_success": st.get("last_success"), "rows": len(cur),
               "series": int(cur["series_id"].nunique()) if len(cur) else 0,
               "next_expected": None, "status": "ok", "error": st.get("error") if st.get("state") == "failed" else ""}
        if len(meta) and meta["next_expected_at"].notna().any():
            nxt = meta["next_expected_at"].dropna().median()
            freq = meta["freq"].mode().iloc[0]
            row["next_expected"] = nxt
            overdue = now > nxt + pd.Timedelta(days=GRACE_DAYS.get(freq, 15))
        else:
            overdue = True
        ok_at = pd.Timestamp(st["last_success"]) if st.get("last_success") else None
        stale_fetch = ok_at is None or now - ok_at > pd.Timedelta(hours=max(e.every_h * 3, 48))
        if not e.enabled:
            row["status"] = "disabled"
        elif st.get("state") == "failed":
            row["status"] = "failing"
        elif overdue or stale_fetch:
            row["status"] = "late"
        out.append(row)
    return out


def format_table(rs: list[dict]) -> str:
    def d(v, n=16):
        return "-" if v is None or (isinstance(v, float) and pd.isna(v)) or str(v) == "NaT" else str(v)[:n]
    head = f"  {'источник':<12} {'последний успех':<17} {'строк':>9} {'рядов':>6} {'ждём новое':<11} статус"
    lines = [head]
    for r in rs:
        lines.append(f"  {r['source']:<12} {d(r['last_success']):<17} {r['rows']:>9} {r['series']:>6} "
                     f"{d(r['next_expected'], 10):<11} {r['status']}" + (f"  ({r['error'][:90]})" if r["error"] else ""))
    return "\n".join(lines)
