"""Anti-gaming: trust scoring, canary selection and token-claim plausibility checks."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

from leftover_bench.benchmarks.models import BenchmarkTask
from leftover_bench.hashing import estimate_tokens

# Beta-reputation prior: a new contributor starts at 4/5 = 0.8 trust.
PRIOR_PASS = 4
PRIOR_TOTAL = 5


def trust_score(canary_passed: int, canary_failed: int) -> float:
    """Smoothed canary pass rate. Each failure costs more trust than a pass restores."""
    total = canary_passed + canary_failed + PRIOR_TOTAL
    raw = (canary_passed + PRIOR_PASS) / total
    # extra penalty for repeated failures - lazy/spoofing workers sink quickly
    return round(max(0.0, raw - 0.05 * max(0, canary_failed - 1)), 4)


@dataclass(frozen=True)
class CreditedUsage:
    prompt_tokens: int
    completion_tokens: int
    flags: tuple[str, ...]

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens


def credit_usage(
    task_prompt: str, output: str, reported_prompt: int, reported_completion: int, lease_max_tokens: int
) -> CreditedUsage:
    """Cap self-reported token counts at plausible values so inflated claims don't earn more.

    * prompt tokens are capped at 2x the coordinator's own estimate (+64 for chat templates)
    * completion tokens are capped at the lease's ``max_tokens``; hidden reasoning tokens are
      allowed up to that cap, but an output of N chars can't be < N/16 tokens
    """
    flags: list[str] = []
    est_prompt = estimate_tokens(task_prompt)
    prompt_cap = est_prompt * 2 + 64
    pt = max(0, reported_prompt)
    if pt > prompt_cap:
        flags.append("prompt_tokens_capped")
        pt = prompt_cap
    ct = max(0, reported_completion)
    if ct > lease_max_tokens:
        flags.append("completion_tokens_capped")
        ct = lease_max_tokens
    floor = math.floor(len(output) / 16)
    if ct < floor:
        flags.append("completion_tokens_underreported")
    if not output.strip():
        flags.append("empty_output")
    return CreditedUsage(pt, ct, tuple(flags))


def pick_task(
    candidates: list[BenchmarkTask],
    canaries: list[BenchmarkTask],
    canary_rate: float,
    coverage: dict[str, int],
    rng: random.Random,
) -> tuple[BenchmarkTask, bool] | None:
    """Pick the next task: with probability ``canary_rate`` a canary, otherwise the
    least-covered candidate for this model (ties broken randomly)."""
    if canaries and (not candidates or rng.random() < canary_rate):
        return rng.choice(canaries), True
    if not candidates:
        return None
    low = min(coverage.get(t.id, 0) for t in candidates)
    pool = [t for t in candidates if coverage.get(t.id, 0) == low]
    return rng.choice(pool), False
