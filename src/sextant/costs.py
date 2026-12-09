"""What a scan costs: the tokens of every model response, priced by the model that answered.

Prices in USD per million tokens, from the claude-api skill (its model table, cached on
2026-11-03). Check them again when a model or a price changes. Writing to the prompt cache
(5 minutes) costs 1.25 x the input price. With `fallbacks`, a response may come from another
model, so each response is priced by `response.model`, not by the configured one. A model that
is not in the table gives an unknown cost (None), never a guess.
"""

from dataclasses import dataclass, field
from typing import Any

PRICES_CHECKED = "2026-11-03"
CACHE_WRITE_FACTOR = 1.25
# model: (input, output, cache read), USD per 1M tokens.
PRICES: dict[str, tuple[float, float, float]] = {
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-sonnet-5": (2.00, 10.00, 0.20),
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-opus-5": (5.00, 25.00, 0.50),
    "claude-opus-4-8": (5.00, 25.00, 0.50),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}
MILLION = 1_000_000


@dataclass
class ScanUsage:
    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float | None = 0.0
    models: list[str] = field(default_factory=list)

    def add(self, response: Any) -> None:
        """Count one model response (anything with .model and .usage, as the SDK returns)."""
        self.requests += 1
        usage = getattr(response, "usage", None)
        if usage is None:
            return
        tokens = (
            getattr(usage, "input_tokens", 0) or 0,
            getattr(usage, "output_tokens", 0) or 0,
            getattr(usage, "cache_creation_input_tokens", 0) or 0,
            getattr(usage, "cache_read_input_tokens", 0) or 0,
        )
        inp, out, write, read = tokens
        self.input_tokens += inp
        self.output_tokens += out
        self.cache_write_tokens += write
        self.cache_read_tokens += read
        model = str(getattr(response, "model", "") or "desconocido")
        if model not in self.models:
            self.models.append(model)
        price = PRICES.get(model)
        if price is None or self.cost_usd is None:
            self.cost_usd = None  # one unpriced response makes the total unknown
            return
        p_in, p_out, p_read = price
        self.cost_usd += (
            inp * p_in + out * p_out + write * p_in * CACHE_WRITE_FACTOR + read * p_read
        ) / MILLION

    def to_dict(self) -> dict[str, Any]:
        return {
            "requests": self.requests,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cost_usd": self.cost_usd,
            "models": list(self.models),
            "prices_checked": PRICES_CHECKED,
        }
