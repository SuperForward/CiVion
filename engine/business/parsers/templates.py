"""Шаблоны xlsx / csv: продажи, закупки, расходы, штат.

Заголовки узнаются без учёта регистра, пробелов и знаков препинания, по синонимам (SYNONYMS). Столбец «Примечание»
и строки, где любая ячейка начинается со слова «ПРИМЕР», пропускаются. Результат – месячные суммы:
  sales      -> revenue, checks, avg_check
  purchases  -> purchases (в рублях; валюта пересчитывается по курсу ЦБ на дату, см. fx), purchases_foreign:<ВАЛЮТА>
  expenses   -> expense:<категория>
  staff      -> headcount, payroll
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

from engine.business.parsers import categories
from engine.business.parsers.common import (
    ParseError,
    ParseResult,
    cell,
    find_header,
    is_empty_row,
    is_example_row,
    match_columns,
    month_of,
    parse_date,
    parse_month,
    parse_number,
    sheets_of,
)

KINDS = ("sales", "purchases", "expenses", "staff")
KIND_NAMES = {"sales": "Продажи", "purchases": "Закупки", "expenses": "Расходы", "staff": "Штат и ФОТ",
              "bank_statement": "Выписка 1С", "ofd": "Чеки ОФД"}

SYNONYMS: dict[str, dict[str, list[str]]] = {
    "sales": {
        "date": ["дата", "день", "дата продажи", "дата продаж", "date"],
        "amount": ["сумма", "выручка", "сумма продаж", "продажи", "оборот", "сумма руб", "amount", "revenue"],
        "checks": ["чеков", "число чеков", "количество чеков", "кол во чеков", "чеки", "checks"],
        "category": ["категория", "группа", "товарная группа", "category"],
    },
    "purchases": {
        "date": ["дата", "дата закупки", "дата поставки", "date"],
        "supplier": ["поставщик", "контрагент", "supplier"],
        "amount": ["сумма", "стоимость", "сумма закупки", "amount"],
        "currency": ["валюта", "currency"],
    },
    "expenses": {
        "date": ["дата", "date"],
        "article": ["статья", "статья расходов", "вид расхода", "расход", "article"],
        "amount": ["сумма", "сумма руб", "amount"],
    },
    "staff": {
        "month": ["месяц", "период", "дата", "month"],
        "headcount": ["численность", "штат", "количество сотрудников", "число сотрудников", "сотрудников",
                      "сотрудники", "headcount"],
        "payroll": ["фот", "фонд оплаты труда", "фонд оплаты", "зарплата", "начислено", "payroll"],
    },
}
REQUIRED = {"sales": ["date", "amount"], "purchases": ["date", "supplier", "amount"],
            "expenses": ["date", "article", "amount"], "staff": ["month"]}

CCY_ALIASES = {
    "RUB": "RUB", "RUR": "RUB", "РУБ": "RUB", "РУБ.": "RUB", "РУБЛЬ": "RUB", "РУБЛЕЙ": "RUB", "₽": "RUB", "Р": "RUB",
    "USD": "USD", "ДОЛЛАР": "USD", "ДОЛЛ": "USD", "$": "USD", "ДОЛЛАРОВ": "USD",
    "EUR": "EUR", "ЕВРО": "EUR", "€": "EUR",
    "CNY": "CNY", "ЮАНЬ": "CNY", "ЮАНЕЙ": "CNY", "RMB": "CNY", "CNH": "CNY", "¥": "CNY",
}

FxLookup = Callable[[str, date], float | None]


def detect_template_kind(sheets: list[tuple[str, list[list]]]) -> str | None:
    """Тип по заголовкам: сначала самые специфичные (штат, закупки, расходы), затем продажи."""
    for kind in ("staff", "purchases", "expenses", "sales"):
        for _name, rows in sheets:
            h = find_header(rows, SYNONYMS[kind], REQUIRED[kind])
            if h is None:
                continue
            if kind == "staff" and not ({"headcount", "payroll"} & set(h[1])):
                continue
            return kind
    return None


def _pick_sheet(kind: str, sheets: list[tuple[str, list[list]]]):
    for name, rows in sheets:
        h = find_header(rows, SYNONYMS[kind], REQUIRED[kind])
        if h is not None and not (kind == "staff" and not ({"headcount", "payroll"} & set(h[1]))):
            return name, rows, h
    return None


def parse_template(kind: str, data: bytes, ext: str, fx: FxLookup | None = None) -> ParseResult:
    if kind not in KINDS:
        raise ParseError(f"Неизвестный тип шаблона: {kind}")
    sheets = sheets_of(data, ext)
    picked = _pick_sheet(kind, sheets)
    if picked is None:
        need = {"sales": "«Дата», «Сумма»", "purchases": "«Дата», «Поставщик», «Сумма», «Валюта»",
                "expenses": "«Дата», «Статья», «Сумма»", "staff": "«Месяц», «Численность», «ФОТ»"}[kind]
        raise ParseError(f"Не найдена строка заголовков шаблона «{KIND_NAMES[kind]}». Ожидаются столбцы: {need}. "
                         "Скачайте шаблон в разделе «Мои данные».")
    _name, rows, (hi, cols) = picked
    res = ParseResult(kind=kind)
    names = {k: rows[hi][v] for k, v in cols.items()}
    dates: list[date] = []

    def colname(f: str) -> str:
        return str(names.get(f) or f)

    for ri in range(hi + 1, len(rows)):
        row, rn = rows[ri], ri + 1
        if is_empty_row(row) or is_example_row(row):
            continue
        try:
            if kind == "staff":
                _row_staff(res, row, rn, cols, colname, dates)
            else:
                _row_flow(kind, res, row, rn, cols, colname, dates, fx)
        except _Skip:
            continue
    if dates:
        res.meta.update({"date_from": min(dates).isoformat(), "date_to": max(dates).isoformat()})
    if res.rows == 0 and not res.errors:
        res.err(None, None, "В файле нет строк с данными (кроме заголовка и примера).")
    return res.finish()


class _Skip(Exception):
    pass


def _num(res: ParseResult, row, rn, cols, f, colname, *, required=True, allow_negative=True) -> float | None:
    raw = cell(row, cols.get(f))
    try:
        v = parse_number(raw)
    except ValueError:
        res.err(rn, colname(f), f"Не число: «{raw}». Укажите сумму цифрами, например 12 500,50.")
        raise _Skip from None
    if v is None:
        if required:
            res.err(rn, colname(f), "Не заполнено.")
            raise _Skip
        return None
    if not allow_negative and v < 0:
        res.err(rn, colname(f), "Значение не может быть отрицательным.")
        raise _Skip
    return v


def _date(res: ParseResult, row, rn, cols, f, colname, month: bool = False) -> date:
    raw = cell(row, cols.get(f))
    try:
        d = parse_month(raw) if month else parse_date(raw)
    except ValueError as e:
        msg = str(e)
        res.err(rn, colname(f), (f"Не удалось распознать {'месяц' if month else 'дату'}: «{raw}». "
                                 f"Формат: {'01.2026 или 2026-01' if month else '31.12.2026'}.")
                if msg == "не дата" else f"{msg[0].upper()}{msg[1:]}.")
        raise _Skip from None
    if d is None:
        res.err(rn, colname(f), "Не заполнено.")
        raise _Skip
    return d


def _try(fn, *a, **kw):
    """Значение поля или None, если поле с ошибкой (ошибка уже записана): так в строке видны все проблемные столбцы сразу."""
    try:
        return fn(*a, **kw), True
    except _Skip:
        return None, False


def _row_flow(kind, res, row, rn, cols, colname, dates, fx) -> None:
    d, ok = _try(_date, res, row, rn, cols, "date", colname)
    amount, ok2 = _try(_num, res, row, rn, cols, "amount", colname)
    ok = ok and ok2
    if kind == "sales":
        checks = None
        if "checks" in cols:
            checks, ok3 = _try(_num, res, row, rn, cols, "checks", colname, required=False, allow_negative=False)
            ok = ok and ok3
        if not ok:
            raise _Skip
        m = month_of(d)
        res.add("revenue", m, amount)
        if checks:
            res.add("checks", m, checks)
    elif kind == "purchases":
        raw_ccy = cell(row, cols.get("currency"))
        ccy = "RUB"
        if raw_ccy is not None and str(raw_ccy).strip():
            ccy = CCY_ALIASES.get(str(raw_ccy).strip().upper())
            if ccy is None:
                res.err(rn, colname("currency"), f"Неизвестная валюта «{raw_ccy}». Допустимы: RUB, USD, EUR, CNY.")
                ok = False
        if not ok:
            raise _Skip
        rub = amount
        if ccy != "RUB":
            rate = fx(ccy, d) if fx else None
            if rate is None:
                res.err(rn, colname("currency"), f"Нет курса {ccy} на {d.strftime('%d.%m.%Y')} – строка пропущена. "
                                                 "Укажите сумму в рублях или проверьте дату.")
                raise _Skip
            rub = amount * rate
            res.add(f"purchases_foreign:{ccy}", month_of(d), amount)
        res.add("purchases", month_of(d), rub)
    else:  # expenses
        if not ok:
            raise _Skip
        art = cell(row, cols.get("article"))
        res.add(f"expense:{categories.classify_expense(str(art) if art is not None else '')}", month_of(d), amount)
    dates.append(d)
    res.rows += 1


def _row_staff(res, row, rn, cols, colname, dates) -> None:
    m = _date(res, row, rn, cols, "month", colname, month=True)
    got = False
    if "headcount" in cols:
        v = _num(res, row, rn, cols, "headcount", colname, required=False, allow_negative=False)
        if v is not None:
            res.series[("headcount", m)] = v
            got = True
    if "payroll" in cols:
        v = _num(res, row, rn, cols, "payroll", colname, required=False, allow_negative=False)
        if v is not None:
            res.series[("payroll", m)] = v
            got = True
    if not got:
        res.err(rn, colname("headcount"), "Не заполнены ни численность, ни ФОТ.")
        raise _Skip
    dates.append(m)
    res.rows += 1


__all__ = ["KINDS", "KIND_NAMES", "SYNONYMS", "detect_template_kind", "match_columns", "parse_template"]
