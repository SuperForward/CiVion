"""Реестр источников: configs/sources.yaml -> объекты Source.

В sources.yaml у источника: class (путь к классу), every_h (как часто опрашивать), enabled, lag_days
(задержка публикации после конца периода; число или {частота: дни}), params (свои настройки), stale_days
(свои пределы свежести по частотам). Отключённый источник (например, telegram без ключей) пропускается
с понятной строкой в логе.
"""

from __future__ import annotations

import importlib
import logging
from dataclasses import dataclass

from engine.config import load_config
from engine.sources.base import Source

log = logging.getLogger("sources")


@dataclass
class Entry:
    name: str
    cls: str
    every_h: float
    enabled: bool
    lag_days: float | dict
    params: dict
    stale_days: dict
    max_jump_share: float | None
    note: str


def load() -> dict:
    return load_config("sources")


def entries(cfg: dict | None = None) -> dict[str, Entry]:
    cfg = cfg or load()
    out = {}
    for name, e in (cfg.get("sources") or {}).items():
        out[name] = Entry(name=name, cls=e["class"], every_h=float(e.get("every_h", 24)),
                          enabled=bool(e.get("enabled", True)), lag_days=e.get("lag_days", 0),
                          params=e.get("params") or {}, stale_days=e.get("stale_days") or {},
                          max_jump_share=e.get("max_jump_share"), note=e.get("note", ""))
    return out


def build(entry: Entry, **kw) -> Source:
    mod, _, cls = entry.cls.rpartition(".")
    klass = getattr(importlib.import_module(mod), cls)
    return klass(name=entry.name, every_h=entry.every_h, lag_days=entry.lag_days, params=entry.params, **kw)


def quality_cfg(cfg: dict | None = None) -> dict:
    """Раздел quality + пределы свежести отдельных источников (quality.stale_override)."""
    cfg = cfg or load()
    q = dict(cfg.get("quality") or {})
    q["stale_override"] = {n: e.stale_days for n, e in entries(cfg).items() if e.stale_days}
    q["jump_override"] = {n: e.max_jump_share for n, e in entries(cfg).items() if e.max_jump_share is not None}
    return q
