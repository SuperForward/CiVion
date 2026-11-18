"""Банк России: курсы валют, ключевая ставка, инфляция и цель, RUONIA, вклады физлиц по регионам.

Страницы hd_base отдают HTML-таблицы (pandas.read_html); курсы – XML XML_dynamic.asp (кодировка windows-1251).
Диапазон всегда с начала истории (start_year) до сегодня: файлы небольшие (до 1,5 МБ), а новые дни и
пересмотры подхватываются без дополнительной логики. Не изменившийся файл не перезаписывается.
"""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET

import pandas as pd

from engine.sources.base import Context, FetchResult, Source, SourceUnavailable
from engine.sources.regions import region_code

LICENSE = "открытые данные Банка России (cbr.ru), использование со ссылкой на источник"
FX_URL = "https://www.cbr.ru/scripts/XML_dynamic.asp"
KEY_URL = "https://www.cbr.ru/hd_base/KeyRate/"
INFL_URL = "https://www.cbr.ru/hd_base/infl/"
RUONIA_URL = "https://www.cbr.ru/hd_base/ruonia/dynamics/"
DEPOSITS_URL = "https://www.cbr.ru/vfs/statistics/BankSector/Borrowings/02_06_Dep_ind.xlsx"   # как в extra_sources.yaml
DEFAULT_CCY = {"USD": "R01235", "EUR": "R01239", "CNY": "R01375", "TRY": "R01700J", "KZT": "R01335", "AED": "R01230"}


def _hd_params(start_year: int, today) -> dict:
    return {"UniDbQuery.Posted": "True", "UniDbQuery.From": f"01.01.{start_year}",
            "UniDbQuery.To": f"{today:%d.%m.%Y}"}


def _table(raw: bytes) -> pd.DataFrame:
    """Первая таблица страницы hd_base; первая колонка (дата) остаётся строкой: «9.2026» не должно стать числом."""
    # по умолчанию pandas считает запятую разделителем тысяч и читает «14,00» как 1400 (ставка хранилась ×100):
    # запятая здесь десятичная, пробелы в тысячах убирает _num
    tabs = pd.read_html(io.StringIO(raw.decode("utf-8", errors="replace")), converters={0: str}, decimal=",",
                        thousands=None)
    if not tabs:
        raise SourceUnavailable("на странице ЦБ нет таблицы – вёрстка изменилась")
    return tabs[0]


def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.astype(str).str.replace(r"\s", "", regex=True).str.replace(",", "."), errors="coerce")


class CbrSource(Source):
    name = "cbr"

    def fetch(self, ctx: Context) -> FetchResult:
        res = FetchResult()
        p = ctx.params
        start = int(p.get("start_year", 2013))
        d1, d2 = f"01/01/{start}", f"{ctx.today:%d/%m/%Y}"
        for ccy, code in (p.get("currencies") or DEFAULT_CCY).items():
            ctx.download(res, f"fx_{ccy.lower()}.xml", f"{FX_URL}?date_req1={d1}&date_req2={d2}&VAL_NM_RQ={code}",
                         check=lambda b: None if b.lstrip()[:5] == b"<?xml" else "ответ не XML")
        hd = _hd_params(start, ctx.today)
        for fname, url in (("key_rate.html", KEY_URL), ("inflation.html", INFL_URL), ("ruonia.html", RUONIA_URL)):
            ctx.download(res, fname, url, params=hd, check=lambda b: None if b"<table" in b else "нет таблицы")
        ctx.download(res, "deposits_households.xlsx", p.get("deposits_url", DEPOSITS_URL),
                     check=lambda b: None if b[:2] == b"PK" else "пришёл не xlsx")
        return res.require_some("ЦБ РФ")

    # ------------------------------------------------------------ разбор
    def parse(self, ctx: Context) -> pd.DataFrame:
        rows: list[tuple] = []
        self._meta.clear()
        d = ctx.raw_dir
        for ccy in (ctx.params.get("currencies") or DEFAULT_CCY):
            f = d / f"fx_{ccy.lower()}.xml"
            if f.exists():
                self._fx(f, ccy, rows)
        for fname, fn in (("key_rate.html", self._key_rate), ("inflation.html", self._inflation),
                          ("ruonia.html", self._ruonia)):
            if (d / fname).exists():
                fn(d / fname, rows)
        if (d / "deposits_households.xlsx").exists():
            self._deposits(d / "deposits_households.xlsx", rows)
        return self.frame(rows)

    def _fx(self, path, ccy, rows):
        root = ET.fromstring(path.read_bytes())
        sid = f"cbr.fx.{ccy.lower()}"
        for r in root.findall("Record"):
            v = r.find("VunitRate")
            val = float(v.text.replace(",", ".")) if v is not None else \
                float(r.find("Value").text.replace(",", ".")) / float(r.find("Nominal").text)
            rows.append((sid, pd.to_datetime(r.get("Date"), format="%d.%m.%Y"), val))
        self.add_meta(sid, name=f"Официальный курс ЦБ: {ccy} к рублю", unit="руб. за 1 ед. валюты", freq="D",
                      geo_level="country", geo_code="RU", source_url=FX_URL, license=LICENSE)

    def _key_rate(self, path, rows):
        t = _table(path.read_bytes())
        dt = pd.to_datetime(t.iloc[:, 0], format="%d.%m.%Y", errors="coerce")
        for p, v in zip(dt, _num(t.iloc[:, 1]), strict=False):
            if pd.notna(p) and pd.notna(v):
                rows.append(("cbr.key_rate", p, v))
        self.add_meta("cbr.key_rate", name="Ключевая ставка Банка России", unit="% годовых", freq="D",
                      geo_level="country", geo_code="RU", source_url=KEY_URL, license=LICENSE)

    def _inflation(self, path, rows):
        t = _table(path.read_bytes())
        # «Дата» – месяц.год (например, 9.2026); колонки: ключевая ставка, инфляция г/г, цель
        dt = pd.to_datetime("01." + t.iloc[:, 0].astype(str).str.strip().str.zfill(7), format="%d.%m.%Y", errors="coerce")
        for col, (sid, name, unit) in {2: ("cbr.infl_yoy", "Инфляция (ИПЦ) в годовом выражении", "% г/г"),
                                       3: ("cbr.infl_target", "Цель Банка России по инфляции", "%")}.items():
            if col >= t.shape[1]:
                continue
            for p, v in zip(dt, _num(t.iloc[:, col]), strict=False):
                if pd.notna(p) and pd.notna(v):
                    rows.append((sid, p, v))
            self.add_meta(sid, name=name, unit=unit, freq="M", geo_level="country", geo_code="RU",
                          source_url=INFL_URL, license=LICENSE)

    def _ruonia(self, path, rows):
        t = _table(path.read_bytes())
        dt = pd.to_datetime(t.iloc[:, 0], format="%d.%m.%Y", errors="coerce")
        for col, (sid, name, unit) in {1: ("cbr.ruonia", "Ставка RUONIA", "% годовых"),
                                       2: ("cbr.ruonia_volume", "Объём сделок RUONIA", "млрд руб.")}.items():
            for p, v in zip(dt, _num(t.iloc[:, col]), strict=False):
                if pd.notna(p) and pd.notna(v):
                    rows.append((sid, p, v))
            self.add_meta(sid, name=name, unit=unit, freq="D", geo_level="country", geo_code="RU",
                          source_url=RUONIA_URL, license=LICENSE)

    def _deposits(self, path, rows):
        """Вклады физлиц в рублях по субъектам, млн руб. на 1-е число; остаток «на 01.02» – конец января."""
        x = pd.read_excel(path, sheet_name="в рублях", header=None)
        dates = pd.to_datetime(x.iloc[1, 1:], format="%d.%m.%Y", errors="coerce")
        for i in range(2, len(x)):
            name = str(x.iloc[i, 0]).strip()
            code = "RU" if name.upper().startswith("РОССИЙСКАЯ ФЕДЕРАЦИЯ") else region_code(name)
            if not code:
                continue
            sid = f"cbr.deposits_households.{code.lower()}"
            for dt, v in zip(dates, pd.to_numeric(x.iloc[i, 1:], errors="coerce"), strict=False):
                if pd.notna(dt) and pd.notna(v):
                    rows.append((sid, dt - pd.offsets.MonthBegin(1), v))
            self.add_meta(sid, name=f"Вклады физлиц в рублях, {'Россия' if code == 'RU' else name}", unit="млн руб.",
                          freq="M", geo_level="country" if code == "RU" else "region", geo_code=code,
                          source_url=DEPOSITS_URL, license=LICENSE)
