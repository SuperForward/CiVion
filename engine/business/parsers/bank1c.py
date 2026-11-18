"""Выписка банка в формате 1С «1CClientBankExchange» (.txt, windows-1251 или utf-8).

Читаем заголовок (РасчСчет, ДатаНачала, ДатаКонца), секцию остатков СекцияРасчСчет (НачальныйОстаток, КонечныйОстаток)
и блоки СекцияДокумент ... КонецДокумента. Документ – поступление, если наш счёт указан как ПолучательСчет, и списание,
если как ПлательщикСчет. Метрики по месяцам:
  bank_income        – поступления (кроме кредитов, внутренних переводов и возвратов налогов, см. income_exclude)
  expense:<категория> – списания по категориям (configs/bank_categories.yaml)
Остаток денег (КонечныйОстаток по нашему счёту) возвращается в result.cash.
"""

from __future__ import annotations

from datetime import date

from engine.business.parsers import categories
from engine.business.parsers.common import (
    ParseError,
    ParseResult,
    decode_text,
    month_of,
    parse_date,
    parse_number,
)

SIGNATURE = "1CClientBankExchange"


def is_bank_statement(data: bytes) -> bool:
    head = decode_text(data[:2000]).lower().splitlines()[:5]
    return any(SIGNATURE.lower() in ln for ln in head)


def _kv(line: str) -> tuple[str, str] | None:
    if "=" not in line:
        return None
    k, v = line.split("=", 1)
    return k.strip(), v.strip()


def parse_bank_statement(data: bytes) -> ParseResult:
    text = decode_text(data)
    lines = [ln.rstrip("\r") for ln in text.split("\n")]
    if not any(SIGNATURE.lower() in ln.lower() for ln in lines[:5]):
        raise ParseError("Это не выписка 1С: в начале файла нет строки «1CClientBankExchange».")
    res = ParseResult(kind="bank_statement")
    header: dict[str, str] = {}
    accounts: dict[str, dict[str, str]] = {}         # РасчСчет -> поля секции остатков
    docs: list[tuple[int, dict[str, str]]] = []

    mode = "head"
    cur: dict[str, str] = {}
    cur_start = 0
    for i, raw in enumerate(lines, start=1):
        ln = raw.strip()
        if not ln:
            continue
        low = ln.lower()
        if low.startswith("секциярасчсчет"):
            mode, cur = "acc", {}
            continue
        if low.startswith("конецрасчсчета") or low.startswith("конецрасчсчет"):
            if cur.get("РасчСчет"):
                accounts[cur["РасчСчет"]] = cur
            mode, cur = "head", {}
            continue
        if low.startswith("секциядокумент"):
            mode, cur, cur_start = "doc", {"_тип": ln.split("=", 1)[1].strip() if "=" in ln else ""}, i
            continue
        if low.startswith("конецдокумента"):
            if mode == "doc":
                docs.append((cur_start, cur))
            mode, cur = "head", {}
            continue
        if low.startswith("конецфайла"):
            break
        kv = _kv(ln)
        if kv is None:
            continue
        if mode == "head":
            header[kv[0]] = kv[1]
        else:
            cur[kv[0]] = kv[1]
    if mode == "doc" and cur:
        res.err(cur_start, "СекцияДокумент", "Документ не закрыт строкой «КонецДокумента» – файл оборван, документ пропущен.")

    own = header.get("РасчСчет", "").strip()
    if not own and len(accounts) == 1:
        own = next(iter(accounts))
    if not own:
        raise ParseError("В выписке не указан расчётный счёт (РасчСчет): не получится отделить поступления от списаний.")
    res.meta["account"] = own

    d_from = _safe_date(header.get("ДатаНачала"))
    d_to = _safe_date(header.get("ДатаКонца"))
    dates: list[date] = []
    acc = accounts.get(own)
    if acc:
        a_from, a_to = _safe_date(acc.get("ДатаНачала")), _safe_date(acc.get("ДатаКонца"))
        d_from, d_to = d_from or a_from, d_to or a_to
        try:
            end = parse_number(acc.get("КонечныйОстаток"))
            start = parse_number(acc.get("НачальныйОстаток"))
        except ValueError:
            end = start = None
            res.err(None, "КонечныйОстаток", "Остаток на счёте не число – остаток денег не обновлён.")
        if end is not None:
            res.cash = {"balance": end, "at": d_to or date.today(), "account": own}
            res.meta["cash_balance"] = end
        if start is not None:
            res.meta["opening_balance"] = start
    else:
        res.err(None, "СекцияРасчСчет", "В выписке нет остатков по вашему счёту – остаток денег не обновлён.")

    n_in = n_out = 0
    for start_line, d in docs:
        try:
            amount = parse_number(d.get("Сумма"))
        except ValueError:
            res.err(start_line, "Сумма", f"Не число: «{d.get('Сумма')}».")
            continue
        if amount is None or amount <= 0:
            res.err(start_line, "Сумма", "Сумма документа пустая или не положительная – пропущено.")
            continue
        payer, recv = d.get("ПлательщикСчет", "").strip(), d.get("ПолучательСчет", "").strip()
        purpose = d.get("НазначениеПлатежа", "")
        if recv == own and payer != own:
            direction = "in"
            raw_date = d.get("ДатаПоступило") or d.get("Дата")
        elif payer == own and recv != own:
            direction = "out"
            raw_date = d.get("ДатаСписано") or d.get("Дата")
        elif payer == own and recv == own:
            continue                                    # перевод между своими счетами
        else:
            res.err(start_line, "ПлательщикСчет/ПолучательСчет",
                    "Ни плательщик, ни получатель не совпадают с вашим расчётным счётом – документ пропущен.")
            continue
        try:
            dt = parse_date(raw_date)
        except ValueError as e:
            res.err(start_line, "Дата", f"Дата документа не распознана: «{raw_date}» ({e}).")
            continue
        if dt is None:
            res.err(start_line, "Дата", "У документа нет даты.")
            continue
        m = month_of(dt)
        if direction == "in":
            if categories.is_non_revenue_income(purpose, d.get("Плательщик")):
                continue
            res.add("bank_income", m, amount)
            n_in += 1
        else:
            cat = categories.classify_expense(d.get("Получатель"), purpose)
            res.add(f"expense:{cat}", m, amount)
            n_out += 1
        dates.append(dt)
        res.rows += 1
    if dates:
        d_from, d_to = d_from or min(dates), d_to or max(dates)
    if d_from:
        res.meta["date_from"] = d_from.isoformat()
    if d_to:
        res.meta["date_to"] = d_to.isoformat()
    res.meta.update({"income_docs": n_in, "expense_docs": n_out})
    if not docs:
        res.err(None, None, "В выписке нет платёжных документов (СекцияДокумент).")
    return res.finish()


def _safe_date(s: str | None) -> date | None:
    try:
        return parse_date(s)
    except ValueError:
        return None
