"""Синтетические данные: только вымышленные компании и счета (ООО Ромашка, счёт 40702810000000000001).
Используются демо-бизнесом (engine.business.demo) и тестами; настоящих персональных данных здесь нет."""

from __future__ import annotations

import calendar
import io
from datetime import date, datetime

import numpy as np
from openpyxl import Workbook

OWN_ACCOUNT = "40702810000000000001"
OWN_NAME = "ООО Ромашка"
OWN_INN = "1655000001"

# сезонность цветочного магазина: пики 14 февраля и 8 марта, летний провал, 1 сентября и предновогодний спрос
FLOWER_SEASON = {1: 0.85, 2: 1.40, 3: 1.65, 4: 1.00, 5: 1.10, 6: 0.80, 7: 0.62, 8: 0.68, 9: 1.08, 10: 0.95, 11: 0.90, 12: 1.15}


def add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    return date(d.year + m // 12, m % 12 + 1, 1)


def month_list(last: date, n: int) -> list[date]:
    """n месяцев, последний – месяц `last` (первое число)."""
    return [add_months(last.replace(day=1), -(n - 1 - i)) for i in range(n)]


def daily_sales(months: list[date], base: float = 1_350_000.0, growth_yoy: float = 0.09, seed: int = 7) -> list[tuple[date, float, int]]:
    """(дата, выручка, число чеков) по дням; пики 14.02 и 8.03, провал летом. Сумма месяца = база × сезон × тренд ± шум."""
    rng = np.random.default_rng(seed)
    out = []
    for i, m in enumerate(months):
        ndays = calendar.monthrange(m.year, m.month)[1]
        target = base * FLOWER_SEASON[m.month] * (1 + growth_yoy) ** (i / 12.0) * float(rng.normal(1.0, 0.04))
        w = np.array([1.0 + 0.25 * (date(m.year, m.month, d).weekday() >= 4) + float(rng.normal(0, 0.08)) for d in range(1, ndays + 1)])
        if m.month == 2:
            w[13] *= 6.0
            w[12] *= 2.0
        if m.month == 3:
            w[7] *= 9.0
            w[6] *= 3.5
            w[5] *= 1.8
        if m.month == 9:
            w[0] *= 3.0
        w = np.maximum(w, 0.05)
        amounts = target * w / w.sum()
        for d in range(1, ndays + 1):
            a = round(float(amounts[d - 1]), 2)
            avg = 1750 + float(rng.normal(0, 80))
            out.append((date(m.year, m.month, d), a, max(1, int(round(a / avg)))))
    return out


def monthly_totals(rows: list[tuple[date, float, int]]) -> dict[date, float]:
    t: dict[date, float] = {}
    for d, a, _c in rows:
        t[d.replace(day=1)] = t.get(d.replace(day=1), 0.0) + a
    return t


def sales_xlsx(rows: list[tuple[date, float, int]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Данные"
    ws.append(["Дата", "Сумма", "Чеков", "Категория", "Примечание"])
    ws.append([date(2020, 1, 1), 1, 1, "Букеты", "ПРИМЕР – удалите эту строку"])
    for d, a, c in rows:
        ws.append([d, a, c, "Букеты"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def sales_csv(rows: list[tuple[date, float, int]]) -> bytes:
    lines = ["Дата;Сумма;Чеков;Категория"] + [f"{d:%d.%m.%Y};" + f"{a:.2f}".replace(".", ",") + f";{c};Букеты" for d, a, c in rows]
    return ("\n".join(lines) + "\n").encode("utf-8")


def _xlsx(headers: list[str], rows: list[list]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Данные"
    ws.append(headers)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def purchases_xlsx(months: list[date], revenue: dict[date, float], fx=None, share: float = 0.46) -> bytes:
    """Закупки: ООО Ромашка-Опт в рублях, Flora Holland BV в евро, Yunnan Flowers Co в юанях – суммы сходятся с долей `share` выручки."""
    rows = []
    for m in months:
        total = revenue.get(m, 0.0) * share
        mid = date(m.year, m.month, 12)
        parts = (("ООО Ромашка-Опт", "RUB", 0.34), ("Flora Holland BV", "EUR", 0.50), ("Yunnan Flowers Co", "CNY", 0.16))
        for name, ccy, p in parts:
            rub = total * p
            rate = fx(ccy, mid) if (fx and ccy != "RUB") else (1.0 if ccy == "RUB" else None)
            if rate is None:
                rows.append([mid, name, round(rub, 2), "RUB"])
            else:
                rows.append([mid, name, round(rub / rate, 2), ccy])
    return _xlsx(["Дата", "Поставщик", "Сумма", "Валюта"], rows)


def expenses_by_month(months: list[date], revenue: dict[date, float], seed: int = 11) -> dict[date, dict[str, float]]:
    rng = np.random.default_rng(seed)
    out = {}
    for i, m in enumerate(months):
        idx = (1 + 0.08) ** (i // 12)                      # индексация аренды и зарплат раз в год
        rev = revenue.get(m, 0.0)
        out[m] = {
            "rent": round(150_000 * idx, 2),
            "payroll": round((300_000 + 0.03 * rev) * idx * float(rng.normal(1.0, 0.015)), 2),
            "energy": round(26_000 * float(rng.normal(1.0, 0.05)), 2),
            "logistics": round(0.02 * rev * float(rng.normal(1.0, 0.05)), 2),
            "other": round(55_000 * float(rng.normal(1.0, 0.08)), 2),
            "telecom": round(5_200.0, 2),
            "taxes": round(0.06 * rev * 0.55, 2),
        }
    return out


def expenses_xlsx(months: list[date], exp: dict[date, dict[str, float]]) -> bytes:
    art = {"rent": "Аренда помещения", "payroll": "Заработная плата", "energy": "Электроэнергия",
           "logistics": "Доставка", "other": "Хозяйственные расходы", "telecom": "Связь и интернет"}
    rows = []
    for m in months:
        for k, a in exp[m].items():
            if k in art:
                rows.append([date(m.year, m.month, 10), art[k], a])
    return _xlsx(["Дата", "Статья", "Сумма"], rows)


def staff_xlsx(months: list[date], exp: dict[date, dict[str, float]]) -> bytes:
    rows = [[f"{m.month:02d}.{m.year}", 5 + (i // 14), exp[m]["payroll"]] for i, m in enumerate(months)]
    return _xlsx(["Месяц", "Численность", "ФОТ"], rows)


def bank_statement(months: list[date], daily: list[tuple[date, float, int]], exp: dict[date, dict[str, float]],
                   closing_balance: float, purchases_total: dict[date, float], credit_interest: float = 19_000.0,
                   encoding: str = "cp1251") -> bytes:
    """Выписка 1CClientBankExchange за `months`: поступления по дням (эквайринг), платежи по статьям. Закрывается остатком closing_balance."""
    first = months[0]
    last = months[-1]
    d_from = first
    d_to = date(last.year, last.month, calendar.monthrange(last.year, last.month)[1])
    docs: list[tuple[date, str, str, float]] = []        # (дата, in|out, текст, сумма)
    ms = set(months)
    for d, a, _c in daily:
        if d.replace(day=1) in ms:
            docs.append((d, "in", f"Поступления по эквайрингу за {d:%d.%m.%Y}", a))
    for m in months:
        e = exp[m]
        day = lambda n, m=m: date(m.year, m.month, min(n, calendar.monthrange(m.year, m.month)[1]))  # noqa: E731
        docs += [
            (day(5), "out", "Оплата аренды помещения по договору № 12/А", e["rent"]),
            (day(10), "out", "Заработная плата сотрудникам за месяц, без НДС", e["payroll"]),
            (day(15), "out", "Оплата электроэнергии по счёту № 884", e["energy"]),
            (day(16), "out", "Оплата услуг доставки по договору", e["logistics"]),
            (day(17), "out", "Оплата хозяйственных расходов", e["other"]),
            (day(18), "out", "Оплата услуг связи и интернета", e["telecom"]),
            (day(28), "out", "ЕНП, налоги и страховые взносы, уведомление", e["taxes"]),
            (day(20), "out", "Погашение процентов по кредитному договору № 7710", credit_interest),
            (day(12), "out", "Оплата по счёту за цветы, закупка товара", purchases_total.get(m, 0.0)),
        ]
    docs.sort(key=lambda x: (x[0], x[1]))
    income = sum(a for _d, k, _t, a in docs if k == "in")
    outgo = sum(a for _d, k, _t, a in docs if k == "out")
    opening = closing_balance - income + outgo
    L = ["1CClientBankExchange", "ВерсияФормата=1.03", "Кодировка=Windows", "Отправитель=Синтетический банк",
         f"ДатаСоздания={d_to:%d.%m.%Y}", f"ДатаНачала={d_from:%d.%m.%Y}", f"ДатаКонца={d_to:%d.%m.%Y}", f"РасчСчет={OWN_ACCOUNT}",
         "СекцияРасчСчет", f"ДатаНачала={d_from:%d.%m.%Y}", f"ДатаКонца={d_to:%d.%m.%Y}", f"РасчСчет={OWN_ACCOUNT}",
         f"НачальныйОстаток={opening:.2f}", f"ВсегоПоступило={income:.2f}", f"ВсегоСписано={outgo:.2f}",
         f"КонечныйОстаток={closing_balance:.2f}", "КонецРасчСчет"]
    for n, (d, k, text, amount) in enumerate(docs, start=1):
        if k == "in":
            payer, payer_acc, recv, recv_acc = "Синтетический эквайринг", "30101810000000000002", OWN_NAME, OWN_ACCOUNT
        else:
            payer, payer_acc, recv, recv_acc = OWN_NAME, OWN_ACCOUNT, _payee(text), "40702810000000000099"
        L += ["СекцияДокумент=Платежное поручение", f"Номер={n}", f"Дата={d:%d.%m.%Y}", f"Сумма={amount:.2f}",
              f"ПлательщикСчет={payer_acc}", f"Плательщик={payer}", f"ПлательщикИНН={OWN_INN if k == 'out' else '7700000002'}",
              f"ПолучательСчет={recv_acc}", f"Получатель={recv}", f"ПолучательИНН={'7700000003' if k == 'out' else OWN_INN}",
              f"НазначениеПлатежа={text}", "КонецДокумента"]
    L.append("КонецФайла")
    return ("\r\n".join(L) + "\r\n").encode(encoding)


def _payee(text: str) -> str:
    t = text.lower()
    if "аренд" in t:
        return "ИП Иванов (синтетический арендодатель)"
    if "заработная" in t:
        return "Сотрудники по ведомости"
    if "енп" in t:
        return "Казначейство (синтетическое)"
    if "кредит" in t:
        return "Синтетический банк"
    if "цвет" in t:
        return "ООО Ромашка-Опт"
    return "ООО Синтетический поставщик"


def ofd_csv(rows: list[tuple[datetime, float, str]]) -> bytes:
    """Выгрузка чеков ОФД: (дата и время, сумма, признак расчёта: «приход» / «возврат прихода» / «расход»)."""
    lines = ["Дата/время;Сумма;Признак расчёта;Номер ФД"]
    for i, (dt, a, sign) in enumerate(rows, start=1):
        lines.append(f"{dt:%d.%m.%Y %H:%M:%S};" + f"{a:.2f}".replace(".", ",") + f";{sign};{i}")
    return ("\n".join(lines) + "\n").encode("cp1251")
