"""JSON Schema helpers for worker arguments.

STATUS: functional

Workers declare one schema per action (``Worker.schemas()``). The agent calls
:func:`check_args` after the policy gate and before ``worker.run()``. A bad
call never reaches the worker; the planner gets back which field was wrong
and what was expected, so the model can fix the call on the next round.
"""

from __future__ import annotations

from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, best_match

# The permissive default for workers that declare nothing: any object.
ANY_ARGS: dict[str, Any] = {"type": "object"}
NO_ARGS: dict[str, Any] = {"type": "object", "properties": {}, "additionalProperties": False}
STR: dict[str, Any] = {"type": "string"}
BOOL: dict[str, Any] = {"type": "boolean"}


def args(required: tuple[str, ...] = (), **properties: dict[str, Any]) -> dict[str, Any]:
    """A closed object schema: only these properties, ``required`` must be present."""
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = list(required)
    return schema


def check_schema(schema: Any) -> None:
    """Raise ``SchemaError`` if ``schema`` is not a valid JSON Schema object."""
    if not isinstance(schema, dict):
        raise SchemaError(f"schema must be an object, got {type(schema).__name__}")
    Draft202012Validator.check_schema(schema)


def check_args(schema: dict[str, Any], kwargs: dict[str, Any]) -> dict[str, str] | None:
    """Return ``None`` when ``kwargs`` is valid, else ``{field, expected, message}``.

    Only the most relevant error is reported (``best_match``): one clear fix
    per round is easier for a model to act on than a list.
    """
    error = best_match(Draft202012Validator(schema).iter_errors(kwargs))
    if error is None:
        return None
    field = ".".join(str(part) for part in error.absolute_path)
    properties = error.schema.get("properties", {}) if isinstance(error.schema, dict) else {}
    if error.validator == "required":
        missing = [p for p in error.validator_value if p not in (error.instance or {})]
        name = missing[0] if missing else ""
        field = f"{field}.{name}" if field else name
        expected = f"required field ({_type_of(properties.get(name))})"
    elif error.validator == "additionalProperties":
        extra = sorted(set(error.instance or {}) - set(properties))
        field = ", ".join(extra)
        allowed = ", ".join(sorted(properties)) or "no arguments"
        expected = f"no such field; allowed: {allowed}"
    elif error.validator == "type":
        expected = f"type {error.validator_value}"
    else:
        expected = f"{error.validator} {error.validator_value!r}"
    return {"field": field or "(arguments)", "expected": expected, "message": error.message}


def _type_of(schema: Any) -> str:
    if isinstance(schema, dict) and "type" in schema:
        return f"type {schema['type']}"
    return "any type"
