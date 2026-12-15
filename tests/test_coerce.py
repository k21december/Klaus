"""Boolean coercion used by safety gates."""

from klaus.core.coerce import coerce_bool


def test_string_false_is_false() -> None:
    assert coerce_bool("false") is False
    assert coerce_bool("False") is False
    assert coerce_bool("no") is False
    assert coerce_bool(False) is False


def test_string_true_is_true() -> None:
    assert coerce_bool("true") is True
    assert coerce_bool("yes") is True
    assert coerce_bool(True) is True
    assert coerce_bool(None, default=True) is True
