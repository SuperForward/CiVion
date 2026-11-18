"""Нормализация заголовков и эмбеддинги e5 с кэшем (только заголовки: текст новостей не хранится)."""

from __future__ import annotations

import hashlib
import re
import threading

import numpy as np

from engine.config import DATA_DIR

CACHE = DATA_DIR / ".cache" / "events_e5.npz"
_lock = threading.Lock()


def clean_title(title: str) -> str:
    """Заголовок без хвоста «// подзаголовок» (Коммерсантъ склеивает заголовки), лишних пробелов и кавычек-ёлочек по краям."""
    t = " ".join(str(title or "").split())
    t = t.split(" // ")[0].strip()
    return t[:300]


def norm(title: str) -> str:
    """Для сравнения: нижний регистр, ё -> е, без пунктуации."""
    t = clean_title(title).lower().replace("ё", "е")
    return re.sub(r"[^\w\s%.,]", " ", t).replace(",", " ").strip()


def key(title: str) -> str:
    return hashlib.sha1(clean_title(title).encode("utf-8")).hexdigest()[:20]


def _load() -> dict[str, np.ndarray]:
    if not CACHE.exists():
        return {}
    try:
        z = np.load(CACHE, allow_pickle=False)
        return dict(zip(z["keys"].tolist(), z["vecs"].astype(np.float32), strict=False))
    except Exception:       # noqa: BLE001  битый кэш – пересчитаем
        return {}


def embed(titles: list[str]) -> np.ndarray | None:
    """Эмбеддинги e5 для заголовков (кэш по хэшу). None – нет весов/библиотек: вызывающий работает без них."""
    from engine.news import model as M
    ok, _ = M.available()
    if not ok:
        return None
    with _lock:
        cache = _load()
        todo = {}
        for t in titles:
            k = key(t)
            if k not in cache and k not in todo:
                todo[k] = clean_title(t)
        if todo:
            vecs = M.embed(list(todo.values()))
            for k, v in zip(todo, vecs, strict=True):
                cache[k] = v
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            ks = list(cache)
            np.savez_compressed(CACHE, keys=np.array(ks), vecs=np.vstack([cache[k] for k in ks]).astype(np.float16))
        return np.vstack([cache[key(t)] for t in titles]) if titles else np.zeros((0, 768), dtype=np.float32)
