"""フィルター式（filterExpression）の解析と評価（README の「フィルター式」）。

Performance Equation のうち、取得対象の PI Point 自身の値を比べる真偽の式だけに対応する。
対応外の構文は FakeNotSupportedError、構文の誤りは FilterSyntaxError を送出する。
"""

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum
from typing import assert_never

from OSIsoft.AF.Asset import AFEnumerationValue

from afsdk_fake.exceptions import FakeNotSupportedError
from afsdk_fake.model import FakeEvent


class FilterSyntaxError(Exception):
    """フィルター式の構文の誤り（疑似 AF SDK の内部の例外。PIException に変換して送出する）。"""


@dataclass(frozen=True)
class Number:
    value: int | float


@dataclass(frozen=True)
class Text:
    value: str


@dataclass(frozen=True)
class PointValue:
    """取得対象の PI Point の値（'タグ名'）。"""


class Operator(Enum):
    NEGATE = "-u"
    NOT = "not"
    MULTIPLY = "*"
    DIVIDE = "/"
    ADD = "+"
    SUBTRACT = "-"
    LESS = "<"
    LESS_EQUAL = "<="
    EQUAL = "="
    NOT_EQUAL = "<>"
    GREATER_EQUAL = ">="
    GREATER = ">"
    AND = "and"
    OR = "or"


@dataclass(frozen=True)
class Unary:
    operator: Operator
    operand: "Expression"


@dataclass(frozen=True)
class Binary:
    operator: Operator
    left: "Expression"
    right: "Expression"


Expression = Number | Text | PointValue | Unary | Binary


class _Error(Enum):
    """評価できない値（エラー値）。"""

    VALUE = "error"


_Value = int | float | str | _Error

_TOKEN = re.compile(
    r"""\s*(?:
    (?P<number>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
    |(?P<tag>'(?:[^']|'')*')
    |(?P<text>"(?:[^"]|"")*")
    |(?P<operator><=|>=|<>|[<>=+\-*/()])
    |(?P<word>[A-Za-z_][A-Za-z0-9_]*)
    |(?P<unsupported>[\^,.\[\]])
    )""",
    re.VERBOSE,
)

_RELATIONAL = {
    "<": Operator.LESS,
    "<=": Operator.LESS_EQUAL,
    "=": Operator.EQUAL,
    "<>": Operator.NOT_EQUAL,
    ">=": Operator.GREATER_EQUAL,
    ">": Operator.GREATER,
}

_UNSUPPORTED_WORDS = frozenset({"mod", "in", "if", "then", "else"})


@dataclass(frozen=True)
class _Token:
    kind: str
    text: str


def parse(expression: str, point_name: str) -> Expression:
    """フィルター式を解析する。タグ名は取得対象の PI Point の名前に限る。"""
    parser = _Parser(_tokenize(expression), point_name)
    result = parser.expression()
    if not parser.at_end():
        raise FilterSyntaxError(f"unexpected token in filter expression: {expression!r}")
    return result


def passes(condition: Expression, event: FakeEvent) -> bool:
    """値がフィルターを通るか（式の結果が 0 以外の有限数値なら通る）。"""
    result = _evaluate(condition, event)
    return isinstance(result, int | float) and math.isfinite(result) and result != 0


def apply(
    events: Iterable[FakeEvent], expression: str | None, point_name: str, include_filtered: bool
) -> list[FakeEvent]:
    """フィルターを適用する。include_filtered なら連続して除いた値の先頭を Filtered にする。"""
    if expression is None or not expression.strip():
        return list(events)
    condition = parse(expression, point_name)
    result: list[FakeEvent] = []
    previous_filtered = False
    for event in events:
        if passes(condition, event):
            result.append(event)
            previous_filtered = False
            continue
        if include_filtered and not previous_filtered:
            result.append(FakeEvent.system_state(event.timestamp, "Filtered"))
        previous_filtered = True
    return result


def _tokenize(expression: str) -> list[_Token]:
    tokens: list[_Token] = []
    position = 0
    stripped_end = len(expression.rstrip())
    while position < stripped_end:
        match = _TOKEN.match(expression, position)
        if match is None or match.lastgroup is None:
            raise FilterSyntaxError(f"invalid character in filter expression: {expression!r}")
        kind, text = match.lastgroup, match.group(match.lastgroup)
        if kind == "unsupported":
            raise FakeNotSupportedError(f"operator not supported in filter expression: {text!r}")
        if kind == "word":
            lowered = text.lower()
            if lowered in _UNSUPPORTED_WORDS or lowered not in {"and", "or", "not"}:
                raise FakeNotSupportedError(f"not supported in filter expression: {text!r}")
            text = lowered
        tokens.append(_Token(kind, text))
        position = match.end()
    return tokens


class _Parser:
    """再帰下降の構文解析（優先順位: Or < And < 関係 < 加減 < 乗除 < 単項）。"""

    def __init__(self, tokens: list[_Token], point_name: str) -> None:
        self._tokens = tokens
        self._index = 0
        self._point_name = point_name

    def at_end(self) -> bool:
        return self._index >= len(self._tokens)

    def expression(self) -> Expression:
        return self._binary_level(0)

    _LEVELS: tuple[dict[str, Operator], ...] = (
        {"or": Operator.OR},
        {"and": Operator.AND},
        _RELATIONAL,
        {"+": Operator.ADD, "-": Operator.SUBTRACT},
        {"*": Operator.MULTIPLY, "/": Operator.DIVIDE},
    )

    def _binary_level(self, level: int) -> Expression:
        if level == len(self._LEVELS):
            return self._unary()
        operators = self._LEVELS[level]
        left = self._binary_level(level + 1)
        while not self.at_end() and self._peek().text in operators:
            operator = operators[self._next().text]
            left = Binary(operator, left, self._binary_level(level + 1))
        return left

    def _unary(self) -> Expression:
        if not self.at_end() and self._peek().text in ("-", "not"):
            operator = Operator.NEGATE if self._next().text == "-" else Operator.NOT
            return Unary(operator, self._unary())
        return self._primary()

    def _primary(self) -> Expression:
        if self.at_end():
            raise FilterSyntaxError("unexpected end of filter expression")
        token = self._next()
        if token.kind == "number":
            number = float(token.text)
            is_integer = number.is_integer() and re.fullmatch(r"\d+", token.text)
            return Number(int(token.text) if is_integer else number)
        if token.kind == "text":
            return Text(token.text[1:-1].replace('""', '"'))
        if token.kind == "tag":
            name = token.text[1:-1].replace("''", "'")
            if name.lower() != self._point_name.lower():
                raise FakeNotSupportedError(
                    f"only the queried PI Point can be referenced in a filter: {name!r}"
                )
            return PointValue()
        if token.text == "(":
            inner = self.expression()
            if self.at_end() or self._next().text != ")":
                raise FilterSyntaxError("missing ')' in filter expression")
            return inner
        raise FilterSyntaxError(f"unexpected token in filter expression: {token.text!r}")

    def _peek(self) -> _Token:
        return self._tokens[self._index]

    def _next(self) -> _Token:
        token = self._tokens[self._index]
        self._index += 1
        return token


def _evaluate(expression: Expression, event: FakeEvent) -> _Value:
    match expression:
        case Number(value):
            return value
        case Text(value):
            return value
        case PointValue():
            return _event_value(event)
        case Unary(operator, operand):
            return _unary(operator, _evaluate(operand, event))
        case Binary(operator, left, right):
            return _binary(operator, _evaluate(left, event), _evaluate(right, event))
    assert_never(expression)


def _event_value(event: FakeEvent) -> _Value:
    value = event.value
    if isinstance(value, AFEnumerationValue):
        return value.Name
    if not event.is_good:
        return _Error.VALUE
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, float) and not math.isfinite(value):
        return _Error.VALUE
    return value


def _unary(operator: Operator, operand: _Value) -> _Value:
    if not isinstance(operand, int | float) or not math.isfinite(operand):
        return _Error.VALUE
    if operator is Operator.NEGATE:
        return -operand
    return 1 if operand == 0 else 0


def _binary(operator: Operator, left: _Value, right: _Value) -> _Value:
    if operator in _RELATIONAL.values():
        return _compare(operator, left, right)
    if (
        not isinstance(left, int | float)
        or not isinstance(right, int | float)
        or not math.isfinite(left)
        or not math.isfinite(right)
    ):
        return _Error.VALUE
    if operator is Operator.AND or operator is Operator.OR:
        if isinstance(left, int) and isinstance(right, int):
            return left & right if operator is Operator.AND else left | right
        truth = (
            (left != 0 and right != 0) if operator is Operator.AND else (left != 0 or right != 0)
        )
        return int(truth)
    try:
        if operator is Operator.ADD:
            result: int | float = left + right
        elif operator is Operator.SUBTRACT:
            result = left - right
        elif operator is Operator.MULTIPLY:
            result = left * right
        else:
            if right == 0:
                return _Error.VALUE
            result = left / right
    except OverflowError:
        return _Error.VALUE
    if isinstance(result, float) and not math.isfinite(result):
        return _Error.VALUE
    return result


def _compare(operator: Operator, left: _Value, right: _Value) -> int:
    """関係演算子。数値どうし・文字列どうしを比べ、型が異なれば偽（0）。"""
    if (
        isinstance(left, int | float)
        and isinstance(right, int | float)
        and math.isfinite(left)
        and math.isfinite(right)
    ):
        return int(_ordered(operator, float(left), float(right)))
    if isinstance(left, str) and isinstance(right, str):
        return int(_ordered(operator, left.lower(), right.lower()))
    return 0


def _ordered[T: (float, str)](operator: Operator, a: T, b: T) -> bool:
    if operator is Operator.LESS:
        return a < b
    if operator is Operator.LESS_EQUAL:
        return a <= b
    if operator is Operator.EQUAL:
        return a == b
    if operator is Operator.NOT_EQUAL:
        return a != b
    if operator is Operator.GREATER_EQUAL:
        return a >= b
    return a > b
