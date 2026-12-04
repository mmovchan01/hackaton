#!/usr/bin/env python3
"""Язык условий применимости кейса 3.

Грамматика та же, что в кейсе 1, но атрибуты только товарные:

    ТОВАР.Цена (копейки), ТОВАР.Бренд, ТОВАР.Категория, ТОВАР.Цвет,
    ТОВАР.Размер, ТОВАР.Популярность

Модуль используется эталоном и кладётся в шаблон командам: разбор выражений —
механическая часть, интересное в кейсе — ценовая логика.

Зависимости: стандартная библиотека.
"""
from __future__ import annotations

from decimal import Decimal

COMPARE_OPS = ("!=", ">=", "<=", "=", ">", "<")
ATTRIBUTES = {
    "ТОВАР.Цена",
    "ТОВАР.Бренд",
    "ТОВАР.Категория",
    "ТОВАР.Цвет",
    "ТОВАР.Размер",
    "ТОВАР.Популярность",
}


class DSLParseError(ValueError):
    def __init__(self, field: str, message: str):
        super().__init__(f"{field}: {message}")
        self.field = field
        self.message = message


def tokenize(expr: str, field: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    i, n = 0, len(expr)
    while i < n:
        ch = expr[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "'":
            end = expr.find("'", i + 1)
            if end < 0:
                raise DSLParseError(field, "незакрытая кавычка")
            tokens.append(("str", expr[i + 1 : end]))
            i = end + 1
            continue
        if ch in "()[],":
            tokens.append((ch, ch))
            i += 1
            continue
        if ch.isdigit():
            j = i
            while j < n and expr[j].isdigit():
                j += 1
            tokens.append(("num", expr[i:j]))
            i = j
            continue
        op = next((o for o in COMPARE_OPS if expr.startswith(o, i)), None)
        if op:
            tokens.append(("op", op))
            i += len(op)
            continue
        if ch.isalpha() or ch == "_":
            j = i
            while j < n and (expr[j].isalnum() or expr[j] in "_."):
                j += 1
            tokens.append(("word", expr[i:j]))
            i = j
            continue
        raise DSLParseError(field, f"неожиданный символ {ch!r}")
    return tokens


class Parser:
    def __init__(self, tokens, field: str):
        self.tokens = tokens
        self.field = field
        self.pos = 0

    def peek(self):
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def take(self):
        if self.pos >= len(self.tokens):
            raise DSLParseError(self.field, "неожиданный конец выражения")
        token = self.tokens[self.pos]
        self.pos += 1
        return token

    def is_keyword(self, word: str) -> bool:
        token = self.peek()
        return token is not None and token[0] == "word" and token[1].lower() == word

    def parse(self):
        node = self.parse_or()
        if self.peek() is not None:
            raise DSLParseError(self.field, f"лишний токен {self.peek()[1]!r}")
        return node

    def parse_or(self):
        node = self.parse_and()
        while self.is_keyword("или") or self.is_keyword("or"):
            self.take()
            node = ("or", node, self.parse_and())
        return node

    def parse_and(self):
        node = self.parse_not()
        while self.is_keyword("и") or self.is_keyword("and"):
            self.take()
            node = ("and", node, self.parse_not())
        return node

    def parse_not(self):
        if self.is_keyword("не") or self.is_keyword("not"):
            self.take()
            return ("not", self.parse_not())
        return self.parse_atom()

    def parse_atom(self):
        if self.peek() == ("(", "("):
            self.take()
            node = self.parse_or()
            if self.take() != (")", ")"):
                raise DSLParseError(self.field, "ожидалась закрывающая скобка")
            return node
        return self.parse_comparison()

    def parse_comparison(self):
        kind, first = self.take()
        if kind != "word":
            raise DSLParseError(self.field, f"ожидался атрибут, получено {first!r}")
        if first not in ATTRIBUTES:
            raise DSLParseError(self.field, f"неизвестный атрибут {first!r}")
        token = self.peek()
        if token is None:
            raise DSLParseError(self.field, "ожидался оператор сравнения")
        if token[0] == "word" and token[1].lower() == "in":
            self.take()
            return ("in", first, self.parse_list(), False)
        if token[0] == "word" and token[1].lower() == "not":
            self.take()
            if not self.is_keyword("in"):
                raise DSLParseError(self.field, "после not ожидался in")
            self.take()
            return ("in", first, self.parse_list(), True)
        if token[0] != "op":
            raise DSLParseError(self.field, f"ожидался оператор, получено {token[1]!r}")
        self.take()
        return ("cmp", first, token[1], self.parse_value())

    def parse_list(self):
        if self.take() != ("[", "["):
            raise DSLParseError(self.field, "ожидалась открывающая квадратная скобка")
        values = [self.parse_value()]
        while self.peek() == (",", ","):
            self.take()
            values.append(self.parse_value())
        if self.take() != ("]", "]"):
            raise DSLParseError(self.field, "ожидалась закрывающая квадратная скобка")
        return values

    def parse_value(self):
        kind, raw = self.take()
        if kind == "str":
            return raw
        if kind == "num":
            return Decimal(raw)
        raise DSLParseError(self.field, f"ожидалось значение, получено {raw!r}")


def parse(expr: str, field: str = "condition"):
    """Разобрать выражение. Пустое выражение — общие бонусы (None)."""
    if expr is None or not str(expr).strip():
        return None
    return Parser(tokenize(expr, field), field).parse()


def compare(left, op: str, right) -> bool:
    if isinstance(left, str) and isinstance(right, str):
        a, b = left, right
    elif (isinstance(left, (int, Decimal)) and not isinstance(left, bool)
          and isinstance(right, (int, Decimal)) and not isinstance(right, bool)):
        a, b = Decimal(left), Decimal(right)
    else:
        return False
    return {
        "=": a == b,
        "!=": a != b,
        ">": a > b,
        "<": a < b,
        ">=": a >= b,
        "<=": a <= b,
    }[op]


def evaluate(node, ctx: dict) -> bool:
    """Вычислить выражение на одном контексте (словарь атрибут → значение)."""
    kind = node[0]
    if kind == "and":
        return evaluate(node[1], ctx) and evaluate(node[2], ctx)
    if kind == "or":
        return evaluate(node[1], ctx) or evaluate(node[2], ctx)
    if kind == "not":
        return not evaluate(node[1], ctx)
    attribute = node[1]
    if attribute not in ctx:
        raise DSLParseError("condition", f"неизвестный атрибут {attribute}")
    left = ctx[attribute]
    if left is None:
        return False  # сравнение с null всегда ложно, включая "!="
    if kind == "in":
        values, negated = node[2], node[3]
        found = any(compare(left, "=", value) for value in values)
        return not found if negated else found
    return compare(left, node[2], node[3])


def attributes(node) -> set[str]:
    """Все атрибуты, которые упоминает выражение."""
    if node is None:
        return set()
    if node[0] in ("and", "or"):
        return attributes(node[1]) | attributes(node[2])
    if node[0] == "not":
        return attributes(node[1])
    return {node[1]}


def vectorize(node, columns: dict):
    """Вычислить выражение сразу по всему каталогу.

    ``columns`` — словарь «атрибут → массив numpy». Возвращает массив bool.
    Реализация живёт в эталоне; модуль не требует numpy, пока эта функция
    не вызвана.
    """
    import numpy as np

    if node is None:
        return None
    kind = node[0]
    if kind == "and":
        return vectorize(node[1], columns) & vectorize(node[2], columns)
    if kind == "or":
        return vectorize(node[1], columns) | vectorize(node[2], columns)
    if kind == "not":
        return ~vectorize(node[1], columns)
    attribute = node[1]
    if attribute not in columns:
        raise DSLParseError("condition", f"неизвестный атрибут {attribute}")
    column = columns[attribute]
    if kind == "in":
        values, negated = node[2], node[3]
        mask = np.zeros(len(column), dtype=bool)
        for value in values:
            mask |= _cmp_mask(column, "=", value)
        return ~mask if negated else mask
    return _cmp_mask(column, node[2], node[3])


def _cmp_mask(column, op: str, value):
    import numpy as np

    target = int(value) if isinstance(value, Decimal) else value
    if isinstance(target, int):
        result = {
            "=": column == target,
            "!=": column != target,
            ">": column > target,
            "<": column < target,
            ">=": column >= target,
            "<=": column <= target,
        }[op]
        return np.asarray(result, dtype=bool)
    if not isinstance(target, str):
        return np.zeros(len(column), dtype=bool)
    result = {
        "=": column == target,
        "!=": column != target,
        ">": column > target,
        "<": column < target,
        ">=": column >= target,
        "<=": column <= target,
    }[op]
    return np.asarray(result, dtype=bool)
