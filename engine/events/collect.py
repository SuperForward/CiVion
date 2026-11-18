"""Сбор событий из источников в единый формат: id, published_at, source, title, url, kind_raw.

Хранятся только заголовок, ссылка и метаданные (текст статей не сохраняется). Каждый сборщик возвращает DataFrame с
колонками COLS; нет данных или источник выключен – пустой DataFrame и причина в отчёте (ничего не падает).

  rss       data/raw/news_rss/*.jsonl                       (engine/sources/news_rss.py)
  telegram  data/raw/telegram/*.jsonl                       (только если источник включён и есть записи)
  acts      data/raw/acts/pravo_laws.json, pravo_chs.json   (publication.pravo.gov.ru: федеральные законы, акты о ЧС)
  taxwatch  таблица tax_rule_reviews                        (законы и законопроекты о Налоговом кодексе, этап 7)
  gdelt     data/processed/gdelt_matches.parquet            (события GDELT по России: заголовков нет – составляем из кода CAMEO)
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from engine.config import PROCESSED_DIR, RAW_DIR
from engine.events.text import clean_title

log = logging.getLogger("events.collect")
COLS = ["id", "published_at", "source", "title", "url", "kind_raw"]
MSK = timezone(timedelta(hours=3))
SOURCES = ("rss", "telegram", "acts", "taxwatch", "gdelt")

CAMEO_ROOT = {
    "14": "Протесты", "15": "Демонстрация силы", "16": "Сокращение отношений и санкции", "17": "Принуждение",
    "18": "Нападения", "19": "Боевые действия", "20": "Массовое насилие",
}


def _eid(source: str, url: str) -> str:
    return "ev_" + hashlib.sha1(f"{source}|{url}".encode()).hexdigest()[:14]


def _ts(v) -> pd.Timestamp | None:
    try:
        t = pd.Timestamp(v)
    except Exception:       # noqa: BLE001
        return None
    if pd.isna(t):
        return None
    return t.tz_localize(MSK) if t.tzinfo is None else t


def frame(rows: list[dict]) -> pd.DataFrame:
    if not rows:
        df = pd.DataFrame(columns=COLS)
        df["published_at"] = pd.to_datetime(df["published_at"], utc=True)
        return df
    df = pd.DataFrame(rows)
    df["published_at"] = pd.to_datetime(df["published_at"], utc=True)
    df = df[df["title"].str.len() >= 8].drop_duplicates("id")
    return df[COLS].reset_index(drop=True)


def _jsonl(path: Path) -> list[dict]:
    out = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        if ln.strip():
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
    return out


def collect_rss(since: pd.Timestamp, root: Path | None = None) -> pd.DataFrame:
    root = root or RAW_DIR / "news_rss"
    rows = []
    for f in sorted(root.glob("*.jsonl")) if root.exists() else []:
        if f.stem < (since - pd.Timedelta(days=1)).strftime("%Y-%m-%d"):
            continue
        for r in _jsonl(f):
            t, p = _ts(r.get("published")), r.get("link")
            if t is None or not p:
                continue
            rows.append({"id": _eid(r.get("source", "rss"), p), "published_at": t, "source": r.get("source", "rss"),
                         "title": clean_title(r.get("title", "")), "url": p, "kind_raw": r.get("rubric") or ""})
    return frame(rows)


def _first_sentence(text: str, n: int = 160) -> str:
    t = " ".join(str(text).split())
    for sep in (". ", "! ", "? "):
        if sep in t[:n + 40]:
            t = t.split(sep)[0]
            break
    return t[:n].rstrip(" ,;:")


def collect_telegram(since: pd.Timestamp, root: Path | None = None) -> pd.DataFrame:
    """Каналы Telegram: из сообщения берём только первое предложение как заголовок (до 160 знаков) и ссылку."""
    root = root or RAW_DIR / "telegram"
    rows = []
    for f in sorted(root.glob("*.jsonl")) if root.exists() else []:
        for r in _jsonl(f):
            t = _ts(r.get("date") or r.get("published"))
            if t is None or not r.get("link"):
                continue
            rows.append({"id": _eid("tg:" + f.stem, r["link"]), "published_at": t, "source": "tg:" + f.stem,
                         "title": _first_sentence(r.get("text") or r.get("title") or ""), "url": r["link"], "kind_raw": "telegram"})
    return frame(rows)


def collect_acts(since: pd.Timestamp, root: Path | None = None) -> pd.DataFrame:
    """Федеральные законы (pravo_laws.json) и акты о ЧС (pravo_chs.json) с портала publication.pravo.gov.ru."""
    root = root or RAW_DIR / "acts"
    rows = []
    for fname, raw in (("pravo_laws.json", "law"), ("pravo_chs.json", "act_chs")):
        f = root / fname
        if not f.exists():
            continue
        try:
            items = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        for it in items:
            t = _ts(it.get("publishDateShort") or it.get("documentDate"))
            if t is None or t < since:
                continue
            name = clean_title(it.get("name") or it.get("complexName") or "")
            eo = it.get("eoNumber")
            if not name or not eo:
                continue
            rows.append({"id": _eid("pravo", str(eo)), "published_at": t, "source": "pravo.gov.ru", "title": name,
                         "url": f"http://publication.pravo.gov.ru/document/{eo}", "kind_raw": raw})
    return frame(rows)


def collect_taxwatch(since: pd.Timestamp, db=None) -> pd.DataFrame:
    """Очередь tax_rule_reviews: законы и законопроекты, меняющие Налоговый кодекс (этап 7)."""
    from sqlalchemy import select

    from db.models import TaxRuleReview
    from db.session import SessionLocal
    own = db is None
    try:
        db = db or SessionLocal()
        rows = []
        for r in db.scalars(select(TaxRuleReview)):
            if r.published_on is None or not r.url:
                continue
            t = _ts(datetime.combine(r.published_on, datetime.min.time()).replace(tzinfo=MSK))
            if t < since:
                continue
            tag = "Закон" if r.kind == "law" else "Законопроект"
            title = clean_title(f"{tag} {r.number}: {r.title}" if r.number else r.title)
            rows.append({"id": _eid("taxwatch", f"{r.kind}:{r.ref}"), "published_at": t, "source": "налоговые законы",
                         "title": title, "url": r.url, "kind_raw": "tax_" + r.kind})
        return frame(rows)
    except Exception as e:      # noqa: BLE001  нет таблицы или базы – источник просто пуст
        log.warning("taxwatch_unavailable  %s", e)
        return frame([])
    finally:
        if own and db is not None:
            db.close()


def collect_gdelt(since: pd.Timestamp, path: Path | None = None) -> pd.DataFrame:
    """События GDELT по России (build_gdelt): заголовка нет, составляем «Класс события CAMEO: место». Берём корни 14–20
    (протесты, нападения, бои), иначе лента наполнится политическими заявлениями."""
    path = path or PROCESSED_DIR / "gdelt_matches.parquet"
    if not path.exists():
        return frame([])
    d = pd.read_parquet(path)
    if d.empty or "url" not in d:
        return frame([])
    d = d[d["root_code"].astype(str).str.zfill(2).isin(list(CAMEO_ROOT))]
    rows = []
    for r in d.itertuples():
        t = _ts(r.date_added)
        if t is None or t < since or not r.url:
            continue
        place = str(getattr(r, "geo_name", "") or "").split(",")[0]
        label = CAMEO_ROOT.get(str(r.root_code).zfill(2), "Событие")
        rows.append({"id": _eid("gdelt", str(r.url)), "published_at": t, "source": "gdelt", "title": f"{label}: {place}".strip(": "),
                     "url": str(r.url), "kind_raw": f"cameo_{str(r.root_code).zfill(2)}"})
    return frame(rows)


def telegram_enabled() -> bool:
    try:
        from engine.sources import registry
        e = registry.entries().get("telegram")
        return bool(e and e.enabled)
    except Exception:       # noqa: BLE001
        return False


def collect_all(days: int = 45, now: datetime | None = None) -> tuple[pd.DataFrame, dict]:
    """-> (единая таблица COLS без дублей по id, отчёт по источникам: сколько собрано и почему пусто)."""
    now = now or datetime.now(UTC)
    since = pd.Timestamp(now - timedelta(days=days))
    if since.tzinfo is None:
        since = since.tz_localize("UTC")
    parts, rep = [], {}
    jobs = [("rss", lambda: collect_rss(since)),
            ("telegram", lambda: collect_telegram(since) if telegram_enabled() else frame([])),
            ("acts", lambda: collect_acts(since)), ("taxwatch", lambda: collect_taxwatch(since)),
            ("gdelt", lambda: collect_gdelt(since))]
    for name, fn in jobs:
        try:
            df = fn()
            df = df[df["published_at"] >= since]
        except Exception as e:      # noqa: BLE001  один источник не должен ронять сборку
            log.exception("collect_failed  %s", name)
            df = frame([])
            rep[name + "_error"] = f"{type(e).__name__}: {e}"
        rep[name] = {"n": int(len(df))}
        if df.empty:
            rep[name]["note"] = ("источник выключен или нет ключей" if name == "telegram" and not telegram_enabled()
                                 else "нет данных за период")
        else:
            rep[name]["by_source"] = {k: int(v) for k, v in df["source"].value_counts().items()}
            rep[name]["first"] = df["published_at"].min().isoformat()
            rep[name]["last"] = df["published_at"].max().isoformat()
        parts.append(df)
    df = pd.concat([p for p in parts if not p.empty] or [frame([])], ignore_index=True)
    df = df.drop_duplicates("id").sort_values("published_at").reset_index(drop=True)
    return df, rep
