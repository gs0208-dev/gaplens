"""Estimated cost of the model calls an eval run made.

Prices are list prices for the Claude API, in USD per million tokens, checked on the date below
against Anthropic's published pricing. Update both when a price or the model changes.
"""

PRICES_CHECKED = "2026-11-03"
PRICES_PER_MILLION: dict[str, tuple[float, float]] = {
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-haiku-5-5": (0.10, 0.50),
}


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float | None:
    """None for a model that is not in the table, so an unknown model never fails a run."""
    prices = PRICES_PER_MILLION.get(model)
    if prices is None:
        return None
    input_price, output_price = prices
    return (input_tokens * input_price + output_tokens * output_price) / 1_000_000
