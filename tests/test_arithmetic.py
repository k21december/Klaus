"""Tests for restricted arithmetic."""

import pytest

from klaus.core.arithmetic import ArithmeticError, evaluate, format_result


def test_basic_operations() -> None:
    assert evaluate("17 * 23") == 391
    assert evaluate("(12 + 8) / 4") == 5
    assert format_result("17 * 23") == "17 * 23 = 391"


def test_rejects_names_and_calls() -> None:
    with pytest.raises(ArithmeticError):
        evaluate("__import__('os')")
    with pytest.raises(ArithmeticError):
        evaluate("x + 1")
    with pytest.raises(ArithmeticError):
        evaluate("2 ** 40")
