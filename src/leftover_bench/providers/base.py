"""Unified provider interface."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from leftover_bench.payouts.pricing import PricingTable


class ProviderError(RuntimeError):
    """Raised when a provider call fails."""


@dataclass
class Completion:
    text: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: float
    cost_usd: float
    model: str
    provider: str
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class Provider(ABC):
    """A model endpoint. Subclasses implement ``complete``; ``acomplete`` defaults to a thread."""

    name: str = "base"

    def __init__(self, model: str, pricing: PricingTable | None = None) -> None:
        self.model = model
        self.pricing = pricing or PricingTable()

    def cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        return self.pricing.get(self.model).cost(prompt_tokens, completion_tokens)

    @abstractmethod
    def complete(
        self, prompt: str, *, system: str | None = None, max_tokens: int = 1024, temperature: float = 0.0
    ) -> Completion: ...

    async def acomplete(
        self, prompt: str, *, system: str | None = None, max_tokens: int = 1024, temperature: float = 0.0
    ) -> Completion:
        return await asyncio.to_thread(
            self.complete, prompt, system=system, max_tokens=max_tokens, temperature=temperature
        )

    def close(self) -> None:  # pragma: no cover - default no-op
        return None
