"""Immutable, append-only payout ledger records.

Every money movement is a new ``LedgerEntry``; nothing is ever updated or deleted
(the SQLite store enforces this with triggers). Balances are pure folds over entries.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum


class EntryType(StrEnum):
    EARNED = "EARNED"
    CANARY_PENALTY = "CANARY_PENALTY"
    PAYOUT_REQUESTED = "PAYOUT_REQUESTED"
    PAYOUT_SETTLED = "PAYOUT_SETTLED"
    PAYOUT_FAILED = "PAYOUT_FAILED"


@dataclass(frozen=True)
class LedgerEntry:
    contributor_id: int
    entry_type: EntryType
    amount_usd: float
    reference: str = ""
    memo: str = ""
    id: int | None = None
    created_at: str | None = None

    def __post_init__(self) -> None:
        if self.amount_usd < 0:
            raise ValueError("ledger amounts are always non-negative; the entry type gives the sign")


@dataclass(frozen=True)
class Balance:
    earned: float = 0.0
    penalties: float = 0.0
    requested: float = 0.0
    settled: float = 0.0
    failed: float = 0.0

    @property
    def available(self) -> float:
        """Withdrawable now: earned - penalties - (requested - failed). Never negative."""
        return round(max(0.0, self.earned - self.penalties - (self.requested - self.failed)), 8)

    @property
    def pending(self) -> float:
        return round(self.requested - self.settled - self.failed, 8)

    def as_dict(self) -> dict[str, float]:
        return {
            "earned_usd": round(self.earned, 8),
            "penalties_usd": round(self.penalties, 8),
            "requested_usd": round(self.requested, 8),
            "settled_usd": round(self.settled, 8),
            "pending_usd": self.pending,
            "available_usd": self.available,
        }


def fold_balance(entries: Iterable[LedgerEntry]) -> Balance:
    t = dict.fromkeys(EntryType, 0.0)
    for e in entries:
        t[EntryType(e.entry_type)] += e.amount_usd
    return Balance(
        earned=t[EntryType.EARNED],
        penalties=t[EntryType.CANARY_PENALTY],
        requested=t[EntryType.PAYOUT_REQUESTED],
        settled=t[EntryType.PAYOUT_SETTLED],
        failed=t[EntryType.PAYOUT_FAILED],
    )
