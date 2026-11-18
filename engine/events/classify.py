"""Тип события по заголовку: эмбеддинги multilingual-e5-base + признаки-словари + логистическая регрессия.

Как в прежнем классификаторе новостей (engine/news/model.py): e5 (веса локальные, интернет не нужен) и логистическая
регрессия, обученная на ручной разметке reference/event_labels.csv. Отличия: 13 видов вместо 8; к эмбеддингу добавлены
счётчики слов-признаков из configs/event_kinds.yaml (для редких видов в разметке мало примеров – словарь подсказывает);
к обучению добавлены вспомогательные формулировки reference/event_seeds.csv (помечены synthetic_seed, вес меньше, в
оценку качества не входят). Нет весов e5 – работает запасной разбор по словарям (без вероятностей, с пониженной уверенностью).

Оценка – на отложенной части разметки (split = test), которая в обучение не попадает: python -m engine.events.cli eval.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

from engine.config import ROOT, load_config
from engine.events import kinds
from engine.events import text as T

log = logging.getLogger("events.classify")
LABELS = ROOT / "reference" / "event_labels.csv"
SEEDS = ROOT / "reference" / "event_seeds.csv"


def load_labels() -> pd.DataFrame:
    d = pd.read_csv(LABELS, dtype={"regions": str}).fillna({"regions": ""})
    d["title_clean"] = d["title"].map(T.clean_title)
    return d


def load_seeds() -> pd.DataFrame:
    d = pd.read_csv(SEEDS)
    d["title_clean"] = d["title"].map(T.clean_title)
    return d


def lex_matrix(titles: list[str]) -> np.ndarray:
    ids = [k for k in kinds.kind_ids() if k != "other"]
    m = np.zeros((len(titles), len(ids)), dtype=np.float32)
    for i, t in enumerate(titles):
        c = kinds.lexicon_counts(t)
        for j, k in enumerate(ids):
            m[i, j] = np.log1p(c.get(k, 0))
    return m


@dataclass
class Prediction:
    kind: str
    prob: float
    top: list[tuple[str, float]]


class EventClassifier:
    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or load_config("events")["classifier"]
        self.clf: LogisticRegression | None = None
        self.classes: list[str] = []
        self.use_e5 = True

    def _features(self, titles: list[str], emb: np.ndarray | None) -> np.ndarray:
        lex = lex_matrix(titles) * self.cfg["lexicon_weight"]
        return np.hstack([emb, lex]) if emb is not None else lex

    def fit(self, titles: list[str], y: list[str], weights: list[float] | None = None, emb: np.ndarray | None = None) -> EventClassifier:
        if emb is None:
            emb = T.embed(titles)
        self.use_e5 = emb is not None
        X = self._features(titles, emb)
        power = float(self.cfg.get("class_balance", 0.0))      # 0 – без выравнивания классов, 1 – «balanced»
        cnt = pd.Series(y).value_counts()
        cw = {k: (len(y) / (len(cnt) * v)) ** power for k, v in cnt.items()} if power > 0 else None
        self.clf = LogisticRegression(C=self.cfg["c"], max_iter=3000, class_weight=cw)
        self.clf.fit(X, y, sample_weight=weights)
        self.classes = list(self.clf.classes_)
        return self

    def predict_proba(self, titles: list[str], emb: np.ndarray | None = None) -> np.ndarray:
        if emb is None and self.use_e5:
            emb = T.embed(titles)
        X = self._features(titles, emb if self.use_e5 else None)
        return self.clf.predict_proba(X)

    def predict(self, titles: list[str], emb: np.ndarray | None = None) -> list[Prediction]:
        P = self.predict_proba(titles, emb)
        out = []
        for row in P:
            order = np.argsort(-row)[:3]
            top = [(self.classes[i], float(row[i])) for i in order]
            k, p = top[0]
            if k != "other" and p < self.cfg["min_prob"]:
                k, p = "other", float(row[self.classes.index("other")]) if "other" in self.classes else 1 - p
            out.append(Prediction(k, p, top))
        return out


def fallback_predict(titles: list[str]) -> list[Prediction]:
    """Запасной разбор без e5: вид с наибольшим числом слов-признаков, иначе «прочее»."""
    out = []
    for t in titles:
        c = {k: v for k, v in kinds.lexicon_counts(t).items() if v > 0 and k != "other"}
        if not c:
            out.append(Prediction("other", 0.5, [("other", 0.5)]))
            continue
        tot = sum(c.values())
        k = max(c, key=c.get)
        out.append(Prediction(k, min(0.6, 0.3 + 0.2 * c[k] / tot), [(k, c[k] / tot)]))
    return out


def train(split: str = "all", with_seeds: bool = True) -> EventClassifier:
    """split: «train» – только обучающая часть разметки (для оценки), «all» – вся разметка (боевая модель)."""
    d = load_labels()
    if split == "train":
        d = d[d["split"] == "train"]
    titles, y, w = d["title_clean"].tolist(), d["kind"].tolist(), [1.0] * len(d)
    if with_seeds:
        s = load_seeds()
        titles += s["title_clean"].tolist()
        y += s["kind"].tolist()
        w += [float(load_config("events")["classifier"]["seed_weight"])] * len(s)
    return EventClassifier().fit(titles, y, w)


@lru_cache(maxsize=1)
def production_model() -> EventClassifier | None:
    from engine.news import model as M
    ok, why = M.available()
    if not ok:
        log.warning("events_e5_unavailable  %s", why)
        return None
    return train("all")


def classify(titles: list[str], emb: np.ndarray | None = None) -> list[Prediction]:
    m = production_model()
    if m is None:
        return fallback_predict(titles)
    return m.predict(titles, emb)
