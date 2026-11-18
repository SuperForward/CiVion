"""Общее для разборщиков: числа, даты, заголовки, результат разбора, чтение таблиц xlsx / csv.

Правило ошибок: строка с проблемой пропускается и попадает в errors как {row, column, message} (по-русски),
остальные строки обрабатываются. Файл считается разобранным, если принята хотя бы одна строка."""

from __future__ import annotations

import csv
import io
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

MAX_ERRORS = 200
MIN_YEAR = 2000

MONTH_NAMES = {
    "января": 1, "январь": 1, "янв": 1, "февраля": 2, "февраль": 2, "фев": 2, "марта": 3, "март": 3, "мар": 3,
    "апреля": 4, "апрель": 4, "апр": 4, "мая": 5, "май": 5, "июня": 6, "июнь": 6, "июн": 6, "июля": 7, "июль": 7,
    "июл": 7, "августа": 8, "август": 8, "авг": 8, "сентября": 9, "сентябрь": 9, "сен": 9, "сент": 9,
    "октября": 10, "октябрь": 10, "окт": 10, "ноября": 11, "ноябрь": 11, "ноя": 11, "нояб": 11,
    "декабря": 12, "декабрь": 12, "дек": 12,
}


class ParseError(ValueError):
    """Файл разобрать нельзя целиком (не тот формат, нет нужных столбцов)."""


@dataclass
class ParseResult:
    kind: str
    rows: int = 0
    series: dict[tuple[str, date], float] = field(default_factory=dict)
    errors: list[dict] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    cash: dict | None = None            # {"balance": float, "at": date, "account": str} – из выписки
    n_errors_total: int = 0

    def err(self, row: int | None, column: str | None, message: str) -> None:
        self.n_errors_total += 1
        if len(self.errors) < MAX_ERRORS:
            self.errors.append({"row": row, "column": column, "message": message})

    def add(self, metric: str, month: date, value: float) -> None:
        k = (metric, month)
        self.series[k] = self.series.get(k, 0.0) + value

    def finish(self) -> ParseResult:
        if self.n_errors_total > len(self.errors):
            self.errors.append({"row": None, "column": None,
                                "message": f"Показаны первые {len(self.errors)} замечаний из {self.n_errors_total}."})
        self.series = {k: round(v, 2) for k, v in self.series.items()}
        return self


# ---------------------------------------------------------------- числа и даты

_NUM_STRIP = re.compile(r"[\s  '₽$€¥]|руб\.?|р\.|rub|usd|eur|cny", re.I)


def parse_number(v: Any) -> float | None:
    """Число из ячейки: 1 234,56 / 1,234.56 / (100) / −5. None – пусто; ValueError – не число."""
    if v is None:
        return None
    if isinstance(v, bool):
        raise ValueError("не число")
    if isinstance(v, int | float):
        if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
            return None
        return float(v)
    s = str(v).strip()
    if not s or s in ("-", "—", "–"):
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1]
    s = s.replace("−", "-").replace("–", "-")
    s = _NUM_STRIP.sub("", s)
    if "," in s and "." in s:
        s = s.replace(",", "") if s.rfind(".") > s.rfind(",") else s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        x = float(s)
    except ValueError as e:
        raise ValueError("не число") from e
    if math.isnan(x) or math.isinf(x):
        raise ValueError("не число")
    return -x if neg else x


_D_ISO = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[T\s].*)?$")
_D_RU = re.compile(r"^(\d{1,2})[./\-](\d{1,2})[./\-](\d{2}|\d{4})(?:[T\s,]+.*)?$")
_D_TXT = re.compile(r"^(\d{1,2})\s+([а-я]+)\.?\s+(\d{4})")
_M_NUM = re.compile(r"^(\d{1,2})[./\-](\d{4})$")
_M_ISO = re.compile(r"^(\d{4})[./\-](\d{1,2})$")
_M_TXT = re.compile(r"^([а-я]+)\.?\s*[-/ ]?\s*'?(\d{2}|\d{4})\s*(?:г\.?)?$")


def _valid(d: date) -> date:
    if d.year < MIN_YEAR or d > date.today() + timedelta(days=366):
        raise ValueError(f"дата вне допустимого диапазона ({d.strftime('%d.%m.%Y')})")
    return d


def _ymd(y: int, m: int, d: int) -> date:
    try:
        x = date(y, m, d)
    except ValueError as e:
        raise ValueError("несуществующая дата") from e
    return _valid(x)


def parse_date(v: Any) -> date | None:
    """Дата из ячейки: datetime, номер дня Excel, 31.12.2026, 31.12.26, 2026-12-31, 31/12/2026, «31 декабря 2026»,
    допускается время после даты. None – пусто; ValueError – не удалось разобрать."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if isinstance(v, datetime):
        return _valid(v.date())
    if isinstance(v, date):
        return _valid(v)
    if isinstance(v, int | float) and not isinstance(v, bool):
        if 20000 < v < 80000:
            return _valid((datetime(1899, 12, 30) + timedelta(days=float(v))).date())
        raise ValueError("не дата")
    s = str(v).strip().lower().replace("ё", "е")
    m = _D_ISO.match(s)
    if m:
        return _ymd(int(m[1]), int(m[2]), int(m[3]))
    m = _D_RU.match(s)
    if m:
        y = int(m[3])
        y = y + 2000 if y < 100 else y
        return _ymd(y, int(m[2]), int(m[1]))
    m = _D_TXT.match(s)
    if m and m[2] in MONTH_NAMES:
        return _ymd(int(m[3]), MONTH_NAMES[m[2]], int(m[1]))
    raise ValueError("не дата")


def parse_month(v: Any) -> date | None:
    """Первый день месяца из «01.2026», «2026-01», «январь 2026», «янв.26» или любой полной даты."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if isinstance(v, str):
        s = v.strip().lower().replace("ё", "е")
        m = _M_NUM.match(s)
        if m:
            return _ymd(int(m[2]), int(m[1]), 1)
        m = _M_ISO.match(s)
        if m:
            return _ymd(int(m[1]), int(m[2]), 1)
        m = _M_TXT.match(s)
        if m and m[1] in MONTH_NAMES:
            y = int(m[2])
            return _ymd(y + 2000 if y < 100 else y, MONTH_NAMES[m[1]], 1)
    d = parse_date(v)
    return d.replace(day=1) if d else None


def month_of(d: date) -> date:
    return d.replace(day=1)


# ---------------------------------------------------------------- заголовки

def norm_header(h: Any) -> str:
    s = "" if h is None else str(h)
    s = s.lower().replace("ё", "е")
    s = re.sub(r"[^0-9a-zа-я]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def match_columns(header: list[Any], synonyms: dict[str, list[str]]) -> dict[str, int]:
    """Поле -> индекс столбца. Сначала точное совпадение нормализованного заголовка, затем вхождение синонима
    (для синонимов от 4 букв). Один столбец отдаётся одному полю."""
    norm = [norm_header(h) for h in header]
    out: dict[str, int] = {}
    used: set[int] = set()
    for exact in (True, False):
        for fld, syns in synonyms.items():
            if fld in out:
                continue
            for i, h in enumerate(norm):
                if i in used or not h:
                    continue
                ok = any(h == s for s in syns) if exact else any(len(s) >= 4 and s in h for s in syns)
                if ok:
                    out[fld] = i
                    used.add(i)
                    break
    return out


# ---------------------------------------------------------------- чтение таблиц

def decode_text(data: bytes) -> str:
    """utf-8 (с BOM или без), иначе windows-1251."""
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("cp1251", errors="replace")


def _sniff(text: str) -> str:
    head = "\n".join(text.splitlines()[:5])
    counts = {d: head.count(d) for d in (";", "\t", ",", "|")}
    best = max(counts, key=lambda k: counts[k])
    return best if counts[best] else ";"


def read_csv(data: bytes) -> list[list[Any]]:
    text = decode_text(data)
    return [row for row in csv.reader(io.StringIO(text), delimiter=_sniff(text))]


def read_xlsx_sheets(data: bytes) -> list[tuple[str, list[list[Any]]]]:
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:      # noqa: BLE001  битый файл или не xlsx
        raise ParseError("Файл не открывается как xlsx. Сохраните таблицу в формате «Книга Excel (.xlsx)».") from e
    out = []
    try:
        for ws in wb.worksheets:
            out.append((ws.title, [list(r) for r in ws.iter_rows(values_only=True)]))
    finally:
        wb.close()
    return out


def sheets_of(data: bytes, ext: str) -> list[tuple[str, list[list[Any]]]]:
    if ext == ".xlsx":
        return read_xlsx_sheets(data)
    if ext in (".csv", ".txt"):
        return [("csv", read_csv(data))]
    raise ParseError(f"Тип файла {ext} не поддерживается (нужен .xlsx, .csv или .txt).")


def find_header(rows: list[list[Any]], synonyms: dict[str, list[str]], required: list[str],
                scan: int = 15) -> tuple[int, dict[str, int]] | None:
    """Строка заголовка среди первых `scan` строк, где найдены все обязательные поля -> (индекс строки, столбцы)."""
    best = None
    for i, row in enumerate(rows[:scan]):
        cols = match_columns(row, synonyms)
        if all(f in cols for f in required) and (best is None or len(cols) > len(best[1])):
            best = (i, cols)
    return best


def is_example_row(row: list[Any]) -> bool:
    """Строка-пример из шаблона: в любой ячейке текст начинается с «пример»."""
    return any(isinstance(c, str) and c.strip().lower().startswith("пример") for c in row)


def cell(row: list[Any], idx: int | None) -> Any:
    return row[idx] if idx is not None and idx < len(row) else None


def is_empty_row(row: list[Any]) -> bool:
    return all(c is None or (isinstance(c, str) and not c.strip()) for c in row)
