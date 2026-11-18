"""Склейка дублей: одна история из нескольких источников – одна запись.

Два заголовка – одна история, если они не дальше окна (48 часов) друг от друга и:
  A) rapidfuzz token_set_ratio >= fuzzy и в более коротком заголовке не меньше min_tokens слов – перефраз заголовка;
  B) косинус эмбеддингов e5 >= cosine и token_set_ratio >= fuzzy_with_cosine – та же история другими словами;
при условии, что числа в заголовках совпадают (если есть в обоих): «сбито 20 БПЛА» и «сбито 70 БПЛА» – разные сообщения.
Связи объединяются в группы (цепочка A~B, B~C даёт одну группу). В группе остаётся самая ранняя запись, остальные
записываются в also_in. Пороги и их подбор: configs/events.yaml, reports/events/dedup_calibration.md.
"""

from __future__ import annotations

import re

import numpy as np
import pandas as pd
from rapidfuzz import fuzz, process

from engine.config import load_config
from engine.events import text as T

NUM = re.compile(r"\d+(?:[.,]\d+)?")


def params() -> dict:
    return load_config("events")["dedup"]


def _numbers(t: str) -> frozenset:
    return frozenset(m.replace(",", ".") for m in NUM.findall(t))


def pair_is_duplicate(a: str, b: str, cos: float | None, p: dict | None = None) -> bool:
    """Решение для одной пары заголовков (cos – косинус e5 или None, если эмбеддингов нет)."""
    p = p or params()
    na, nb = T.norm(a), T.norm(b)
    ta, tb = set(na.split()), set(nb.split())
    ts = fuzz.token_set_ratio(na, nb)
    n1, n2 = _numbers(na), _numbers(nb)
    if n1 and n2 and n1 != n2:
        return False
    if ts >= p["fuzzy"] and min(len(ta), len(tb)) >= p["min_tokens"]:
        return True
    return bool(cos is not None and cos >= p["cosine"] and ts >= p["fuzzy_with_cosine"])


def cluster(df: pd.DataFrame, emb: np.ndarray | None = None, p: dict | None = None) -> np.ndarray:
    """Номер группы для каждой строки df (колонки title, published_at; порядок строк произвольный)."""
    p = p or params()
    n = len(df)
    if n == 0:
        return np.zeros(0, dtype=int)
    secs = (df["published_at"] - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds().to_numpy()
    order = np.argsort(secs, kind="stable")
    ts_ns = secs[order]
    titles = [T.norm(t) for t in df["title"].to_numpy()[order]]
    sets = [set(t.split()) for t in titles]
    nums = [_numbers(t) for t in titles]
    e = emb[order] if emb is not None else None
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    win = float(p["window_hours"]) * 3600.0
    lo = 0
    for i in range(n):
        while ts_ns[i] - ts_ns[lo] > win:
            lo += 1
        if i == lo:
            continue
        idx = np.arange(lo, i)
        scores = process.cdist([titles[i]], [titles[j] for j in idx], scorer=fuzz.token_set_ratio)[0]
        cos = e[idx] @ e[i] if e is not None else None
        for k, j in enumerate(idx):
            ts = scores[k]
            if ts < min(p["fuzzy"], p["fuzzy_with_cosine"]):
                continue
            if nums[i] and nums[j] and nums[i] != nums[j]:
                continue
            ok = ts >= p["fuzzy"] and min(len(sets[i]), len(sets[j])) >= p["min_tokens"]
            if not ok and cos is not None:
                ok = cos[k] >= p["cosine"] and ts >= p["fuzzy_with_cosine"]
            if ok:
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[max(ri, rj)] = min(ri, rj)
    roots = np.array([find(i) for i in range(n)])
    labels = np.empty(n, dtype=int)
    labels[order] = roots
    return labels


def merge(df: pd.DataFrame, emb: np.ndarray | None = None, p: dict | None = None) -> pd.DataFrame:
    """Таблица историй: самая ранняя запись группы + also_in (список остальных: source, url, title, published_at)."""
    if df.empty:
        return df.assign(also_in=[])
    lab = cluster(df, emb, p)
    d = df.assign(_g=lab).sort_values(["_g", "published_at", "id"]).reset_index(drop=True)
    out = []
    for _, g in d.groupby("_g", sort=False):
        first = g.iloc[0].to_dict()
        rest = g.iloc[1:]
        seen = {first["source"]}
        also = []
        for r in rest.itertuples():
            also.append({"source": r.source, "url": r.url, "title": r.title, "published_at": r.published_at.isoformat()})
            seen.add(r.source)
        first["also_in"] = also
        first["n_sources"] = len(seen)
        out.append(first)
    res = pd.DataFrame(out).drop(columns="_g")
    return res.sort_values("published_at").reset_index(drop=True)
