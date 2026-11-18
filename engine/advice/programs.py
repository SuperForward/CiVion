"""Справочник мер господдержки (reference/support_programs.yaml): подбор мер под факты бизнеса.

Условия меры – безопасные выражения по тем же фактам, что и правила (engine/advice/expr.py). В справочнике только меры,
сверенные с официальной страницей (verified: true); непроверенные при загрузке отбрасываются."""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

import yaml

from engine.advice import expr
from engine.config import ROOT

log = logging.getLogger("advice.programs")
PATH = ROOT / "reference" / "support_programs.yaml"


@lru_cache(maxsize=1)
def _load(mtime: float) -> dict:
    with open(PATH, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def catalogue(path: Path | None = None) -> dict:
    if path is not None:
        with open(path, encoding="utf-8") as fh:
            return yaml.safe_load(fh)
    return _load(PATH.stat().st_mtime)


def programs(include_unverified: bool = False) -> list[dict]:
    items = catalogue()["programs"]
    return [p for p in items if p.get("verified") or include_unverified]


def stats() -> dict:
    items = catalogue()["programs"]
    ok = sum(1 for p in items if p.get("verified"))
    return {"total": len(items), "verified": ok, "unverified": len(items) - ok, "checked_at": str(catalogue().get("checked_at")),
            "regions_verified": catalogue()["coverage"]["regions_verified"],
            "regions_not_covered": [r["name"] for r in catalogue()["coverage"]["regions_not_covered"]]}


def match(facts) -> list[dict]:
    """Меры, чьи условия выполнены для фактов бизнеса (Facts), по порядку справочника."""
    env = facts.to_env()
    ns = {k: getattr(env, k) for k in ("biz", "rev", "prof", "cash", "tax", "cost", "now")}
    out = []
    for p in programs():
        try:
            ok = all(bool(expr.evaluate(c, ns, facts.today)) for c in p.get("eligibility", []))
        except (expr.Unavailable, expr.UnsafeExpression):
            ok = False
        if ok:
            out.append({"id": p["id"], "title": p["title"], "kind": p["kind"], "level": p["level"], "terms": p["terms"],
                        "requirements": p.get("requirements", ""), "url": p["url"], "source_name": p["source_name"],
                        "checked_at": p["checked_at"]})
    return out
