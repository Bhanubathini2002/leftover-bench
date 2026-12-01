"""Deterministic offline provider for demos, tests and CI (no API keys, no network).

Models:
  * ``mock-oracle``  - answers every bundled task with its reference output.
  * ``mock-mid``     - answers correctly ~60% of the time (deterministic per prompt).
  * ``mock-lazy``    - always replies "ok"; fails canaries (useful to test anti-gaming).
  * ``mock-<N>``     - correct with probability N% (e.g. ``mock-85``).
"""

from __future__ import annotations

import hashlib
import re

from leftover_bench.hashing import estimate_tokens
from leftover_bench.payouts.pricing import PricingTable
from leftover_bench.providers.base import Completion, Provider

_ACCURACY = {"mock-oracle": 1.0, "mock-mid": 0.6, "mock-lazy": 0.0}


def _reference_index() -> dict[str, str]:
    from leftover_bench.benchmarks.registry import all_tasks

    return {t.rendered_prompt(): t.reference_output or "" for t in all_tasks()}


class MockProvider(Provider):
    name = "mock"

    def __init__(
        self, model: str = "mock-oracle", pricing: PricingTable | None = None, accuracy: float | None = None
    ) -> None:
        super().__init__(model, pricing)
        if accuracy is None:
            m = re.fullmatch(r"mock-(\d{1,3})", model)
            accuracy = int(m.group(1)) / 100 if m else _ACCURACY.get(model, 1.0)
        self.accuracy = max(0.0, min(1.0, accuracy))
        self._index: dict[str, str] | None = None

    def _answer(self, prompt: str) -> str:
        if self.model == "mock-lazy":
            return "ok"
        if self._index is None:
            self._index = _reference_index()
        ref = self._index.get(prompt)
        if ref is None:
            return f"[mock:{self.model}] echo: {prompt[:120]}"
        bucket = int(hashlib.sha256(f"{self.model}|{prompt}".encode()).hexdigest()[:8], 16) % 1000
        return ref if bucket < self.accuracy * 1000 else "I am not sure.\nAnswer: unknown"

    def complete(
        self, prompt: str, *, system: str | None = None, max_tokens: int = 1024, temperature: float = 0.0
    ) -> Completion:
        text = self._answer(prompt)
        completion_tokens = estimate_tokens(text)
        if completion_tokens > max_tokens:  # honour the cap like a real API would
            text = text[: max_tokens * 4]
            completion_tokens = max_tokens
        prompt_tokens = estimate_tokens((system or "") + prompt)
        return Completion(
            text,
            prompt_tokens,
            completion_tokens,
            1.0,
            self.cost(prompt_tokens, completion_tokens),
            self.model,
            self.name,
        )
