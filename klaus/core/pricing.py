"""One price table for every model call Klaus pays for.

STATUS: functional

USD per 1M tokens, standard (non-batch, uncached) rates.
Source: https://developers.openai.com/api/docs/pricing (redirect target of
platform.openai.com/docs/pricing), checked 2026-12-13.
Update this table and the date together when prices change.
"""

from __future__ import annotations

PRICES_PER_M: dict[str, tuple[float, float, float]] = {
    # model: (input, cached input, output)
    "gpt-4o-mini": (0.15, 0.075, 0.60),
    "gpt-4o": (2.50, 1.25, 10.00),
    "gpt-4.1-mini": (0.40, 0.10, 1.60),
    # Embeddings bill input only (memory, phase 5).
    "text-embedding-3-small": (0.02, 0.02, 0.0),
}


def _base(model: str) -> str:
    # Dated snapshots ("gpt-4o-mini-2024-07-18") share the base model's price.
    for name in sorted(PRICES_PER_M, key=len, reverse=True):
        if model == name or model.startswith(name + "-"):
            return name
    raise KeyError(f"No price for model {model!r}. Add it to klaus/core/pricing.py.")


def cost_usd(model: str, tokens_in: int, tokens_out: int, cached_in: int = 0) -> float:
    """Dollar cost of one call. Unknown models raise instead of costing $0.

    ``tokens_in`` is the full prompt count; ``cached_in`` of those (OpenAI's
    automatic prompt cache) are billed at the cached rate.
    """
    price_in, price_cached, price_out = PRICES_PER_M[_base(model)]
    cached_in = min(cached_in, tokens_in)
    return (
        (tokens_in - cached_in) * price_in + cached_in * price_cached + tokens_out * price_out
    ) / 1_000_000
