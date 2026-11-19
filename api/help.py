"""Справка в приложении: те же тексты, что docs/USER_GUIDE.md и docs/METHODOLOGY.md (один источник правды).

GET /api/help  -> {guide: [{id, title, body}], methodology: [...]}; разделы – заголовки «## » markdown. Без входа (справка открыта)."""

from __future__ import annotations

from functools import lru_cache

from fastapi import APIRouter

from engine.config import ROOT

router = APIRouter(prefix="/api", tags=["справка"])
DOCS = ROOT / "docs"


def split_sections(md: str) -> tuple[str, list[dict]]:
    """-> (вступление, [{id, title, body}]). Раздел начинается с «## »."""
    title = ""
    intro: list[str] = []
    secs: list[dict] = []
    cur: dict | None = None
    for line in md.splitlines():
        if line.startswith("# ") and not title:
            title = line[2:].strip()
        elif line.startswith("## "):
            cur = {"id": f"s{len(secs) + 1}", "title": line[3:].strip(), "lines": []}
            secs.append(cur)
        elif cur is not None:
            cur["lines"].append(line)
        else:
            intro.append(line)
    out = [{"id": s["id"], "title": s["title"], "body": "\n".join(s["lines"]).strip()} for s in secs]
    return title, [{"id": "intro", "title": title or "Введение", "body": "\n".join(intro).strip()}, *out] if "".join(intro).strip() else out


@lru_cache(maxsize=1)
def _load(stamp: tuple) -> dict:
    res = {}
    for key, name in (("guide", "USER_GUIDE.md"), ("methodology", "METHODOLOGY.md")):
        p = DOCS / name
        res[key] = split_sections(p.read_text(encoding="utf-8"))[1] if p.exists() else []
    return res


@router.get("/help", summary="Руководство пользователя и методология (разделы markdown)")
def help_content():
    stamp = tuple((DOCS / n).stat().st_mtime if (DOCS / n).exists() else 0 for n in ("USER_GUIDE.md", "METHODOLOGY.md"))
    return _load(stamp)

