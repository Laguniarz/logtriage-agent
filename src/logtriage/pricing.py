"""Model prices and per-request cost.

Prices are USD per million tokens, from the Anthropic price list as of 2026-12.
Thinking tokens are billed as output tokens, and usage.output_tokens already includes them.
Only models this project actually uses are listed; an unknown model gives cost None
instead of a wrong number.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelPrice:
    input_per_mtok: float
    output_per_mtok: float

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (
            input_tokens * self.input_per_mtok + output_tokens * self.output_per_mtok
        ) / 1_000_000


PRICES: dict[str, ModelPrice] = {
    "claude-opus-5-5": ModelPrice(4.00, 20.00),
    "claude-haiku-5-5": ModelPrice(0.10, 0.50),
}
PRICES_AS_OF = "2026-12"


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float | None:
    """Cost in USD, or None when the model is not in the price list."""
    price = PRICES.get(model)
    return price.cost(input_tokens, output_tokens) if price else None
