"""Fixture MCP server for the eval suite: unit conversion and an office-code table.

STATUS: functional

Deterministic and offline. The office codes are made up, so a model can only
answer those tasks by calling this server through Klaus's MCP client.

    python evals/fixtures/mcp_server.py      # speaks MCP over stdio
"""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("klaus-fixture", log_level="WARNING")

# unit -> (dimension, factor to the base unit of that dimension)
_UNITS: dict[str, tuple[str, float]] = {
    "km": ("length", 1000.0), "m": ("length", 1.0), "mi": ("length", 1609.344),
    "ft": ("length", 0.3048), "kg": ("mass", 1.0), "lb": ("mass", 0.45359237),
}
_ALIASES = {
    "kilometer": "km", "kilometers": "km", "kilometre": "km", "kilometres": "km",
    "meter": "m", "meters": "m", "metre": "m", "metres": "m",
    "mile": "mi", "miles": "mi", "foot": "ft", "feet": "ft",
    "kilogram": "kg", "kilograms": "kg", "kgs": "kg",
    "pound": "lb", "pounds": "lb", "lbs": "lb",
}
OFFICE_CODES = {"boston": "BOS-7Q", "lisbon": "LIS-2K", "osaka": "OSA-9X", "nairobi": "NBO-4M"}


def _unit(name: str) -> str:
    key = name.strip().lower()
    key = _ALIASES.get(key, key)
    if key not in _UNITS:
        raise ValueError(f"Unknown unit {name!r}. Known: {', '.join(sorted(_UNITS))}.")
    return key


@mcp.tool()
def convert_units(value: float, from_unit: str, to_unit: str) -> str:
    """Convert a length (km, m, mi, ft) or mass (kg, lb) between units."""
    src, dst = _unit(from_unit), _unit(to_unit)
    if _UNITS[src][0] != _UNITS[dst][0]:
        raise ValueError(f"Cannot convert {_UNITS[src][0]} to {_UNITS[dst][0]}.")
    result = value * _UNITS[src][1] / _UNITS[dst][1]
    return f"{value:g} {src} = {result:.4f} {dst}"


@mcp.tool()
def office_code(city: str) -> str:
    """Look up the internal office code for a city in the company office table."""
    code = OFFICE_CODES.get(city.strip().lower())
    if code is None:
        raise ValueError(f"No office in {city!r}. Offices: {', '.join(sorted(OFFICE_CODES))}.")
    return f"Office code for {city.strip().title()}: {code}"


if __name__ == "__main__":
    mcp.run()
