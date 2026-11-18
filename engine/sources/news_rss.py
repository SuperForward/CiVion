"""Новостные RSS-ленты: только заголовок, ссылка, время публикации, источник и рубрика.

Текст новостей не сохраняется (авторские права): из ленты берутся поля title, link, published, category.
Записи складываются в data/raw/news_rss/ГГГГ-ММ-ДД.jsonl (день – по московскому времени), без дублей по ссылке.
Числовой ряд для мониторинга свежести: news_rss.count.<источник> – число новостей в день.
"""

from __future__ import annotations

import json
from datetime import timedelta, timezone

import feedparser
import pandas as pd

from engine.sources.base import Context, FetchResult, Source, SourceUnavailable

LICENSE = ("заголовки и ссылки из общедоступных RSS-лент СМИ; текст статей не хранится, права на материалы "
           "принадлежат изданиям")
MSK = timezone(timedelta(hours=3))


def extract_items(raw: bytes, source: str) -> list[dict]:
    """RSS/Atom -> [{title, link, published (ISO, МСК), source, rubric}]; записи без ссылки или даты пропускаются."""
    feed = feedparser.parse(raw)
    out = []
    for e in feed.entries:
        link, t = e.get("link"), e.get("published_parsed") or e.get("updated_parsed")
        if not link or not t:
            continue
        pub = pd.Timestamp(*t[:6], tz="UTC").tz_convert(MSK)
        tags = e.get("tags") or []
        rubric = (tags[0].get("term") if tags else e.get("category")) or ""
        out.append({"title": " ".join(str(e.get("title", "")).split()), "link": link.strip(),
                    "published": pub.isoformat(), "source": source, "rubric": str(rubric).strip()})
    return out


def merge_day(existing: list[dict], new: list[dict]) -> list[dict]:
    """Дедупликация по ссылке (первая запись остаётся), порядок – по времени публикации."""
    seen: dict[str, dict] = {}
    for r in existing + new:
        seen.setdefault(r["link"], r)
    return sorted(seen.values(), key=lambda r: (r["published"], r["link"]))


class NewsRssSource(Source):
    name = "news_rss"

    def fetch(self, ctx: Context) -> FetchResult:
        res = FetchResult()
        feeds = ctx.params.get("feeds") or {}
        got: list[dict] = []
        ok = 0
        for src, url in feeds.items():
            try:
                items = extract_items(ctx.http.bytes(url), src)
            except SourceUnavailable as e:
                res.notes.append(f"{src}: {e}")
                continue
            if not items:
                res.notes.append(f"{src}: в ленте нет записей")
                continue
            ok += 1
            got += items
        if not ok:
            raise SourceUnavailable("ни одна новостная лента не ответила: " + "; ".join(res.notes[:3]))
        by_day: dict[str, list[dict]] = {}
        for r in got:
            by_day.setdefault(r["published"][:10], []).append(r)
        for day, items in sorted(by_day.items()):
            f = ctx.raw_dir / f"{day}.jsonl"
            old = [json.loads(ln) for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip()] if f.exists() else []
            rows = merge_day(old, items)
            data = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"
            ctx.save(f.name, data.encode(), res)
        return res

    def parse(self, ctx: Context) -> pd.DataFrame:
        self._meta.clear()
        recs = []
        for f in sorted(ctx.raw_dir.glob("*.jsonl")):
            recs += [json.loads(ln) for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if not recs:
            return self.frame([])
        df = pd.DataFrame(recs)
        df["day"] = df["published"].str[:10]
        rows = []
        for src, g in df.groupby("source"):
            sid = f"news_rss.count.{src}"
            rows += [(sid, d, n) for d, n in g.groupby("day").size().items()]
            self.add_meta(sid, name=f"Новостей в день в ленте {src} (для контроля свежести)", unit="шт.", freq="D",
                          geo_level="country", geo_code="RU", source_url=(self.params.get("feeds") or {}).get(src, ""),
                          license=LICENSE)
        return self.frame(rows)
