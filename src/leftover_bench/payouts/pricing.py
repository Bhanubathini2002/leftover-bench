"""Model pricing table (USD per 1M tokens) and the verified-work reward formula.

Prices are *illustrative defaults* used to value contributed tokens; they change often.
Coordinators should override them with ``PricingTable.from_json`` / ``LB_PRICING_FILE``.
Lookup is longest-prefix match on the model name, so ``gpt-4o-mini-2024-07-18`` uses
the ``gpt-4o-mini`` row.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ModelPrice:
    input_per_mtok: float
    output_per_mtok: float

    def cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        return (prompt_tokens * self.input_per_mtok + completion_tokens * self.output_per_mtok) / 1_000_000


DEFAULT_PRICES: dict[str, ModelPrice] = {
    "mock": ModelPrice(1.0, 2.0),
    "gpt-4o-mini": ModelPrice(0.15, 0.60),
    "gpt-4o": ModelPrice(2.50, 10.00),
    "gpt-4.1-mini": ModelPrice(0.40, 1.60),
    "gpt-4.1": ModelPrice(2.00, 8.00),
    "o3": ModelPrice(2.00, 8.00),
    "o4-mini": ModelPrice(1.10, 4.40),
    "claude-3-5-haiku": ModelPrice(0.80, 4.00),
    "claude-haiku": ModelPrice(0.80, 4.00),
    "claude-3-5-sonnet": ModelPrice(3.00, 15.00),
    "claude-sonnet": ModelPrice(3.00, 15.00),
    "claude-opus": ModelPrice(15.00, 75.00),
    "grok-3-mini": ModelPrice(0.30, 0.50),
    "grok-3": ModelPrice(3.00, 15.00),
    "grok-4": ModelPrice(3.00, 15.00),
    "gemini-2.5-flash": ModelPrice(0.30, 2.50),
    "gemini-2.5-pro": ModelPrice(1.25, 10.00),
    "llama": ModelPrice(0.20, 0.20),
    "mistral": ModelPrice(0.25, 0.25),
    "qwen": ModelPrice(0.20, 0.60),
    "deepseek": ModelPrice(0.27, 1.10),
}
FALLBACK_PRICE = ModelPrice(1.0, 3.0)


class PricingTable:
    def __init__(self, prices: dict[str, ModelPrice] | None = None, fallback: ModelPrice = FALLBACK_PRICE):
        self.prices = dict(DEFAULT_PRICES if prices is None else prices)
        self.fallback = fallback

    def get(self, model: str) -> ModelPrice:
        name = model.lower().split("/")[-1]
        best = max((k for k in self.prices if name.startswith(k)), key=len, default=None)
        return self.prices[best] if best else self.fallback

    @classmethod
    def from_json(cls, path: str | Path) -> PricingTable:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        table = cls()
        for k, v in raw.items():
            table.prices[k.lower()] = ModelPrice(float(v["input"]), float(v["output"]))
        return table


@dataclass(frozen=True)
class RewardPolicy:
    """reward = (base_task_reward + reimbursement_rate * verified_cost) * trust_multiplier

    * ``verified_cost`` is the market value of the *credited* tokens (capped server-side).
    * ``trust_multiplier`` is the contributor's trust score, or 0 below ``min_trust``.
    * Failed canaries earn nothing and add a ``CANARY_PENALTY`` entry.
    """

    base_task_reward_usd: float = 0.002
    reimbursement_rate: float = 1.0
    canary_penalty_usd: float = 0.01
    min_trust: float = 0.3

    def reward(self, verified_cost_usd: float, trust: float) -> float:
        if trust < self.min_trust:
            return 0.0
        gross = self.base_task_reward_usd + self.reimbursement_rate * max(0.0, verified_cost_usd)
        return round(gross * min(1.0, max(0.0, trust)), 8)
