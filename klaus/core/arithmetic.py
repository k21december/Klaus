"""Restricted arithmetic used by the utility worker and the demo planner.

STATUS: functional

Only numeric literals, parentheses, unary minus, and the operators
``+ - * / **`` are accepted. Names, calls, and attributes are rejected.
"""

from __future__ import annotations

import ast
import math
import operator
from typing import Any

_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
}
_UNARY = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


class ArithmeticError(ValueError):
    """The expression is empty, unsafe, or not valid arithmetic."""


def evaluate(expression: str) -> int | float:
    """Evaluate a restricted arithmetic expression.

    Args:
        expression: A string such as ``"(12 + 8) / 4"``.

    Returns:
        The numeric result.

    Raises:
        ArithmeticError: If the expression is unsafe or invalid.
    """
    stripped = expression.strip()
    if not stripped:
        raise ArithmeticError("Expression is empty.")
    if len(stripped) > 100:
        raise ArithmeticError("Expression is too long.")
    try:
        tree = ast.parse(stripped, mode="eval")
    except SyntaxError as exc:
        raise ArithmeticError("Not a valid arithmetic expression.") from exc
    value = _eval(tree)
    _check_magnitude(value)
    if isinstance(value, float) and not math.isfinite(value):
        raise ArithmeticError("Result is not a finite number.")
    return value


def format_result(expression: str) -> str:
    """Return ``"<expression> = <value>"`` for a safe expression."""
    value = evaluate(expression)
    if isinstance(value, float) and value.is_integer():
        rendered: int | float = int(value)
    else:
        rendered = value
    if isinstance(rendered, float):
        text = f"{rendered:.10g}"
    else:
        text = str(rendered)
    return f"{expression.strip()} = {text}"


def _eval(node: ast.AST) -> int | float:
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ArithmeticError("Only numeric literals are allowed.")
        return node.value
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
        left = _eval(node.left)
        right = _eval(node.right)
        if isinstance(node.op, ast.Pow):
            if isinstance(right, float) or abs(right) > 8:
                raise ArithmeticError("Exponent is too large.")
        if isinstance(node.op, ast.Div) and right == 0:
            raise ArithmeticError("Division by zero.")
        try:
            result = _BINOPS[type(node.op)](left, right)
        except OverflowError as exc:
            raise ArithmeticError("Result is too large.") from exc
        _check_magnitude(result)
        return result
    raise ArithmeticError("Only arithmetic operators are allowed.")


def _check_magnitude(value: Any) -> None:
    if isinstance(value, bool):
        raise ArithmeticError("Only numeric literals are allowed.")
    if isinstance(value, float) and abs(value) > 1e12:
        raise ArithmeticError("Result is too large.")
    if isinstance(value, int) and value.bit_length() > 40:
        raise ArithmeticError("Result is too large.")
