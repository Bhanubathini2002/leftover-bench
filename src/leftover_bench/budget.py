"""Strict token / USD budget enforcement for contributors' leftover allowances."""

from __future__ import annotations

from dataclasses import dataclass, field

from leftover_bench.hashing import estimate_tokens
from leftover_bench.payouts.pricing import PricingTable


class BudgetExceeded(RuntimeError):
    """Raised when running a task would exceed the configured caps."""


@dataclass
class BudgetTracker:
    """Tracks tokens and USD spent and refuses work that could break a cap.

    The check is *pessimistic*: before a call we assume the model uses the full
    ``max_completion_tokens`` so a single request can never push spend past a cap.
    """

    max_tokens: int | None = None
    max_usd: float | None = None
    pricing: PricingTable = field(default_factory=PricingTable)
    tokens_used: int = 0
    usd_used: float = 0.0
    calls: int = 0

    @property
    def tokens_remaining(self) -> int | None:
        return None if self.max_tokens is None else max(0, self.max_tokens - self.tokens_used)

    @property
    def usd_remaining(self) -> float | None:
        return None if self.max_usd is None else max(0.0, self.max_usd - self.usd_used)

    def plan(self, prompt: str, model: str, requested_completion_tokens: int) -> int:
        """Return the completion-token limit to use for this call, or raise BudgetExceeded."""
        prompt_tokens = estimate_tokens(prompt)
        completion = requested_completion_tokens
        if self.tokens_remaining is not None:
            completion = min(completion, self.tokens_remaining - prompt_tokens)
        if self.usd_remaining is not None:
            price = self.pricing.get(model)
            prompt_cost = price.cost(prompt_tokens, 0)
            if prompt_cost > self.usd_remaining:
                raise BudgetExceeded("USD cap reached")
            if price.output_per_mtok > 0:
                affordable = int((self.usd_remaining - prompt_cost) / price.output_per_mtok * 1_000_000)
                completion = min(completion, affordable)
        if completion < 16:
            raise BudgetExceeded(
                f"not enough budget left (tokens_remaining={self.tokens_remaining}, usd_remaining={self.usd_remaining})"
            )
        return completion

    def record(self, model: str, prompt_tokens: int, completion_tokens: int) -> float:
        cost = self.pricing.get(model).cost(prompt_tokens, completion_tokens)
        self.tokens_used += prompt_tokens + completion_tokens
        self.usd_used += cost
        self.calls += 1
        return cost

    def exhausted(self) -> bool:
        return (self.tokens_remaining is not None and self.tokens_remaining < 16) or (
            self.usd_remaining is not None and self.usd_remaining <= 0
        )
