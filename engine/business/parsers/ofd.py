"""Выгрузка чеков из личного кабинета ОФД (csv / xlsx).

Нужные столбцы (названия узнаются по синонимам): дата и время чека, сумма, признак расчёта («приход» / «возврат прихода»).
Помесячно: revenue = приходы − возвраты, checks = число приходов − число возвратов, avg_check = revenue / checks.
Чеки расхода и возврата расхода (закупки через кассу) в выручку не входят и пропускаются."""

from __future__ import annotations

from datetime import date

from engine.business.parsers.common import (
    ParseError,
    ParseResult,
    cell,
    find_header,
    is_empty_row,
    month_of,
    parse_date,
    parse_number,
    sheets_of,
)

SYNONYMS = {
    "date": ["дата время", "дата и время", "дата чека", "дата документа", "дата время чека", "дата и время чека",
             "дата", "время", "datetime"],
    "amount": ["сумма", "итог", "сумма чека", "сумма расчета", "сумма документа", "итого", "total", "amount"],
    "sign": ["признак расчета", "тип чека", "тип документа", "вид операции", "тип расчета", "признак", "тип операции",
             "operation type"],
}
REQUIRED = ["date", "amount", "sign"]


def is_ofd(sheets) -> bool:
    return any(find_header(rows, SYNONYMS, REQUIRED) is not None for _n, rows in sheets)


def _sign(v) -> int | None:
    """+1 приход, −1 возврат прихода, 0 – чек, который в выручку не входит, None – не распознано."""
    s = str(v if v is not None else "").strip().lower().replace("ё", "е")
    if not s:
        return None
    if s in ("1", "приход"):
        return 1
    if s in ("2", "возврат прихода", "возврат"):
        return -1
    if s in ("3", "4", "расход", "возврат расхода"):
        return 0
    if "возврат" in s and "расход" not in s:
        return -1
    if "приход" in s:
        return 1
    if "расход" in s:
        return 0
    return None


def parse_ofd(data: bytes, ext: str) -> ParseResult:
    sheets = sheets_of(data, ext)
    found = None
    for _n, rows in sheets:
        h = find_header(rows, SYNONYMS, REQUIRED)
        if h is not None:
            found = (rows, h)
            break
    if found is None:
        raise ParseError("Не найдены столбцы выгрузки ОФД: дата и время, сумма, признак расчёта (приход / возврат прихода).")
    rows, (hi, cols) = found
    names = {k: rows[hi][v] for k, v in cols.items()}
    res = ParseResult(kind="ofd")
    dates: list[date] = []
    for ri in range(hi + 1, len(rows)):
        row, rn = rows[ri], ri + 1
        if is_empty_row(row):
            continue
        try:
            d = parse_date(cell(row, cols["date"]))
        except ValueError:
            res.err(rn, str(names["date"]), f"Не удалось распознать дату чека: «{cell(row, cols['date'])}».")
            continue
        if d is None:
            res.err(rn, str(names["date"]), "Не заполнено.")
            continue
        try:
            amount = parse_number(cell(row, cols["amount"]))
        except ValueError:
            res.err(rn, str(names["amount"]), f"Не число: «{cell(row, cols['amount'])}».")
            continue
        if amount is None:
            res.err(rn, str(names["amount"]), "Не заполнено.")
            continue
        sg = _sign(cell(row, cols["sign"]))
        if sg is None:
            res.err(rn, str(names["sign"]), f"Не распознан признак расчёта: «{cell(row, cols['sign'])}». "
                                            "Ожидается «приход» или «возврат прихода».")
            continue
        if sg == 0:
            continue
        amount = abs(amount)
        m = month_of(d)
        res.add("revenue", m, sg * amount)
        res.add("checks", m, sg)
        dates.append(d)
        res.rows += 1
    for (k, m), v in list(res.series.items()):
        if k == "checks" and v > 0:
            res.series[("avg_check", m)] = res.series.get(("revenue", m), 0.0) / v
    if dates:
        res.meta.update({"date_from": min(dates).isoformat(), "date_to": max(dates).isoformat()})
    if res.rows == 0 and not res.errors:
        res.err(None, None, "В выгрузке нет чеков прихода.")
    return res.finish()


__all__ = ["is_ofd", "month_of", "parse_ofd"]
