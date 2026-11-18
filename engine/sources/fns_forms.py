"""ФНС: статистические формы по субъектам РФ (страница форм nalog.gov.ru) и открытые данные 5-УСН.

Страница форм: строка формы (тег «1-НМ», «5-УСН»…) -> страницы годов -> файлы отчётов «по состоянию на 01.ММ.ГГГГ».
Берутся только региональные файлы (в имени «reg»). Список форм и показателей – в configs/sources.yaml
(params.forms): чтобы добавить показатель, достаточно строки в конфиге (лист, графа, идентификатор, подпись).

Что означают ряды (период – последний полностью покрытый отчётом период, geo – субъект РФ или 'RU'):
  1-НМ  (M): поступление налогов в бюджетную систему и начисленные суммы, тыс. руб. НАРАСТАЮЩИМ ИТОГОМ с начала
             года (отчёт «на 01.07» – итог за январь–июнь, период 2026-06). Местные бюджеты – часть поступлений.
  5-УСН (Y): налоговая база и структура начислений по УСН за год: число налогоплательщиков, представивших
             декларации, налоговая база и исчисленный налог. Отчёт «на 01.01.ГГГГ» – данные за ГГГГ-1.
  5-ТУР (Q): туристический налог: число плательщиков, исчисленный налог, нарастающим итогом с начала года.
  1-ПАТЕНТ (Q): патентная система (ПСН; формы «5-ПСН» у ФНС нет – статистику по ПСН даёт 1-ПАТЕНТ): число
             выданных патентов и потенциально возможный годовой доход ИП, нарастающим итогом.
  5-НП, 4-НМ: ФНС прекратила публикацию (5-НП – после 01.2023, 4-НМ – после 01.2019); в конфиге стоят
             выключенными, без показателей.
Открытые данные 5-УСН (data.nalog.ru, data-ГГГГММДД-structure-*.csv): те же данные с разбивкой на организации
и ИП; год данных = год публикации − 1.
Данные региональные; по МО ФНС публикацию приостановила (см. docs/DATA_SOURCES.md).
"""

from __future__ import annotations

import csv
import io
import logging
import re
import zipfile
from pathlib import Path
from urllib.parse import urljoin

import pandas as pd

from engine.sources.base import Context, FetchResult, Source, SourceUnavailable
from engine.sources.regions import region_code

log = logging.getLogger("sources")
LICENSE = "открытые данные ФНС России (nalog.gov.ru): статистическая отчётность, использование со ссылкой на источник"
SITE = "https://www.nalog.gov.ru"
ASOF_RE = re.compile(r"(?<!\d)01(\d{2})(\d{4}|\d{2})(?!\d)")


# ------------------------------------------------------------------ страница форм
def form_years(index_html: str, tag: str) -> dict[int, str]:
    """{год: относительная ссылка на страницу года} из строки формы с тегом tag на странице форм."""
    for row in re.split(r"<tr[\s>]", index_html):
        m = re.search(r'class="tag_stat">\s*([^<]+?)\s*<', row)
        if m and m.group(1).strip() == tag:
            return {int(y): u.strip() for u, y in re.findall(r'href="\s*([^"]*?\d+/)"[^>]*>\s*(\d{4})', row)}
    return {}


def report_links(page_html: str) -> dict[str, str]:
    """{дата отчёта 'ГГГГ-ММ-01': ссылка на региональный файл} со страницы года формы."""
    out: dict[str, str] = {}
    for href in re.findall(r'href="\s*([^"]+\.(?:zip|xlsx?|xls))"', page_html, re.I):
        href = href.replace("\\", "/").strip()
        base = href.rsplit("/", 1)[-1]
        m = ASOF_RE.search(base)
        if not m:
            continue
        y = int(m.group(2)) if len(m.group(2)) == 4 else 2000 + int(m.group(2))
        d = f"{y}-{m.group(1)}-01"
        is_reg = "reg" in base.lower()
        if is_reg or (d not in out and "ut" in base.lower()):         # «ut» – запасной вариант 1-НМ за 10.2023
            out[d] = href
    return out


def period_start(as_of: str, freq: str) -> pd.Timestamp:
    """Отчёт «на 01.07.2026» покрывает период до 30.06: M -> 2026-06-01, Q -> 2026-04-01, Y -> 2025-01-01."""
    last = pd.Timestamp(as_of) - pd.Timedelta(days=1)
    return {"M": last.to_period("M"), "Q": last.to_period("Q"), "Y": last.to_period("Y")}[freq].to_timestamp()


# ------------------------------------------------------------------ разбор листов
def _zip_name(i: zipfile.ZipInfo) -> str:
    try:
        return i.filename.encode("cp437").decode("cp866")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return i.filename


def _read_codes(book: pd.ExcelFile, sheet: str, cols: list[str]) -> dict[str, pd.Series]:
    d = pd.read_excel(book, sheet_name=sheet, header=None, dtype=str)
    code_row = d.index[d[0].astype(str).str.strip() == "А"]
    if not len(code_row):
        return {}
    codes = d.loc[code_row[0]].astype(str).str.strip()
    body = d.loc[code_row[0] + 1:]
    names = body[0].astype(str).str.strip()
    out = {}
    for c in cols:
        hit = codes.index[codes == c]
        if len(hit):
            out[c] = pd.Series(pd.to_numeric(body[hit[0]].astype(str).str.replace(r"\s", "", regex=True)
                                             .str.replace(",", "."), errors="coerce").to_numpy(), index=names)
    return out


def read_columns(book: pd.ExcelFile, prefix: str, cols: list[str]) -> dict[str, pd.Series]:
    """Лист, имя которого начинается с prefix (до дефиса); строка кодов граф – с «А» в первой колонке;
    возвращает {код графы: ряд значений по названиям территорий}. «X» (данные скрыты) -> NaN.
    У старых файлов (например, 5-ТУР за 2025 г.) все разделы на одном листе «Раздел 1»: если листа с таким
    именем нет, графа ищется по строке кодов на остальных листах."""
    sheet = next((s for s in book.sheet_names if s.split("-")[0].strip() == prefix), None)
    got = _read_codes(book, sheet, cols) if sheet else {}
    if len(got) < len(cols):
        for other in book.sheet_names:
            if other != sheet:
                got = {**_read_codes(book, other, [c for c in cols if c not in got]), **got}
                if len(got) == len(cols):
                    break
    return got


def _books(path: Path) -> list[tuple[str, pd.ExcelFile]]:
    """Книги Excel файла отчёта: сам .xlsx/.xls или все книги архива .zip."""
    if path.suffix.lower() == ".zip":
        z = zipfile.ZipFile(path)
        return [(_zip_name(i), pd.ExcelFile(io.BytesIO(z.read(i)))) for i in z.infolist()
                if i.filename.lower().endswith((".xlsx", ".xls"))]
    return [(path.name, pd.ExcelFile(path))]


def _fix_mojibake(s: str) -> str:
    """Открытые данные ФНС: UTF-8 текст, в котором кириллица уже раз была прочитана как cp1251."""
    try:
        return s.encode("cp1251").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return s


def _num(v: str) -> float:
    v = str(v).replace("\xa0", "").replace(" ", "").replace(",", ".")
    try:
        return float(v)
    except ValueError:
        return float("nan")


class FnsFormsSource(Source):
    name = "fns_forms"
    raw_subdir = "fns"          # те же файлы, что качал прежний шаг 1-НМ (data/raw/fns/1nm_*.zip), их читает build_extra

    def _forms(self, ctx: Context) -> list[dict]:
        return [f for f in ctx.params.get("forms", []) if f.get("enabled", True)]

    # ------------------------------------------------------------ скачивание
    def fetch(self, ctx: Context) -> FetchResult:
        res = FetchResult()
        index_url = ctx.params["index_url"]
        index = ctx.http.text(index_url, encoding="utf-8")
        year_from = int(ctx.params.get("year_from", 2021))
        for form in self._forms(ctx):
            years = {y: u for y, u in form_years(index, form["tag"]).items() if y >= year_from}
            if not years:
                res.notes.append(f"{form['tag']}: на странице форм нет строки или годов ≥ {year_from}")
                continue
            for year, rel in sorted(years.items()):
                try:
                    page = ctx.http.text(urljoin(index_url, rel), encoding="utf-8")
                except SourceUnavailable as e:
                    res.notes.append(f"{form['tag']} {year}: {e}")
                    continue
                for d, href in sorted(report_links(page).items()):
                    ext = href.rsplit(".", 1)[-1].lower()
                    out = ctx.raw_dir / f"{form['raw_prefix']}_{d}.{ext}"
                    if out.exists():
                        res.unchanged.append(out.name)
                        continue
                    ctx.download(res, out.name, urljoin(SITE, href),
                                 check=lambda b: None if b[:2] == b"PK" or b[:4] == b"\xd0\xcf\x11\xe0" else "пришёл не файл Excel/zip")
        self._fetch_opendata(ctx, res)
        return res.require_some("ФНС")

    def _fetch_opendata(self, ctx: Context, res: FetchResult) -> None:
        url = ctx.params.get("opendata_usn_url")
        if not url:
            return
        try:
            page = ctx.http.text(url, encoding="utf-8")
        except SourceUnavailable as e:
            res.notes.append(f"открытые данные 5-УСН: {e}")
            return
        links = {m.group(1): m.group(0) for m in re.finditer(r'https://data\.nalog\.ru/opendata/7707329152-usn/data-(20\d{6})-[\w.-]+\.csv', page)}
        if not links:
            res.notes.append("открытые данные 5-УСН: на странице нет ссылок data-*.csv")
            return
        newest = max(links)
        out = ctx.raw_dir / f"usn_opendata_{newest}.csv"
        if out.exists():
            res.unchanged.append(out.name)
            return
        ctx.download(res, out.name, links[newest], check=lambda b: None if b"GA" in b[:200] else "в файле нет колонки GA")

    # ------------------------------------------------------------ разбор
    def parse(self, ctx: Context) -> pd.DataFrame:
        self._meta.clear()
        rows: list[tuple] = []
        self._ytd = set()
        for form in self._forms(ctx):
            for f in sorted(ctx.raw_dir.glob(f"{form['raw_prefix']}_*")):
                m = re.search(r"(\d{4}-\d{2}-\d{2})", f.name)
                if m and f.suffix.lower() in (".zip", ".xlsx", ".xls"):
                    try:
                        self._parse_report(form, f, m.group(1), rows)
                    except (ValueError, OSError, zipfile.BadZipFile) as e:
                        log.warning("fns_parse_failed  %s: %s", f.name, e)
        for f in sorted(ctx.raw_dir.glob("usn_opendata_*.csv")):
            self._parse_opendata(f, rows)
        return self._deaccumulate(self.frame(rows))

    def _deaccumulate(self, df: pd.DataFrame) -> pd.DataFrame:
        """Нарастающие итоги с начала года (ytd: true в конфиге) -> значение за период: январь/I квартал – сам итог,
        дальше – разность с предыдущим периодом того же года (нет предыдущего отчёта – точка пропускается)."""
        if df.empty or not self._ytd:
            return df
        mask = df["series_id"].isin(self._ytd)
        y = df[mask].copy()
        freq = y["series_id"].map({sid: m.freq for sid, m in self._meta.items()})
        step = freq.map({"M": 1, "Q": 3}).astype(int)
        y["prev_period"] = [p - pd.DateOffset(months=int(k)) for p, k in zip(y["period"], step, strict=False)]
        prev = y[["series_id", "period", "value"]].rename(columns={"period": "prev_period", "value": "prev"})
        y = y.merge(prev, on=["series_id", "prev_period"], how="left")
        first = y["period"].dt.month == 1
        y["value"] = y["value"].where(first, y["value"] - y["prev"])
        y = y.dropna(subset=["value"])[["series_id", "period", "value"]]
        return pd.concat([df[~mask], y], ignore_index=True).sort_values(["series_id", "period"]).reset_index(drop=True)

    def _add(self, form_key: str, ind: dict, freq: str, series: pd.Series, period: pd.Timestamp, rows: list[tuple],
             tag: str) -> None:
        for terr, v in series.items():
            if pd.isna(v):
                continue
            t = str(terr)
            code = "RU" if t.upper().startswith("РОССИЙСКАЯ ФЕДЕРАЦИЯ") else region_code(t)
            if not code or t.lower().startswith("в том числе"):
                continue
            sid = f"fns.{form_key}.{ind['id']}.{code.lower()}"
            rows.append((sid, period, v))
            if ind.get("ytd"):
                self._ytd.add(sid)
            if sid not in self._meta:
                self.add_meta(sid, name=f"{tag}: {ind['name']}, {'Россия' if code == 'RU' else t}", unit=ind["unit"],
                              freq=freq, geo_level="country" if code == "RU" else "region", geo_code=code,
                              source_url="https://www.nalog.gov.ru/rn77/related_activities/statistics_and_analytics/forms/",
                              license=LICENSE)

    def _parse_report(self, form: dict, path: Path, as_of: str, rows: list[tuple]) -> None:
        books = _books(path)
        period = period_start(as_of, form["freq"])
        for ind in form["indicators"]:
            book = next((b for n, b in books if not ind.get("book") or ind["book"] in n and "ЕСН" not in n), None)
            if book is None:
                continue
            got = read_columns(book, ind["sheet"], [ind["col"]])
            if ind["col"] in got:
                # одна и та же территория в листе встречается один раз; дубли (ЗАТО и т.п.) схлопываем суммой нельзя – берём первую
                s = got[ind["col"]]
                s = s[~s.index.duplicated(keep="first")]
                self._add(form["key"], ind, form["freq"], s, period, rows, form["tag"])

    def _parse_opendata(self, path: Path, rows: list[tuple]) -> None:
        pub = re.search(r"usn_opendata_(\d{8})", path.name).group(1)
        period = pd.Timestamp(int(pub[:4]) - 1, 1, 1)                # данные за год, предшествующий году публикации
        text = path.read_bytes().decode("utf-8-sig", errors="replace")
        recs = list(csv.DictReader(io.StringIO(text)))
        groups = {
            "taxpayers_org": (["G32", "G34"], "число налогоплательщиков-организаций, представивших декларации", "ед."),
            "taxpayers_ip": (["G33", "G35"], "число налогоплательщиков-ИП, представивших декларации", "ед."),
            "tax_base_org": (["G6", "G8"], "налоговая база организаций", "тыс. руб."),
            "tax_base_ip": (["G7", "G9"], "налоговая база ИП", "тыс. руб."),
            "tax_calculated_org": (["G10", "G12"], "исчисленный налог организаций", "тыс. руб."),
            "tax_calculated_ip": (["G11", "G13"], "исчисленный налог ИП", "тыс. руб."),
        }
        for key, (cols, name, unit) in groups.items():
            s = {}
            for r in recs:
                terr = _fix_mojibake(r.get("GA", ""))
                vals = [_num(r.get(c, "")) for c in cols]
                s[terr] = sum(vals) if not any(pd.isna(v) for v in vals) else float("nan")    # «X» – данные скрыты (налоговая тайна)
            self._add("usn_od", {"id": key, "name": name, "unit": unit}, "Y", pd.Series(s), period, rows, "5-УСН (открытые данные)")
