"""Разборщики файлов клиента. Вход – байты файла, выход – ParseResult (месячные ряды, ошибки по строкам, остаток денег)."""

from __future__ import annotations

from engine.business.parsers import bank1c, ofd, templates
from engine.business.parsers.common import ParseError, ParseResult, decode_text, sheets_of

KINDS = ("sales", "purchases", "expenses", "staff", "bank_statement", "ofd")
KIND_NAMES = templates.KIND_NAMES


def detect_kind(data: bytes, ext: str) -> str | None:
    """Тип файла по содержимому: выписка 1С, чеки ОФД или один из шаблонов. None – не удалось определить."""
    ext = ext.lower()
    if ext == ".txt" or ext == ".csv":
        if bank1c.is_bank_statement(data):
            return "bank_statement"
    if ext == ".txt":
        return None
    try:
        sheets = sheets_of(data, ext)
    except ParseError:
        return None
    if ofd.is_ofd(sheets):
        return "ofd"
    return templates.detect_template_kind(sheets)


def parse(kind: str, data: bytes, ext: str, fx=None) -> ParseResult:
    """Разобрать файл заданного типа. ParseError – файл не подходит целиком (сообщение по-русски)."""
    if kind == "bank_statement":
        return bank1c.parse_bank_statement(data)
    if kind == "ofd":
        return ofd.parse_ofd(data, ext)
    if kind in templates.KINDS:
        return templates.parse_template(kind, data, ext, fx)
    raise ParseError(f"Неизвестный тип файла: {kind}")


__all__ = ["KINDS", "KIND_NAMES", "ParseError", "ParseResult", "decode_text", "detect_kind", "parse"]
