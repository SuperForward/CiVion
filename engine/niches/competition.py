"""Конкуренция по нишам: число субъектов МСП на 10 тыс. жителей региона города (реестр МСП ФНС).

Считается по основному ОКВЭД (ниша = группа xx.xx), по региону (код ФНС из reference/region_population.csv). Регион –
целиком, а не город: в реестре у многих записей не указан населённый пункт, а численность городов Росстат даёт отдельно.
Население – 13 регионов стартовых городов (reference/region_population.csv, оценка Росстата на 1.01.2025, округлено,
внесено вручную). Поэтому «перцентиль» плотности – среди этих 13 регионов, а не среди всех 89: для сравнения с Россией целиком
понадобится население всех регионов.
Изменение за год: сравнение двух срезов реестра (текущий и годом ранее); нет второго среза – поле пустое."""

from __future__ import annotations

import numpy as np
import pandas as pd

from engine.config import ROOT
from engine.niches import okved, registry, store

POP_CSV = ROOT / "reference" / "region_population.csv"


def population() -> pd.DataFrame:
    return pd.read_csv(POP_CSV, dtype={"region": str, "fns_region": str, "population": float})


def compute() -> pd.DataFrame:
    snaps = registry.available_snapshots()
    if not snaps:
        raise RuntimeError("нет реестра МСП: python -m engine.niches.run registry")
    cur = snaps[-1]
    prev = next((s for s in reversed(snaps[:-1]) if s[:4] == str(int(cur[:4]) - 1) and s[5:] == cur[5:]), None)   # ровно год назад
    pop = population()
    regs = ",".join(f"'{r}'" for r in pop["fns_region"])

    def counts(snap: str) -> pd.DataFrame:
        d = store.read(f"select region, okved, sum(n) as n, sum(n_new) as n_new from msp_main where snapshot = ? and region in ({regs}) "
                       "group by region, okved", [snap])
        return d

    c = counts(cur)
    rows = []
    cp = counts(prev) if prev else pd.DataFrame(columns=["region", "okved", "n"])
    prevmap = {(r.region, r.okved): r.n for r in cp.itertuples()}
    popmap = dict(zip(pop["fns_region"], pop["population"], strict=True))
    city_by_reg = dict(zip(pop["fns_region"], pop["city_id"], strict=True))
    niches = set(okved.niche_codes())
    for r in c.itertuples():
        niche = okved.niche_of(r.okved)
        if niche not in niches:
            continue
        rows.append((niche, city_by_reg[r.region], int(r.n), int(r.n_new), r.n / popmap[r.region] * 1e4, prevmap.get((r.region, r.okved))))
    df = pd.DataFrame(rows, columns=["okved", "city_id", "n", "n_new", "density", "n_prev"])
    df = df.groupby(["okved", "city_id"], as_index=False).agg(n=("n", "sum"), n_new=("n_new", "sum"), density=("density", "sum"),
                                                              n_prev=("n_prev", lambda s: s.sum(min_count=1)))
    df["yoy"] = np.where(df["n_prev"] > 0, df["n"] / df["n_prev"] - 1, np.nan)
    # перцентиль плотности среди 13 регионов (по нише): доля регионов с плотностью не выше этой
    df["percentile"] = df.groupby("okved")["density"].rank(pct=True) * 100
    df["n_regions"] = df.groupby("okved")["density"].transform("count")
    df["snapshot"] = cur
    df["prev_snapshot"] = prev or ""
    return df


def run() -> dict:
    df = compute()
    store.replace_table("niche_competition", df)
    return {"rows": len(df), "snapshot": df["snapshot"].iloc[0] if len(df) else "", "prev": df["prev_snapshot"].iloc[0] if len(df) else ""}


def _row_to_dict(r) -> dict:
    return {"count": int(r["n"]), "per_10k": round(float(r["density"]), 2), "percentile": round(float(r["percentile"]), 1),
            "regions_compared": int(r["n_regions"]), "new_last_12m": int(r["n_new"]),
            "yoy": None if pd.isna(r["yoy"]) else round(float(r["yoy"]), 4), "snapshot": r["snapshot"],
            "prev_snapshot": r["prev_snapshot"] or None}


def load_all() -> dict[tuple[str, str], dict]:
    d = store.read("select * from niche_competition")
    return {(r["okved"], r["city_id"]): _row_to_dict(r) for _, r in d.iterrows()}


def get(code: str, city_id: str) -> dict | None:
    d = store.read("select * from niche_competition where okved = ? and city_id = ?", [okved.niche_of(code), city_id])
    return None if d.empty else _row_to_dict(d.iloc[0])
