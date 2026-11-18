"""Единый реестр субъектов МСП (ФНС, открытые данные): потоковый разбор архива и агрегаты по нишам.

Источник: https://www.nalog.gov.ru/opendata/7707329152-rsmp/ – ежемесячные архивы data-ДДММГГГГ-structure-*.zip
(~2 ГБ, ~7,7 тыс. XML-файлов по ~900 субъектов). Архив НЕ грузится в память: файлы читаются из zip по одному,
разбираются потоково (lxml.iterparse, элемент «Документ» очищается сразу), разные файлы – в разных процессах.

Из каждого субъекта берутся только: код региона, категория (1 микро, 2 малое, 3 среднее), дата включения в реестр,
основной ОКВЭД и дополнительные ОКВЭД. Названия, ФИО, ИНН, ОГРН, адреса не читаются и нигде не сохраняются.

Ниша = ОКВЭД до группы xx.xx (5 знаков): «47.76.1» и «47.76.2» – одна ниша «47.76»; код короче (например «47.7») остаётся как есть.
Агрегаты: msp_main (регион × ниша × категория), msp_pairs (основная ниша -> доп. ниша, по всей России), msp_codes.
Заодно из реестра собираются официальные названия ОКВЭД-2 (КодОКВЭД / НаимОКВЭД) – см. okved.py."""

from __future__ import annotations

import logging
import re
import time
import zipfile
import zlib
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from engine.config import RAW_DIR, cpu_budget
from engine.niches import store

log = logging.getLogger("niches")
PAGE = "https://www.nalog.gov.ru/opendata/7707329152-rsmp/"
FILE_BASE = "https://file.nalog.ru/opendata/7707329152-rsmp/"
MSP_DIR = RAW_DIR / "msp"
NEW_DAYS = 365
MAX_EXTRAS = 10          # субъекты, перечисляющие больше доп. видов, в пары не берутся: это «все коды подряд», а не специализация


def niche_key(code: str) -> str:
    """ОКВЭД до группы xx.xx: '47.76.1' -> '47.76'; '47.7' и '47' – как есть."""
    return code[:5] if len(code) > 5 else code


def snapshot_name(path: Path) -> str:
    """data-10112026.zip -> '2026-11' (дата в имени – ДДММГГГГ)."""
    m = re.search(r"data-(\d{2})(\d{2})(\d{4})", path.name)
    return f"{m.group(3)}-{m.group(2)}" if m else path.stem


def _parse_doc(el, today_d: date, names: dict[str, str]):
    """Один субъект -> (регион, категория, новый ли, основная ниша, множество доп. ниш)."""
    region = ""
    for c in el:
        if c.tag == "СведМН":
            region = c.get("КодРегион", "")
            break
    try:
        d = datetime.strptime(el.get("ДатаВклМСП", ""), "%d.%m.%Y").date()
        is_new = (today_d - d).days <= NEW_DAYS
    except ValueError:
        is_new = False
    main = ""
    extras: set[str] = set()
    for c in el:
        if c.tag != "СвОКВЭД":
            continue
        for o in c:
            code = o.get("КодОКВЭД", "")
            if not code:
                continue
            nm = o.get("НаимОКВЭД")
            if nm and code not in names:
                names[code] = nm
            if o.tag == "СвОКВЭДОсн":
                main = niche_key(code)
            elif o.tag == "СвОКВЭДДоп":
                extras.add(niche_key(code))
    return region, el.get("КатСубМСП", ""), is_new, main, extras


def _parse_member(args: tuple[str, str, str]) -> dict:
    """Разбор одного XML из архива: счётчики по субъектам. Выполняется в отдельном процессе.
    Битый файл (ошибка распаковки, неверная кодировка) не роняет разбор: читается, сколько удалось (recover), failed = 1."""
    from lxml import etree
    zpath, member, today = args
    today_d = date.fromisoformat(today)
    cnt: Counter = Counter()        # (region, niche, category) -> число субъектов
    new: Counter = Counter()        # то же для включённых в реестр за последние NEW_DAYS дней
    pairs: Counter = Counter()
    main_n: Counter = Counter()
    any_n: Counter = Counter()
    main_ok: Counter = Counter()       # то же без «перечислителей» (> MAX_EXTRAS доп. видов) – для долей и lift
    any_ok: Counter = Counter()
    names: dict[str, str] = {}
    n_docs = 0
    n_ok = 0
    failed = 0
    try:
        with zipfile.ZipFile(zpath) as z, z.open(member) as f:
            for _, el in etree.iterparse(f, events=("end",), tag="Документ", huge_tree=True, recover=True):
                n_docs += 1
                region, cat, is_new, main, extras = _parse_doc(el, today_d, names)
                el.clear()
                if not main:
                    continue
                cnt[(region, main, cat)] += 1
                if is_new:
                    new[(region, main, cat)] += 1
                main_n[main] += 1
                any_n.update(extras | {main})
                if len(extras) <= MAX_EXTRAS:
                    n_ok += 1
                    main_ok[main] += 1
                    any_ok.update(extras | {main})
                    for e in extras:
                        if e != main:
                            pairs[(main, e)] += 1
    except (zipfile.BadZipFile, zlib.error, OSError, etree.XMLSyntaxError) as e:
        failed = 1
        log.warning("реестр МСП: файл %s прочитан частично: %s", member, e)
    return {"cnt": cnt, "new": new, "pairs": pairs, "main": main_n, "any": any_n, "main_ok": main_ok, "any_ok": any_ok,
            "names": names, "docs": n_docs, "n_ok": n_ok, "failed": failed}


def parse_archive(path: Path, workers: int | None = None, limit: int | None = None, progress_every: int = 500) -> dict:
    """Весь архив -> агрегаты и таблицы в data/niches.duckdb. limit – только первые N файлов (для проверки)."""
    path = Path(path)
    with zipfile.ZipFile(path) as z:
        members = [i.filename for i in z.infolist() if i.filename.lower().endswith(".xml")]
    if limit:
        members = members[:limit]
    today = date.today().isoformat()
    tot: dict = {"cnt": Counter(), "new": Counter(), "pairs": Counter(), "main": Counter(), "any": Counter(), "main_ok": Counter(),
           "any_ok": Counter(), "names": {}, "docs": 0, "n_ok": 0, "failed": 0}
    workers = workers or max(1, min(cpu_budget() - 1, 8))
    log.info("реестр МСП %s: файлов %d, процессов %d", path.name, len(members), workers)
    with ProcessPoolExecutor(workers) as ex:
        for k, r in enumerate(ex.map(_parse_member, [(str(path), m, today) for m in members], chunksize=4), 1):
            for key in ("cnt", "new", "pairs", "main", "any", "main_ok", "any_ok"):
                tot[key].update(r[key])
            for c, n in r["names"].items():
                tot["names"].setdefault(c, n)
            tot["docs"] += r["docs"]
            tot["n_ok"] += r["n_ok"]
            tot["failed"] += r["failed"]
            if k % progress_every == 0:
                log.info("реестр МСП: %d/%d файлов, субъектов %d", k, len(members), tot["docs"])
    snap = snapshot_name(path)
    save_aggregates(snap, tot, source_url=FILE_BASE + path.name, files=len(members))
    return {"snapshot": snap, "entities": tot["docs"], "files": len(members), "files_failed": tot["failed"], "codes": len(tot["names"]),
            "regions": len({k[0] for k in tot["cnt"]})}


def save_aggregates(snap: str, tot: dict, source_url: str, files: int) -> None:
    main = pd.DataFrame([(snap, r, o, c, n, int(tot["new"].get((r, o, c), 0))) for (r, o, c), n in tot["cnt"].items()],
                        columns=["snapshot", "region", "okved", "category", "n", "n_new"])
    pairs = pd.DataFrame([(snap, a, b, n) for (a, b), n in tot["pairs"].items() if n >= 3],
                         columns=["snapshot", "main_code", "extra_code", "n"])
    codes = pd.DataFrame([(snap, c, int(tot["main"].get(c, 0)), int(n), int(tot["main_ok"].get(c, 0)), int(tot["any_ok"].get(c, 0)))
                          for c, n in tot["any"].items()], columns=["snapshot", "code", "n_main", "n_any", "n_main_ok", "n_any_ok"])
    w = f"snapshot = '{snap}'"
    store.replace_table("msp_main", main, w)
    store.replace_table("msp_pairs", pairs, w)
    store.replace_table("msp_codes", codes, w)
    if snap >= max(available_snapshots() + [snap]):          # названия – из самого свежего среза
        names = pd.DataFrame(sorted(tot["names"].items()), columns=["code", "name"])
        store.replace_table("msp_okved_names", names)
    meta = pd.DataFrame([(snap, source_url, int(tot["docs"]), int(tot["n_ok"]), files, int(tot["failed"]), pd.Timestamp.now())],
                        columns=["snapshot", "source_url", "entities", "entities_ok", "files", "files_failed", "parsed_at"])
    store.replace_table("msp_snapshots", meta, w)


def available_snapshots() -> list[str]:
    df = store.read("select snapshot from msp_snapshots order by snapshot")
    return list(df["snapshot"]) if len(df) else []


def latest_zip() -> Path | None:
    z = sorted(MSP_DIR.glob("data-*.zip"), key=snapshot_name)
    return z[-1] if z else None


# ---------------------------------------------------------------- скачивание

def list_remote() -> dict[str, str]:
    """{срез 'ГГГГ-ММ': имя файла} со страницы набора."""
    from engine.sources.base import Http
    html = Http(delay_s=1.0, timeout=60, retries=2).text(PAGE)
    out = {}
    for name in sorted(set(re.findall(r'data-\d{8}-structure-\d+\.zip', html))):
        out[snapshot_name(Path(name))] = name
    return out


def download(name: str, chunk: int = 32 << 20) -> Path:
    """Скачать архив в data/raw/msp. Нет сети – SourceUnavailable (шаг будет «отложен»).

    Файл ~2 ГБ берётся ДИАПАЗОНАМИ по 32 МБ (Range) с проверкой длины каждого куска, а не одним потоком: при проверке 18.11.2026
    сервер на одном длинном потоке обрывал соединение под конец и отдавал испорченные байты в последней трети файла
    (архив открывался, но у ~25–40% файлов внутри не читался заголовок). Куски по 32 МБ приходят целыми. Докачка – с
    размера недописанного файла .part. В конце проверяется, что у каждого файла в архиве читается заголовок."""
    import requests

    from engine.sources.base import USER_AGENT, SourceUnavailable
    MSP_DIR.mkdir(parents=True, exist_ok=True)
    out = MSP_DIR / re.sub(r"-structure-\d+", "", name)
    if out.exists():
        return out
    part = out.with_suffix(".zip.part")
    h = {"User-Agent": USER_AGENT}
    try:
        total = int(requests.head(FILE_BASE + name, headers=h, allow_redirects=True, timeout=60).headers["Content-Length"])
    except (requests.RequestException, KeyError, ValueError) as e:
        raise SourceUnavailable(f"{name}: размер файла неизвестен: {e}") from e
    pos = part.stat().st_size if part.exists() else 0
    pos -= pos % chunk                      # дописываем только целые куски
    with open(part, "ab") as f:
        f.truncate(pos)
        while pos < total:
            end = min(pos + chunk, total) - 1
            for attempt in range(4):
                try:
                    r = requests.get(FILE_BASE + name, headers={**h, "Range": f"bytes={pos}-{end}"}, timeout=120)
                    if r.status_code == 206 and len(r.content) == end - pos + 1:
                        break
                except requests.RequestException:
                    pass
                time.sleep(2 * (attempt + 1))
            else:
                raise SourceUnavailable(f"{name}: кусок {pos}-{end} не скачался; повторите, докачка продолжится")
            f.write(r.content)
            pos = end + 1
    try:
        with zipfile.ZipFile(part) as z:       # целостность: у каждого файла читается заголовок
            for info in z.infolist():
                z.open(info).close()
    except (zipfile.BadZipFile, OSError, zlib.error) as e:
        part.unlink(missing_ok=True)
        raise SourceUnavailable(f"{name}: архив повреждён ({e}), скачайте заново") from None
    part.replace(out)
    return out


def fetch_needed() -> list[Path]:
    """Скачать самый свежий срез и срез годом раньше (для изменения за год), если их ещё нет."""
    remote = list_remote()
    if not remote:
        return []
    latest = max(remote)
    want = [latest]
    prev = f"{int(latest[:4]) - 1}-{latest[5:]}"
    if prev in remote:
        want.append(prev)
    return [download(remote[s]) for s in want]
