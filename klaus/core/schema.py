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


# Permission scopes (phase 5). They live in the action's own JSON Schema as
# extension keywords, so they travel with the schema to remote, queue and
# MCP callers. The validator ignores unknown "x-" keywords.
SCOPE_KEY = "x-klaus-scope"
APPROVE_IF_KEY = "x-klaus-approve-if"
SCOPES = ("read", "write", "external", "money")


def scoped(schema: dict[str, Any], *scopes: str,
           approve_if: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return ``schema`` tagged with its scopes (and args that force an approval)."""
    unknown = set(scopes) - set(SCOPES)
    if unknown or not scopes:
        raise ValueError(f"scopes must be a non-empty subset of {SCOPES}, got {scopes}")
    tagged = {**schema, SCOPE_KEY: list(scopes)}
    if approve_if:
        tagged[APPROVE_IF_KEY] = dict(approve_if)
    return tagged


def scopes_of(schema: dict[str, Any] | None) -> frozenset[str]:
    """Scopes an action declared. Undeclared (MCP, old remote workers) counts
    as ``external``: we did not write it, so it is treated as reaching outside."""
    declared = (schema or {}).get(SCOPE_KEY)
    if isinstance(declared, list) and declared and set(declared) <= set(SCOPES):
        return frozenset(declared)
    return frozenset({"external"})


def with_scopes(schemas: dict[str, dict[str, Any]],
                scopes: dict[str, tuple[str, ...]]) -> dict[str, dict[str, Any]]:
    """Tag each action's schema with its scopes; every action must have one."""
    missing = set(schemas) - set(scopes)
    if missing:
        raise ValueError(f"actions without a scope: {sorted(missing)}")
    return {action: scoped(schema, *scopes[action]) for action, schema in schemas.items()}
