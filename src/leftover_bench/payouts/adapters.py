"""Settlement backends. Implement ``PayoutAdapter.settle`` to add a new payout rail."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import httpx


@dataclass(frozen=True)
class PayoutRequest:
    payout_id: int
    contributor_id: int
    amount_usd: float
    method: str
    destination: str | None = None


@dataclass(frozen=True)
class SettlementResult:
    status: Literal["settled", "pending", "failed"]
    external_ref: str = ""
    message: str = ""


class PayoutAdapter(ABC):
    name: str = "base"

    @abstractmethod
    def settle(self, request: PayoutRequest) -> SettlementResult:
        """Move money (or schedule it). Must be idempotent on ``request.payout_id``."""


class LocalLedgerAdapter(PayoutAdapter):
    """Settles instantly into a local JSONL journal - for development and self-hosted pools
    where the operator pays out manually."""

    name = "local"

    def __init__(self, journal_path: str | Path | None = None) -> None:
        self.journal_path = Path(journal_path) if journal_path else None

    def settle(self, request: PayoutRequest) -> SettlementResult:
        ref = f"local-{request.payout_id}"
        if self.journal_path:
            self.journal_path.parent.mkdir(parents=True, exist_ok=True)
            with self.journal_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({**request.__dict__, "external_ref": ref, "ts": time.time()}) + "\n")
        return SettlementResult("settled", ref, "recorded in local journal")


class StripeConnectAdapter(PayoutAdapter):
    """Stub for Stripe Connect transfers.

    Extension point: create a ``Transfer`` to the contributor's connected account
    (``destination`` = ``acct_...``) with ``idempotency_key=f"lb-payout-{payout_id}"``,
    then return ``settled`` once the transfer is created (or ``pending`` and settle from
    the ``transfer.paid`` webhook). Kept dependency-free on purpose - see the roadmap issue.
    """

    name = "stripe"

    def __init__(self, api_key: str | None = None) -> None:
        self.api_key = api_key or os.environ.get("STRIPE_API_KEY")

    def settle(self, request: PayoutRequest) -> SettlementResult:
        if not self.api_key:
            return SettlementResult("pending", "", "STRIPE_API_KEY not configured; queued for manual settlement")
        if not (request.destination or "").startswith("acct_"):
            return SettlementResult("failed", "", "destination must be a Stripe connected account id (acct_...)")
        # TODO(community): POST https://api.stripe.com/v1/transfers  (amount in cents, currency=usd)
        return SettlementResult("pending", f"stripe-pending-{request.payout_id}", "Stripe transfer not implemented yet")


class WebhookPayoutAdapter(PayoutAdapter):
    """POSTs an HMAC-SHA256-signed payout instruction to an operator-run webhook.

    Header ``X-LeftoverBench-Signature: sha256=<hex>`` over the raw JSON body.
    A 2xx response with ``{"status": "settled", "external_ref": "..."}`` settles the payout;
    any other 2xx leaves it pending.
    """

    name = "webhook"

    def __init__(self, url: str, secret: str, transport: httpx.BaseTransport | None = None) -> None:
        self.url = url
        self.secret = secret.encode()
        self._transport = transport

    def sign(self, body: bytes) -> str:
        return "sha256=" + hmac.new(self.secret, body, hashlib.sha256).hexdigest()

    def settle(self, request: PayoutRequest) -> SettlementResult:
        body = json.dumps({"event": "payout.requested", **request.__dict__}, sort_keys=True).encode()
        try:
            with httpx.Client(timeout=15, transport=self._transport) as client:
                resp = client.post(
                    self.url,
                    content=body,
                    headers={
                        "Content-Type": "application/json",
                        "X-LeftoverBench-Signature": self.sign(body),
                        "Idempotency-Key": f"lb-payout-{request.payout_id}",
                    },
                )
        except httpx.HTTPError as exc:
            return SettlementResult("pending", "", f"webhook unreachable: {exc}")
        if resp.status_code >= 300:
            return SettlementResult("pending", "", f"webhook HTTP {resp.status_code}")
        data: dict[str, Any] = resp.json() if resp.content else {}
        status = data.get("status", "pending")
        return SettlementResult(
            status if status in {"settled", "pending", "failed"} else "pending",
            str(data.get("external_ref", "")),
            "webhook acknowledged",
        )


def build_adapter(name: str, **kwargs: Any) -> PayoutAdapter:
    name = (name or "local").lower()
    if name == "local":
        return LocalLedgerAdapter(kwargs.get("journal_path"))
    if name == "stripe":
        return StripeConnectAdapter(kwargs.get("api_key"))
    if name == "webhook":
        return WebhookPayoutAdapter(kwargs["url"], kwargs["secret"])
    raise ValueError(f"unknown payout adapter {name!r}")
