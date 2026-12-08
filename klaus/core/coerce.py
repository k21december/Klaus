"""Small argument coercions shared by workers.

STATUS: functional

Language models sometimes pass JSON booleans and sometimes the strings
``"true"`` / ``"false"``. ``bool("false")`` is ``True`` in Python, which
would trip safety gates, so workers should use :func:`coerce_bool`.
"""

from __future__ import annotations


def coerce_bool(value: object, default: bool = False) -> bool:
    """Interpret common boolean spellings.

    Args:
        value: A bool, number, string, or ``None``.
        default: Value used when ``value`` is ``None``.

    Returns:
        The interpreted boolean. Unrecognized strings return ``False``.
    """
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "on"}:
        return True
    if text in {"0", "false", "no", "n", "off", ""}:
        return False
    return False
