"""Coordinator settings (env vars prefixed ``LB_``)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from leftover_bench.payouts.pricing import RewardPolicy


def _env(name: str, default: str) -> str:
    return os.environ.get(f"LB_{name}", default)


@dataclass
class CoordinatorSettings:
    db_path: str = field(default_factory=lambda: _env("DB_PATH", "leftover-bench.db"))
    canary_rate: float = field(default_factory=lambda: float(_env("CANARY_RATE", "0.15")))
    lease_ttl_seconds: int = field(default_factory=lambda: int(_env("LEASE_TTL_SECONDS", "900")))
    min_payout_usd: float = field(default_factory=lambda: float(_env("MIN_PAYOUT_USD", "1.0")))
    rate_limit_per_minute: int = field(default_factory=lambda: int(_env("RATE_LIMIT_PER_MINUTE", "120")))
    payout_adapter: str = field(default_factory=lambda: _env("PAYOUT_ADAPTER", "local"))
    payout_journal: str | None = field(default_factory=lambda: os.environ.get("LB_PAYOUT_JOURNAL"))
    pricing_file: str | None = field(default_factory=lambda: os.environ.get("LB_PRICING_FILE"))
    suspend_below_trust: float = field(default_factory=lambda: float(_env("SUSPEND_BELOW_TRUST", "0.3")))
    seed: int | None = None
    reward: RewardPolicy = field(
        default_factory=lambda: RewardPolicy(
            base_task_reward_usd=float(_env("BASE_TASK_REWARD_USD", "0.002")),
            reimbursement_rate=float(_env("REIMBURSEMENT_RATE", "1.0")),
            canary_penalty_usd=float(_env("CANARY_PENALTY_USD", "0.01")),
            min_trust=float(_env("MIN_TRUST", "0.3")),
        )
    )
