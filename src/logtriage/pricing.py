"""Cennik modeli (USD za 1 mln tokenów) i liczenie kosztu zapytania.

Źródło: cennik Anthropic, stan na 2026-12. Myślenie modelu jest liczone jako tokeny wyjścia.
"""

PRICES_PER_MTOK: dict[str, tuple[float, float]] = {
    # model: (wejście, wyjście)
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float | None:
    """Koszt w USD albo None, gdy modelu nie ma w cenniku."""
    prices = PRICES_PER_MTOK.get(model)
    if prices is None:
        return None
    price_in, price_out = prices
    return (input_tokens * price_in + output_tokens * price_out) / 1_000_000
