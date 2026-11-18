"""Безопасный вычислитель выражений для правил рекомендаций.

Выражение разбирается модулем ast и проверяется по белому списку узлов: числа, строки, True/False/None, имена, атрибуты
(только публичные, цепочки вида season.trough_in_days), арифметика, сравнения, and / or / not, условное выражение
«a if c else b», списки, индекс по константе и вызов функций из белого списка. Всё остальное (лямбды, генераторы,
f-строки, имена и атрибуты с «_», импорты, присваивания, вызовы методов) отвергается до выполнения: eval и exec не используются.

Отсутствующий факт даёт None. Сравнение с None – ложь (правило просто не сработает), арифметика с None поднимает Unavailable.
"""

from __future__ import annotations

import ast
import calendar
import operator
from collections.abc import Mapping
from datetime import date, timedelta
from typing import Any

MAX_LEN = 600
MAX_NODES = 250


class UnsafeExpression(ValueError):
    """Выражение содержит запрещённую конструкцию."""


class Unavailable(ArithmeticError):
    """В выражении нужен факт, которого нет (None), – правило неприменимо."""


class Ns:
    """Вложенное пространство имён над плоским словарём фактов с точечными ключами: Ns({'a.b': 1}).a.b == 1."""

    __slots__ = ("_d", "_p")

    def __init__(self, flat: Mapping[str, Any], prefix: str = ""):
        object.__setattr__(self, "_d", flat)
        object.__setattr__(self, "_p", prefix)

    def __getattr__(self, name: str) -> Any:
        key = self._p + name
        if key in self._d:
            return self._d[key]
        pref = key + "."
        if any(k.startswith(pref) for k in self._d):
            return Ns(self._d, pref)
        return None


def month_date(month: int, today: date | None = None) -> date:
    """Ближайшее 1-е число указанного месяца (если оно сегодня или позже)."""
    today = today or date.today()
    y = today.year if date(today.year, int(month), 1) >= today.replace(day=1) else today.year + 1
    return date(y, int(month), 1)


def _days(n: float, today: date | None = None) -> date:
    return (today or date.today()) + timedelta(days=int(n))


def _month_end(today: date | None = None) -> date:
    t = today or date.today()
    return date(t.year, t.month, calendar.monthrange(t.year, t.month)[1])


def _between(x, lo, hi):
    return x is not None and lo <= x <= hi


def _coalesce(*a):
    for x in a:
        if x is not None:
            return x
    return None


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def _add_days(d, n):
    if d is None or n is None:
        return None
    return d + timedelta(days=int(n))


def _days_until(d, today: date | None = None):
    if d is None:
        return None
    return (d - (today or date.today())).days


FUNCS: dict[str, Any] = {"min": min, "max": max, "abs": abs, "round": round, "len": len, "int": int, "float": float, "sum": sum,
                         "between": _between, "coalesce": _coalesce, "clamp": _clamp}

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
_CMP = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt,
        ast.GtE: operator.ge, ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}


def _check(tree: ast.AST) -> None:
    n = 0
    for node in ast.walk(tree):
        n += 1
        if n > MAX_NODES:
            raise UnsafeExpression("слишком длинное выражение")
        if isinstance(node, (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.BinOp, ast.UnaryOp, ast.Not, ast.USub, ast.UAdd,
                             ast.Compare, ast.IfExp, ast.Load, ast.List, ast.Tuple, ast.Constant)):
            if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float, str, bool, type(None))):
                raise UnsafeExpression("недопустимая константа")
            continue
        if isinstance(node, tuple(_BIN)) or isinstance(node, tuple(_CMP)):
            continue
        if isinstance(node, ast.Name):
            if node.id.startswith("_"):
                raise UnsafeExpression(f"имя {node.id!r} недопустимо")
            continue
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                raise UnsafeExpression(f"атрибут {node.attr!r} недопустим")
            continue
        if isinstance(node, ast.Subscript):
            if not isinstance(node.slice, ast.Constant) or not isinstance(node.slice.value, int):
                raise UnsafeExpression("индекс допустим только целой константой")
            continue
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.keywords:
                raise UnsafeExpression("допустим только вызов функции из белого списка с позиционными аргументами")
            continue
        raise UnsafeExpression(f"конструкция {type(node).__name__} недопустима")


def compile_expr(src: str) -> ast.Expression:
    if not isinstance(src, str) or not src.strip():
        raise UnsafeExpression("пустое выражение")
    if len(src) > MAX_LEN:
        raise UnsafeExpression("слишком длинное выражение")
    try:
        tree = ast.parse(src.strip(), mode="eval")
    except SyntaxError as e:
        raise UnsafeExpression(f"синтаксическая ошибка: {e.msg}") from None
    _check(tree)
    return tree


def _ev(node: ast.AST, env: Mapping[str, Any], funcs: Mapping[str, Any]) -> Any:
    if isinstance(node, ast.Expression):
        return _ev(node.body, env, funcs)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return env.get(node.id)
    if isinstance(node, ast.Attribute):
        base = _ev(node.value, env, funcs)
        if isinstance(base, Ns):
            return getattr(base, node.attr)
        if base is None:
            return None
        raise UnsafeExpression("атрибуты допустимы только у фактов")
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            v: Any = True
            for x in node.values:
                v = _ev(x, env, funcs)
                if not v:
                    return v
            return v
        v = False
        for x in node.values:
            v = _ev(x, env, funcs)
            if v:
                return v
        return v
    if isinstance(node, ast.UnaryOp):
        v = _ev(node.operand, env, funcs)
        if isinstance(node.op, ast.Not):
            return not v
        if v is None:
            raise Unavailable("нет данных")
        return -v if isinstance(node.op, ast.USub) else +v
    if isinstance(node, ast.BinOp):
        a, b = _ev(node.left, env, funcs), _ev(node.right, env, funcs)
        if a is None or b is None:
            raise Unavailable("нет данных")
        if isinstance(node.op, ast.Pow) and (not isinstance(b, (int, float)) or abs(b) > 10):
            raise UnsafeExpression("степень вне допустимого диапазона")
        if isinstance(node.op, ast.Mult) and (isinstance(a, (str, list, tuple)) or isinstance(b, (str, list, tuple))):
            raise UnsafeExpression("повтор последовательностей запрещён")
        try:
            if isinstance(a, date) and isinstance(b, date) and isinstance(node.op, ast.Sub):
                return (a - b).days
            return _BIN[type(node.op)](a, b)
        except ZeroDivisionError:
            raise Unavailable("деление на ноль") from None
        except TypeError as e:
            raise Unavailable(str(e)) from None
    if isinstance(node, ast.Compare):
        left = _ev(node.left, env, funcs)
        for op, comp in zip(node.ops, node.comparators, strict=True):
            right = _ev(comp, env, funcs)
            if isinstance(op, (ast.In, ast.NotIn)):
                if right is None:
                    return False
            elif (left is None or right is None) and not isinstance(op, (ast.Eq, ast.NotEq)):
                return False
            try:
                ok = _CMP[type(op)](left, right)
            except TypeError:
                return False
            if not ok:
                return False
            left = right
        return True
    if isinstance(node, ast.IfExp):
        return _ev(node.body if _ev(node.test, env, funcs) else node.orelse, env, funcs)
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_ev(x, env, funcs) for x in node.elts]
    if isinstance(node, ast.Subscript):
        v = _ev(node.value, env, funcs)
        if v is None:
            return None
        if not isinstance(v, (list, tuple)):
            raise UnsafeExpression("индекс допустим только у списка")
        i = node.slice.value
        return v[i] if -len(v) <= i < len(v) else None
    if isinstance(node, ast.Call):
        name = node.func.id
        fn = funcs.get(name)
        if fn is None:
            raise UnsafeExpression(f"функция {name!r} не входит в белый список")
        args = [_ev(a, env, funcs) for a in node.args]
        if name in ("min", "max", "sum"):
            flat = args[0] if len(args) == 1 and isinstance(args[0], list) else args
            if any(a is None for a in flat):
                raise Unavailable("нет данных")
            if name == "sum":
                return fn(flat)
            return fn(flat)
        if name in ("abs", "round", "int", "float", "clamp") and any(a is None for a in args):
            raise Unavailable("нет данных")
        return fn(*args)
    raise UnsafeExpression(f"конструкция {type(node).__name__} недопустима")


def evaluate(src: str, env: Mapping[str, Any], today: date | None = None) -> Any:
    """Вычислить выражение в окружении env (имена -> значения, Ns для фактов). today – «сегодня» для функций дат."""
    tree = compile_expr(src)
    funcs = dict(FUNCS)
    funcs.update({"days": lambda n: _days(n, today), "month_date": lambda m: month_date(m, today),
                  "month_end": lambda: _month_end(today), "add_days": _add_days, "days_until": lambda d: _days_until(d, today)})
    return _ev(tree, env, funcs)
