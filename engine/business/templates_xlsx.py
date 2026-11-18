"""Шаблоны xlsx для загрузки данных: лист «Данные» (заголовок + строка-пример) и лист «Инструкция» на русском."""

from __future__ import annotations

import io
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

NOTE = "Примечание"
EXAMPLE_NOTE = "ПРИМЕР – удалите эту строку"

SPECS: dict[str, dict] = {
    "sales": {
        "title": "Продажи",
        "headers": ["Дата", "Сумма", "Чеков", "Категория"],
        "example": [date(2026, 1, 15), 45000, 38, "Букеты"],
        "formats": {0: "DD.MM.YYYY", 1: "#,##0.00", 2: "0"},
        "help": [
            "Одна строка – один день (или одна продажа): дата и сумма выручки в рублях.",
            "«Чеков» и «Категория» заполнять необязательно. Если указать число чеков, посчитаем средний чек.",
            "Даты: 31.12.2026, 2026-12-31 или обычная дата Excel. Суммы: 12 500,50 или 12500.5.",
            "Возвраты можно вносить отрицательной суммой.",
        ],
    },
    "purchases": {
        "title": "Закупки",
        "headers": ["Дата", "Поставщик", "Сумма", "Валюта"],
        "example": [date(2026, 1, 12), "ООО «Ромашка»", 120000, "RUB"],
        "formats": {0: "DD.MM.YYYY", 2: "#,##0.00"},
        "help": [
            "Одна строка – одна закупка у поставщика.",
            "Валюта: RUB, USD, EUR или CNY (если пусто – рубли). Валютные суммы пересчитаем в рубли по курсу ЦБ на дату закупки.",
            "Нужны все четыре столбца: дата, поставщик, сумма, валюта.",
        ],
    },
    "expenses": {
        "title": "Расходы",
        "headers": ["Дата", "Статья", "Сумма"],
        "example": [date(2026, 1, 10), "Аренда", 85000],
        "formats": {0: "DD.MM.YYYY", 2: "#,##0.00"},
        "help": [
            "Одна строка – один расход: дата, статья и сумма в рублях.",
            "Статьи распознаём по словам: аренда, зарплата, налоги, доставка, связь, электроэнергия, закупка и т. д. "
            "Всё остальное попадёт в «прочие».",
            "Закупки товара лучше вносить в шаблон «Закупки», чтобы не считать их дважды.",
        ],
    },
    "staff": {
        "title": "Штат и ФОТ",
        "headers": ["Месяц", "Численность", "ФОТ"],
        "example": ["01.2026", 6, 330000],
        "formats": {2: "#,##0.00"},
        "help": [
            "Одна строка – один месяц: численность сотрудников и фонд оплаты труда (ФОТ) в рублях.",
            "Месяц: 01.2026, 2026-01 или «январь 2026».",
        ],
    },
}


def build_template(kind: str) -> bytes:
    spec = SPECS[kind]
    wb = Workbook()
    ws = wb.active
    ws.title = "Данные"
    headers = spec["headers"] + [NOTE]
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DCE6F1")
        c.alignment = Alignment(horizontal="center")
    ws.append(spec["example"] + [EXAMPLE_NOTE])
    for c in ws[2]:
        c.font = Font(italic=True, color="808080")
    for idx, fmt in spec.get("formats", {}).items():
        ws.cell(row=2, column=idx + 1).number_format = fmt
    for i, h in enumerate(headers, start=1):
        ws.column_dimensions[get_column_letter(i)].width = max(14, len(h) + 6)
    ws.column_dimensions[get_column_letter(len(headers))].width = 32
    ws.freeze_panes = "A2"

    ins = wb.create_sheet("Инструкция")
    ins.column_dimensions["A"].width = 110
    ins.append([f"Шаблон «{spec['title']}» – CiVion"])
    ins["A1"].font = Font(bold=True, size=14)
    ins.append([""])
    for line in spec["help"]:
        ins.append([line])
    ins.append([""])
    ins.append(["Как загрузить: заполните лист «Данные» (строку-пример удалите), сохраните файл и загрузите его в разделе «Мои данные»."])
    ins.append(["Столбец «Примечание» и строки, где написано «ПРИМЕР», при загрузке игнорируются."])
    for row in ins.iter_rows():
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
