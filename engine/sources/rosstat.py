"""Росстат: недельные цены и ИПЦ, месячный ИПЦ (Россия и регионы), оборот розницы и общепита.

TLS. Сертификат rosstat.gov.ru выдан Минцифры (удостоверяющий центр Russian Trusted Root CA), которому Windows
здесь не доверяет. Доверие ограничено этим источником: сессия requests с verify=<пакет CA>, где пакет – certifi
+ reference/certs/russian_trusted_root_ca.pem, и она используется ТОЛЬКО для хостов *.rosstat.gov.ru / *.gks.ru
(ScopedHttp отказывает остальным). Проверка сертификата никогда не отключается, хранилище сертификатов системы
не трогается. Корневой сертификат (публичный, не секрет) перед использованием проверяется: это X.509-сертификат УЦ
с именем «Russian Trusted Root CA».

Ряды:
  rosstat.cpi_week.<товар>        недельный ИПЦ по отдельным товарам и услугам, % к предыдущей дате
  rosstat.price_week.<товар>      недельные средние потребительские цены, руб. за единицу
  rosstat.cpi_mom.<total|food|nonfood|services>   ИПЦ по России, % к предыдущему месяцу
  rosstat.cpi_region_mom.<код>    ИПЦ по субъектам (+ _food, _nonfood, _services), % к предыдущему месяцу
  rosstat.retail_turnover.<total|food|nonfood>, rosstat.catering_turnover   оборот розницы и общепита, млрд руб.
Страница «Розничная торговля» и её файлы могут отдавать 403/404: тогда эта часть пропускается (в notes), а
источник остаётся рабочим на остальных таблицах; если недоступно всё – SourceUnavailable.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from urllib.parse import urljoin, urlparse

import certifi
import pandas as pd
from cryptography import x509
from cryptography.x509.oid import NameOID

from engine.config import DATA_DIR, ROOT
from engine.data import rosstat as legacy
from engine.sources.base import Context, FetchResult, Http, Source, SourceUnavailable, slug
from engine.sources.regions import region_names

log = logging.getLogger("sources")
LICENSE = "открытые данные Росстата (rosstat.gov.ru), использование со ссылкой на источник"
TRUSTED_SUFFIXES = ("rosstat.gov.ru", "gks.ru")
ROOT_CA_CN = "Russian Trusted Root CA"
MONTHS_GEN = {"января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6, "июля": 7, "августа": 8,
              "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12}


# ------------------------------------------------------------------ доверие только для Росстата
def host_allowed(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return any(host == s or host.endswith("." + s) for s in TRUSTED_SUFFIXES)


def load_root_ca(path: Path) -> bytes:
    """Читает PEM и проверяет: это сертификат УЦ (CA=true) с CN «Russian Trusted Root CA». Иначе SourceUnavailable."""
    try:
        data = Path(path).read_bytes()
        cert = x509.load_pem_x509_certificate(data)
    except (OSError, ValueError) as e:
        raise SourceUnavailable(f"корневой сертификат {path} не читается как X.509 PEM: {e}") from e
    cn = [a.value for a in cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)]
    try:
        is_ca = cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
    except x509.ExtensionNotFound:
        is_ca = False
    if cn != [ROOT_CA_CN] or not is_ca:
        raise SourceUnavailable(f"{path}: не корневой сертификат УЦ «{ROOT_CA_CN}» (CN={cn}, CA={is_ca})")
    return data


def build_ca_bundle(cert_path: Path, out: Path | None = None) -> Path:
    """certifi + корневой сертификат Минцифры -> файл пакета CA (только для verify= у запросов к Росстату)."""
    ca = load_root_ca(cert_path)
    out = out or DATA_DIR / ".cache" / "rosstat_ca_bundle.pem"
    out.parent.mkdir(parents=True, exist_ok=True)
    bundle = Path(certifi.where()).read_bytes().rstrip(b"\n") + b"\n" + ca
    if not out.exists() or out.read_bytes() != bundle:
        out.write_bytes(bundle)
    return out


class ScopedHttp(Http):
    """HTTP-клиент, который ходит только на хосты Росстата и проверяет их по пакету certifi + Russian Trusted Root CA."""

    def __init__(self, bundle: Path, **kw):
        super().__init__(**kw)
        self.bundle = str(bundle)

    def get(self, url: str, **kw):
        if not host_allowed(url):
            raise ValueError(f"доверенный пакет CA Минцифры только для {TRUSTED_SUFFIXES}, не для {url}")
        kw["verify"] = self.bundle
        return super().get(url, **kw)


# ------------------------------------------------------------------ разбор таблиц
def parse_weekly(path: Path) -> pd.DataFrame:
    """Недельные таблицы (nedel_Ipc.xlsx, nedel_sred_cen.xlsx): листы по годам, строка 'Наименование' с датами
    «на 12 января», далее товары. Первый столбец года («**» – к концу прошлого года) не сопоставим – пропускается."""
    book = pd.ExcelFile(path)
    out = []
    for sheet in book.sheet_names:
        if not re.fullmatch(r"\d{4}", sheet.strip()):
            continue
        year = int(sheet)
        d = pd.read_excel(book, sheet_name=sheet, header=None)
        hdr = d.index[d[0].astype(str).str.strip() == "Наименование"]
        if not len(hdr):
            continue
        h = hdr[0]
        cols = {}
        for j, v in d.iloc[h].items():
            m = re.match(r"\s*на\s+(\d{1,2})\s+([а-я]+)(\*+)?", str(v))
            if j > 0 and m and m.group(2) in MONTHS_GEN and not m.group(3):
                cols[j] = pd.Timestamp(year, MONTHS_GEN[m.group(2)], int(m.group(1)))
        for i in range(h + 1, len(d)):
            name = d.iloc[i, 0]
            if pd.isna(name) or str(name).strip().startswith(("…", "*")):
                break
            for j, dt in cols.items():
                out.append((str(name).strip(), dt, d.iloc[i, j]))
    df = pd.DataFrame(out, columns=["item", "period", "value"])
    df["value"] = pd.to_numeric(df["value"].astype(str).str.replace(",", "."), errors="coerce")
    return df.dropna(subset=["value"])


def parse_cpi_monthly(path: Path) -> dict[str, pd.Series]:
    """ipc_mes_*.xlsx: листы 01–04 (все товары и услуги, продовольственные, непродовольственные, услуги);
    строки-месяцы «к концу предыдущего месяца», столбцы – годы. -> {'total': Series по месяцам, ...}"""
    book = pd.ExcelFile(path)
    names = {"01": "total", "02": "food", "03": "nonfood", "04": "services"}
    out = {}
    for sheet, key in names.items():
        if sheet not in book.sheet_names:
            continue
        d = pd.read_excel(book, sheet_name=sheet, header=None)
        yr = d.index[d.iloc[:, 1:].apply(lambda r: r.notna().sum() >= 3 and
                                         all(re.fullmatch(r"\d{4}(\.0)?", str(v)) for v in r.dropna()), axis=1)]
        if not len(yr):
            continue
        years = {j: int(float(v)) for j, v in d.iloc[yr[0]].items() if j > 0 and pd.notna(v)}
        vals = {}
        for i in range(yr[0] + 1, len(d)):
            label = legacy._label(d.iloc[i, 0])
            if str(d.iloc[i, 0]).strip().startswith("к декабрю"):
                break
            if label in legacy.MONTHS_RU:
                for j, y in years.items():
                    v = pd.to_numeric(str(d.iloc[i, j]).replace(",", "."), errors="coerce")
                    if pd.notna(v):
                        vals[pd.Timestamp(y, legacy.MONTHS_RU.index(label) + 1, 1)] = float(v)
        out[key] = pd.Series(vals).sort_index()
    return out


def _link(html: str, pattern: str) -> str | None:
    hits = re.findall(r'href="(/storage/mediabank/' + pattern + r')"', html)
    return sorted(set(hits))[-1] if hits else None


class RosstatSource(Source):
    name = "rosstat"

    def context(self) -> Context:
        ctx = super().context()
        cert = Path(ctx.params.get("cert_bundle", "reference/certs/russian_trusted_root_ca.pem"))
        cert = cert if cert.is_absolute() else ROOT / cert
        ctx.http = ScopedHttp(build_ca_bundle(cert), delay_s=float(ctx.params.get("delay_s", 1.0)))
        return ctx

    # ------------------------------------------------------------ скачивание
    def fetch(self, ctx: Context) -> FetchResult:
        res = FetchResult()
        base = "https://rosstat.gov.ru"
        wanted: list[tuple[str, str, str]] = []              # (страница, шаблон ссылки, имя файла или '' = как на сайте)
        pages = {"price": ctx.params["price_page"], "retail": ctx.params["retail_page"]}
        html = {}
        for key, url in pages.items():
            try:
                html[key] = ctx.http.text(url, encoding="utf-8")
            except SourceUnavailable as e:
                res.notes.append(f"страница {key}: {e}")
        p, r = html.get("price", ""), html.get("retail", "")
        wanted += [(p, r"nedel_Ipc\.xlsx", "nedel_Ipc.xlsx"), (p, r"nedel_sred_cen\.xlsx", "nedel_sred_cen.xlsx"),
                   (p, r"ipc_mes_\d{2}-\d{4}\.xlsx", ""), (p, r"ipc_RF_fo_sub_\d{2}-\d{4}\.xlsx", ""),
                   (r, r"Oborot_m_[\d-]+\.xlsx", ""), (r, r"Oborot_\d{2}-\d{4}\.xls", ""), (r, r"Obschepit_m_[\d-]+\.xls", "")]
        for page, pat, fname in wanted:
            href = _link(page, pat) if page else None
            if not href:
                res.notes.append(f"на странице нет ссылки {pat}")
                continue
            name = fname or href.rsplit("/", 1)[-1]
            ctx.download(res, name, urljoin(base, href),
                         check=lambda b: None if b[:2] == b"PK" or b[:4] == b"\xd0\xcf\x11\xe0" else "пришёл не файл Excel")
        return res.require_some("Росстат")

    # ------------------------------------------------------------ разбор
    def parse(self, ctx: Context) -> pd.DataFrame:
        self._meta.clear()
        rows: list[tuple] = []
        d = ctx.raw_dir
        for fname, kind, label, unit in (("nedel_Ipc.xlsx", "cpi_week", "Недельный ИПЦ", "% к предыдущей дате регистрации"),
                                         ("nedel_sred_cen.xlsx", "price_week", "Средняя потребительская цена", "руб. за единицу")):
            if (d / fname).exists():
                w = parse_weekly(d / fname)
                for item, g in w.groupby("item"):
                    sid = f"rosstat.{kind}.{slug(item)}"
                    rows += [(sid, p, v) for p, v in zip(g["period"], g["value"], strict=False)]
                    self.add_meta(sid, name=f"{label}: {item}", unit=unit, freq="W", geo_level="country", geo_code="RU",
                                  source_url=ctx.params.get("price_page", ""), license=LICENSE)
        mes = sorted(d.glob("ipc_mes_*.xlsx"), key=_file_month)
        if mes:
            yfrom = int(ctx.params.get("cpi_year_from", 2013))
            for key, s in parse_cpi_monthly(mes[-1]).items():
                sid = f"rosstat.cpi_mom.{key}"
                rows += [(sid, p, v) for p, v in s[s.index.year >= yfrom].items()]
                self.add_meta(sid, name=f"ИПЦ, {_CPI_NAMES[key]}, к предыдущему месяцу", unit="% к предыдущему месяцу",
                              freq="M", geo_level="country", geo_code="RU", source_url=ctx.params.get("price_page", ""),
                              license=LICENSE)
        regional = []
        for f in sorted(d.glob("ipc_RF_fo_sub_*.xlsx"), key=_file_month):
            try:
                regional.append(legacy.load_cpi_regions(f))
            except (ValueError, KeyError) as e:
                log.warning("rosstat_cpi_regions_failed  %s: %s", f.name, e)
        if regional:
            df = pd.concat(regional).drop_duplicates(["date", "terr_code"], keep="last")
            df = df[df["level"].isin(["rf", "region"])]
            # код субъекта: 2 знака, у автономных округов внутри субъекта (11100, 71100, 71140) и «без АО» (11001, 71001) – 5
            df = df.assign(code=[("ru" if lv == "rf" else (tc[:2] if tc[2:] == "000000" else tc[:5]))
                                 for lv, tc in zip(df["level"], df["terr_code"], strict=False)])
            for col, suffix, name in (("cpi", "", "ИПЦ"), ("cpi_food", "_food", "ИПЦ, продовольственные товары"),
                                      ("cpi_nonfood", "_nonfood", "ИПЦ, непродовольственные товары"),
                                      ("cpi_services", "_services", "ИПЦ, услуги")):
                for (level, code, tname), g in df.groupby(["level", "code", "terr_name"]):
                    sid = f"rosstat.cpi_region_mom{suffix}.{str(code).lower()}"
                    rows += [(sid, p, v) for p, v in zip(g["date"], g[col], strict=False)]
                    self.add_meta(sid, name=f"{name}, {'Россия' if level == 'rf' else region_names().get(str(code), tname)}, к предыдущему месяцу",
                                  unit="% к предыдущему месяцу", freq="M", geo_level="country" if level == "rf" else "region",
                                  geo_code="RU" if level == "rf" else str(code), source_url=ctx.params.get("price_page", ""),
                                  license=LICENSE)
        self._retail(d, ctx, rows)
        return self.frame(rows)

    def _retail(self, d: Path, ctx: Context, rows: list[tuple]) -> None:
        frames = []
        for f in sorted(d.glob("Oborot_*.xls")):
            if f.name.startswith("Oborot_m_"):
                continue
            try:
                frames.append(legacy.load_retail_monthly(f))
            except (ValueError, KeyError, IndexError) as e:
                log.warning("rosstat_retail_failed  %s: %s", f.name, e)
        for f in sorted(d.glob("Oborot_m_*.xlsx")):
            try:
                frames.append(legacy.load_retail_current_year(f))
            except (ValueError, KeyError, IndexError) as e:
                log.warning("rosstat_retail_failed  %s: %s", f.name, e)
        if frames:
            df = pd.concat(frames).drop_duplicates("date", keep="last").sort_values("date")
            for col, name in (("retail", "всего"), ("food", "продовольственные товары"), ("nonfood", "непродовольственные товары")):
                sid = f"rosstat.retail_turnover.{'total' if col == 'retail' else col}"
                rows += [(sid, p, v) for p, v in zip(df["date"], df[col], strict=False)]
                self.add_meta(sid, name=f"Оборот розничной торговли, {name}", unit="млрд руб.", freq="M", geo_level="country",
                              geo_code="RU", source_url=ctx.params.get("retail_page", ""), license=LICENSE)
        cat = []
        for f in sorted(d.glob("Obschepit_m_*.xls")):
            try:
                cat.append(legacy.load_catering_current_year(f))
            except (ValueError, KeyError, IndexError) as e:
                log.warning("rosstat_catering_failed  %s: %s", f.name, e)
        if cat:
            df = pd.concat(cat).drop_duplicates("date", keep="last")
            rows += [("rosstat.catering_turnover", p, v) for p, v in zip(df["date"], df["catering"], strict=False)]
            self.add_meta("rosstat.catering_turnover", name="Оборот общественного питания", unit="млрд руб.", freq="M",
                          geo_level="country", geo_code="RU", source_url=ctx.params.get("retail_page", ""), license=LICENSE)


_CPI_NAMES = {"total": "все товары и услуги", "food": "продовольственные товары", "nonfood": "непродовольственные товары",
              "services": "услуги"}


def _file_month(p: Path) -> tuple[int, int]:
    m = re.search(r"(\d{2})-(\d{4})", p.name)
    return (int(m.group(2)), int(m.group(1))) if m else (0, 0)
