"""Подбор ОКВЭД по описанию бизнеса своими словами: гибридный поиск по названиям ОКВЭД и списку синонимов.

Единицы поиска (units): название ниши (группа xx.xx), названия её подгрупп и видов, а также синонимы из
reference/okved_synonyms.csv (вид деятельности и слова-синонимы). Оценка ниши = лучшая из её единиц.
  лексика    TF-IDF по символьным n-граммам (char_wb 3–5) + rapidfuzz (token_set_ratio и partial_ratio);
  смысл      intfloat/multilingual-e5-base (sentence-transformers, веса в data/models/multilingual-e5-base);
             эмбеддинги единиц кэшируются в data/models/okved_e5.npy (пересчитываются при изменении текстов);
  смесь      score = w_tfidf·tfidf + w_fuzz·fuzz + w_sem·sem (веса – WEIGHTS; для режима без модели – WEIGHTS_LEX).
Нет библиотеки или весов модели – работает только лексическая часть, ответ помечает mode = "lexical".
Возвращается топ-5 ниш с названием, оценкой и тем, какая единица совпала."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import pandas as pd

from engine.config import DATA_DIR, ROOT
from engine.niches import okved

log = logging.getLogger("niches.match")
MODEL_DIR = DATA_DIR / "models" / "multilingual-e5-base"
EMB_PATH = DATA_DIR / "models" / "okved_e5.npy"
EMB_META = DATA_DIR / "models" / "okved_e5.json"
SYN_CSV = ROOT / "reference" / "okved_synonyms.csv"

WEIGHTS = {"tfidf": 0.30, "fuzz": 0.20, "sem": 0.50}
WEIGHTS_LEX = {"tfidf": 0.60, "fuzz": 0.40}
SEM_LO, SEM_HI = 0.72, 0.92          # косинус e5 лежит в узком диапазоне: растягиваем его в 0..1


def norm(s: str) -> str:
    s = str(s).lower().replace("ё", "е")
    s = re.sub(r"[^a-zа-я0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


@dataclass
class Unit:
    niche: str
    text: str
    kind: str            # name | child | synonym | activity


@lru_cache(maxsize=1)
def units() -> tuple[Unit, ...]:
    df = okved.load()
    niches = set(okved.niche_codes())
    out: list[Unit] = []
    for r in df.itertuples():
        if r.code in niches:
            out.append(Unit(r.code, r.name, "name"))
        elif r.level in ("subgroup", "type", "subclass", "group"):
            n = okved.niche_of(r.code)
            if n in niches and n != r.code:
                out.append(Unit(n, r.name, "child"))
    if SYN_CSV.exists():
        syn = pd.read_csv(SYN_CSV, dtype=str, keep_default_na=False)
        for r in syn.itertuples():
            n = okved.niche_of(r.okved)
            if n not in niches:
                continue
            out.append(Unit(n, r.activity, "activity"))
            out += [Unit(n, w.strip(), "synonym") for w in r.synonyms.split(";") if w.strip()]
    # обогащённый «пассаж» на нишу для смысловой части: название + названия родителей + виды деятельности и синонимы
    by: dict[str, list[str]] = {}
    for u in out:
        if u.kind in ("activity", "synonym"):
            by.setdefault(u.niche, []).append(u.text)
    idx = df.set_index("code")
    for n in sorted(niches):
        parents = [okved.name(a) for a in okved.ancestors(n)[:2] if a in idx.index and idx.loc[a, "level"] != "section"]
        txt = ". ".join([okved.name(n), *parents]) + (". Также: " + ", ".join(by[n][:12]) if n in by else "")
        out.append(Unit(n, txt, "rich"))
    return tuple(out)


@lru_cache(maxsize=1)
def _index():
    from sklearn.feature_extraction.text import TfidfVectorizer
    us = units()
    texts = [norm(u.text) for u in us]
    vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True, min_df=1)
    mat = vec.fit_transform(texts)
    niche_ids = sorted({u.niche for u in us})
    pos = {n: i for i, n in enumerate(niche_ids)}
    unit_niche = np.array([pos[u.niche] for u in us])
    return vec, mat, texts, niche_ids, unit_niche


def _max_by_niche(scores: np.ndarray, unit_niche: np.ndarray, n: int) -> tuple[np.ndarray, np.ndarray]:
    best = np.zeros(n)
    arg = np.zeros(n, dtype=int)
    order = np.argsort(scores)         # по возрастанию: последний выигрывает
    best[unit_niche[order]] = scores[order]
    arg[unit_niche[order]] = order
    return best, arg


# ---------------------------------------------------------------- семантика

def _hash_units() -> str:
    h = hashlib.sha256()
    for u in units():
        h.update(u.text.encode("utf-8") + b"\0")
    return h.hexdigest()[:16]


@lru_cache(maxsize=1)
def _model():
    if not (MODEL_DIR / "model.safetensors").exists():
        raise RuntimeError(f"нет весов {MODEL_DIR}")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(str(MODEL_DIR), device="cpu")


def semantic_available() -> tuple[bool, str]:
    try:
        import sentence_transformers  # noqa: F401
    except ImportError:
        return False, "не установлен sentence-transformers (pip install -r requirements-ml.txt)"
    if not (MODEL_DIR / "model.safetensors").exists():
        return False, f"нет весов модели {MODEL_DIR}"
    return True, "ok"


@lru_cache(maxsize=1)
def _unit_emb() -> np.ndarray:
    h = _hash_units()
    if EMB_PATH.exists() and EMB_META.exists():
        try:
            if json.loads(EMB_META.read_text(encoding="utf-8")).get("hash") == h:
                return np.load(EMB_PATH)
        except (OSError, ValueError):
            pass
    m = _model()
    emb = m.encode(["passage: " + u.text for u in units()], batch_size=64, normalize_embeddings=True,
                   show_progress_bar=False).astype(np.float32)
    EMB_PATH.parent.mkdir(parents=True, exist_ok=True)
    np.save(EMB_PATH, emb)
    EMB_META.write_text(json.dumps({"hash": h, "units": len(emb), "model": "intfloat/multilingual-e5-base"}), encoding="utf-8")
    return emb


def _queries_emb(texts: list[str]) -> np.ndarray:
    return _model().encode(["query: " + t for t in texts], batch_size=32, normalize_embeddings=True,
                           show_progress_bar=False).astype(np.float32)


# ---------------------------------------------------------------- оценки

def _fuzz_scores(queries: list[str], texts: list[str]) -> np.ndarray:
    from rapidfuzz import fuzz, process
    a = process.cdist(queries, texts, scorer=fuzz.token_set_ratio, dtype=np.float32, workers=1)
    b = process.cdist(queries, texts, scorer=fuzz.partial_ratio, dtype=np.float32, workers=1)
    return (0.5 * a + 0.5 * b) / 100.0


def score_all(descriptions: list[str], mode: str = "hybrid", weights: dict | None = None) -> tuple[np.ndarray, list[str], np.ndarray, str]:
    """Матрица оценок (описания × ниши), список ниш, индексы лучшей единицы и фактический режим (hybrid | lexical)."""
    vec, mat, texts, niche_ids, unit_niche = _index()
    q = [norm(d) for d in descriptions]
    tf = (vec.transform(q) @ mat.T).toarray()
    fz = _fuzz_scores(q, texts)
    rich = np.array([u.kind == "rich" for u in units()])
    tf[:, rich] = 0.0                 # длинные обогащённые пассажи – только для смысловой части
    fz[:, rich] = 0.0
    comps = {"tfidf": tf, "fuzz": fz}
    actual = "lexical"
    if mode == "hybrid":
        ok, why = semantic_available()
        if ok:
            try:
                comps["sem"] = np.clip((_queries_emb(descriptions) @ _unit_emb().T - SEM_LO) / (SEM_HI - SEM_LO), 0, 1)
                actual = "hybrid"
            except Exception as e:      # noqa: BLE001
                log.warning("match_semantic_failed  %s – только лексика", e)
        else:
            log.info("match_semantic_off  %s", why)
    if actual == "lexical":
        w = {k: v for k, v in (weights or WEIGHTS_LEX).items() if k in comps}
        tot = sum(w.values())
        unit_score = sum(comps[k] * (v / tot) for k, v in w.items())
    elif weights:
        tot = sum(weights.values())
        unit_score = sum(comps[k] * (v / tot) for k, v in weights.items())
    else:
        # вес смысла растёт с длиной описания: короткий запрос – почти название, длинный – рассказ своими словами
        n_words = np.array([len(x.split()) for x in q], dtype=float)[:, None]
        w_sem = np.clip(0.30 + 0.06 * n_words, 0.40, 0.75)
        unit_score = (1 - w_sem) * (0.6 * comps["tfidf"] + 0.4 * comps["fuzz"]) + w_sem * comps["sem"]
    n = len(niche_ids)
    S = np.zeros((len(q), n))
    A = np.zeros((len(q), n), dtype=int)
    for i in range(len(q)):
        S[i], A[i] = _max_by_niche(unit_score[i], unit_niche, n)
    return S, niche_ids, A, actual


def match(text: str, k: int = 5, mode: str = "hybrid") -> dict:
    """Топ-k ниш для одного описания: {mode, items: [{okved, name, score, via, matched}]}."""
    if not text or not text.strip():
        return {"mode": mode, "items": []}
    S, ids, A, actual = score_all([text], mode)
    us = units()
    top = np.argsort(-S[0])[:k]
    items = []
    for j in top:
        u = us[A[0][j]]
        items.append({"okved": ids[j], "name": okved.name(ids[j]), "score": round(float(S[0][j]), 4), "via": u.kind, "matched": u.text})
    return {"mode": actual, "items": items}


def evaluate(path, mode: str = "hybrid", weights: dict | None = None) -> dict:
    """Точность top-1 и top-3 на проверочном наборе (description, okved: допустимые коды через |)."""
    d = pd.read_csv(path, dtype=str)
    S, ids, _, actual = score_all(list(d["description"]), mode, weights)
    hit1 = hit3 = 0
    misses = []
    for i, r in enumerate(d.itertuples()):
        gold = {okved.niche_of(c) for c in r.okved.split("|")}
        top = [ids[j] for j in np.argsort(-S[i])[:3]]
        hit1 += top[0] in gold
        hit3 += bool(gold & set(top))
        if not gold & set(top):
            misses.append((r.description, sorted(gold), top))
    n = len(d)
    return {"mode": actual, "n": n, "top1": hit1 / n, "top3": hit3 / n, "misses": misses}
