"""Официальные акты о чрезвычайных ситуациях с портала publication.pravo.gov.ru.

Запуск: python -m engine.jobs.download_acts

Портал официального опубликования правовых актов, открытый API. Берём все
документы, в названии которых есть «чрезвычайной ситуации»: введение и отмена
режима ЧС регионами и муниципалитетами, выплаты пострадавшим, восстановление.
Фильтр по дате API игнорирует, поэтому скачиваем всё (≈2,5 тыс. документов,
26 страниц) и режем по дате при сборке (engine/jobs/build_acts.py). Хранятся только
реквизиты: название, орган, даты, номер – без текстов.

Файл data/raw/acts/pravo_chs.json перезаписывается, только если изменился.

Ключ --tax: федеральные законы, меняющие Налоговый кодекс (этап 7). Берутся все федеральные законы за период
(тип «Федеральный закон», PublishDateSearchType=0), фильтр – по названию (engine/news/acts.py: is_tax_code_amendment).
Результат: data/raw/acts/pravo_tax_code.json; в очередь tax_rule_reviews его переносит engine/tax/lawwatch.py.
Сеть недоступна – код 3: воркер отложит шаг и продолжит на имеющихся данных.

Ключ --laws (этап 8): все федеральные законы за последние 60 дней -> data/raw/acts/pravo_laws.json (реквизиты и название,
без текстов); лента событий (engine/events/collect.py) берёт их как события вида «закон».
"""

import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine.config import RAW_DIR  # noqa: E402
from engine.io_util import write_if_changed  # noqa: E402

API = "http://publication.pravo.gov.ru/api/Documents?"
QUERY = "чрезвычайной ситуации"
PAGE = 100
OUT = RAW_DIR / "acts" / "pravo_chs.json"
UA = "Mozilla/5.0 (research project; sberindex-forecast official acts)"
KEEP = ["id", "eoNumber", "name", "complexName", "number", "documentDate", "publishDateShort",
        "signatoryAuthorityId", "documentTypeId"]


def page(i: int) -> dict:
    url = API + urllib.parse.urlencode({"PageSize": PAGE, "Index": i, "Name": QUERY})
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": UA})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception:
            if attempt == 2:
                raise
            time.sleep(5 * (attempt + 1))
    return {}


FEDERAL_LAW = "82a8bf1c-3bc7-47ed-827f-7affd43a7f27"     # тип документа «Федеральный закон»
TAX_OUT = RAW_DIR / "acts" / "pravo_tax_code.json"


def federal_laws(date_from: str, date_to: str, pause: float = 0.5) -> list[dict]:
    """Все федеральные законы, опубликованные в период (даты ДД.ММ.ГГГГ), постранично."""
    items: list[dict] = []
    i = 1
    while True:
        q = urllib.parse.urlencode({"DocumentTypes": FEDERAL_LAW, "PublishDateFrom": date_from, "PublishDateTo": date_to,
                                    "PublishDateSearchType": 0, "PageSize": PAGE, "Index": i})
        req = urllib.request.Request(API + q, headers={"Accept": "application/json", "User-Agent": UA})
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    data = json.loads(r.read().decode("utf-8"))
                break
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(5 * (attempt + 1))
        items += data.get("items", [])
        if i >= (data.get("pagesTotalCount") or 1):
            return items
        i += 1
        time.sleep(pause)


def tax_main() -> None:
    from datetime import date, timedelta

    from engine.news.acts import is_tax_code_amendment
    today = date.today()
    try:
        laws = federal_laws((today - timedelta(days=365)).strftime("%d.%m.%Y"), today.strftime("%d.%m.%Y"))
    except Exception as e:
        print(f"портал недоступен, скачивание отложено: {e}")
        sys.exit(3)
    hit = [{k: it.get(k) for k in KEEP + ["jdRegNumber"]} for it in laws
           if is_tax_code_amendment(it.get("name") or "") or is_tax_code_amendment(it.get("complexName") or "")]
    hit.sort(key=lambda it: (it["publishDateShort"] or "", it["id"]))
    changed = write_if_changed(TAX_OUT, json.dumps(hit, ensure_ascii=False, indent=0).encode("utf-8"))
    print(f"федеральных законов за год: {len(laws)}, меняющих Налоговый кодекс: {len(hit)} "
          f"({'обновлено' if changed else 'без изменений'}) -> {TAX_OUT}")


LAWS_OUT = RAW_DIR / "acts" / "pravo_laws.json"


def laws_main(days: int = 60) -> None:
    from datetime import date, timedelta
    today = date.today()
    try:
        laws = federal_laws((today - timedelta(days=days)).strftime("%d.%m.%Y"), today.strftime("%d.%m.%Y"))
    except Exception as e:
        print(f"портал недоступен, скачивание отложено: {e}")
        sys.exit(3)
    items = [{k: it.get(k) for k in KEEP} for it in laws]
    items.sort(key=lambda it: (it["publishDateShort"] or "", it["id"]))
    changed = write_if_changed(LAWS_OUT, json.dumps(items, ensure_ascii=False, indent=0).encode("utf-8"))
    print(f"федеральных законов за {days} дней: {len(items)} ({'обновлено' if changed else 'без изменений'}) -> {LAWS_OUT}")


def main() -> None:
    if "--tax" in sys.argv:
        tax_main()
        return
    if "--laws" in sys.argv:
        laws_main()
        return
    try:
        first = page(1)
    except Exception as e:
        print(f"портал недоступен, скачивание отложено: {e}")
        sys.exit(3)
    items = list(first.get("items", []))
    pages = first.get("pagesTotalCount") or 1
    for i in range(2, pages + 1):
        items += page(i).get("items", [])
        time.sleep(0.5)                          # сайт государственный, не нагружаем
    items = [{k: it.get(k) for k in KEEP} for it in items]
    items.sort(key=lambda it: (it["documentDate"] or "", it["id"]))
    data = json.dumps(items, ensure_ascii=False, indent=0).encode("utf-8")
    changed = write_if_changed(OUT, data)
    print(f"актов: {len(items)} ({'обновлено' if changed else 'без изменений'}) -> {OUT}")


if __name__ == "__main__":
    from engine.runlog import run_logged  # noqa: E402
    run_logged("download_acts", "data", main)
