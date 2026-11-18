"""Наблюдение за изменениями Налогового кодекса: федеральные законы (publication.pravo.gov.ru) и законопроекты (СОЗД).

Законы: открытый API портала, фильтр по названию (engine/news/acts.py). Законопроекты: публичная страница поиска
sozd.duma.gov.ru/oz/b (без логина и токена; разбираем таблицу результатов; вежливые паузы). Находки попадают в очередь
tax_rule_reviews (admin отмечает: новое / рассмотрено / применено / игнорировать). Файлы правил автоматически не меняются."""

from __future__ import annotations

import html
import logging
import re
import time
import urllib.parse
import urllib.request
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import TaxRuleReview
from engine.news.acts import is_tax_code_amendment

log = logging.getLogger("tax.lawwatch")
UA = "Mozilla/5.0 (CiVion tax law watch; polite, low rate)"
SOZD = "https://sozd.duma.gov.ru/oz/b"
STATUSES = ("new", "reviewed", "applied", "ignored")
BILL_ROW = re.compile(r'data-law_number="([^"]+)".*?<div class="fw500">(.*?)</div>.*?<td class="">\s*(\d\d\.\d\d\.\d{4})', re.S)


def _clean(title: str) -> str:
    t = html.unescape(re.sub(r"<[^>]+>", " ", title or ""))
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > 1 and t[0] == '"' and t[-1] == '"' and t.count('"') == 2:     # название в API приходит в кавычках
        t = t[1:-1].strip()
    return t


def fetch_laws(months: int = 12) -> list[dict]:
    from engine.jobs.download_acts import federal_laws
    today = date.today()
    start = today - timedelta(days=round(months * 30.5))
    out = []
    for it in federal_laws(start.strftime("%d.%m.%Y"), today.strftime("%d.%m.%Y"), pause=0.3):
        name = it.get("name") or ""
        if not (is_tax_code_amendment(name) or is_tax_code_amendment(it.get("complexName") or "")):
            continue
        eo = str(it["eoNumber"])
        out.append({"kind": "law", "ref": eo, "number": it.get("number"), "title": _clean(name),
                    "published_on": date.fromisoformat(str(it["publishDateShort"])[:10]),
                    "url": f"http://publication.pravo.gov.ru/document/{eo}"})
    return out


def parse_bills(page_html: str) -> list[dict]:
    out = []
    for num, title, d in BILL_ROW.findall(page_html):
        dd, mm, yy = d.split(".")
        out.append({"kind": "bill", "ref": num, "number": num, "title": _clean(title), "published_on": date(int(yy), int(mm), int(dd)),
                    "url": f"https://sozd.duma.gov.ru/bill/{num}"})
    return out


def fetch_bills(days: int = 120, max_pages: int = 8, pause: float = 1.0) -> tuple[list[dict], str]:
    """Законопроекты с названием про Налоговый кодекс, по дате последнего события не старше days дней.
    -> (список, статус: ok / недоступно: причина). Страница отдаёт по 10 строк, новые сверху."""
    cutoff = date.today() - timedelta(days=days)
    out: list[dict] = []
    try:
        for page in range(1, max_pages + 1):
            q = urllib.parse.urlencode({"b[Annotation]": "Налоговый кодекс", "page": page}, encoding="utf-8")
            req = urllib.request.Request(f"{SOZD}?{q}", headers={"User-Agent": UA, "Accept": "text/html"})
            with urllib.request.urlopen(req, timeout=90) as r:
                rows = parse_bills(r.read().decode("utf-8", "ignore"))
            if not rows:
                break
            fresh = [x for x in rows if x["published_on"] >= cutoff]
            out += [x for x in fresh if is_tax_code_amendment(x["title"])]
            if len(fresh) < len(rows):
                break
            time.sleep(pause)
    except Exception as e:      # noqa: BLE001  СОЗД – вспомогательный источник: сбой не должен ронять проверку законов
        log.warning("sozd_failed  %s", e)
        return out, f"недоступно: {type(e).__name__}"
    return out, "ok"


def upsert(db: Session, items: list[dict]) -> int:
    """Добавить новые элементы очереди (существующие не трогаем – статус и заметки человека сохраняются). -> число новых."""
    have = {(r.kind, r.ref) for r in db.execute(select(TaxRuleReview.kind, TaxRuleReview.ref))}
    n = 0
    for it in items:
        if (it["kind"], it["ref"]) in have:
            continue
        db.add(TaxRuleReview(status="new", **it))
        have.add((it["kind"], it["ref"]))
        n += 1
    db.commit()
    return n


def sync(db: Session, months: int = 12, with_bills: bool = True) -> dict:
    laws = fetch_laws(months)
    new_laws = upsert(db, laws)
    bills, sozd = ([], "пропущено")
    new_bills = 0
    if with_bills:
        bills, sozd = fetch_bills()
        new_bills = upsert(db, bills)
    res = {"laws_found": len(laws), "laws_new": new_laws, "bills_found": len(bills), "bills_new": new_bills, "sozd": sozd}
    log.info("tax_law_watch  %s", res)
    return res
