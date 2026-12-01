from __future__ import annotations

import hashlib
import hmac
import json

import httpx
import pytest

from leftover_bench.payouts import (
    EntryType,
    LedgerEntry,
    LocalLedgerAdapter,
    PayoutRequest,
    PricingTable,
    RewardPolicy,
    StripeConnectAdapter,
    WebhookPayoutAdapter,
    build_adapter,
    fold_balance,
)


def test_pricing_longest_prefix():
    p = PricingTable()
    assert p.get("gpt-4o-mini-2024-07-18").input_per_mtok == 0.15
    assert p.get("gpt-4o-2024-11-20").input_per_mtok == 2.5
    assert p.get("openrouter/meta-llama/llama-3.1-8b").input_per_mtok == 0.20
    assert p.get("llama-3.1-70b").input_per_mtok == 0.20
    assert p.get("totally-unknown").cost(1_000_000, 0) == p.fallback.input_per_mtok


def test_pricing_from_json(tmp_path):
    f = tmp_path / "p.json"
    f.write_text(json.dumps({"my-model": {"input": 9, "output": 18}}))
    assert PricingTable.from_json(f).get("my-model-v2").output_per_mtok == 18


def test_reward_policy():
    pol = RewardPolicy(base_task_reward_usd=0.01, reimbursement_rate=0.5, min_trust=0.3)
    assert pol.reward(0.02, 1.0) == pytest.approx(0.02)
    assert pol.reward(0.02, 0.5) == pytest.approx(0.01)
    assert pol.reward(0.02, 0.29) == 0.0
    assert pol.reward(-5, 1.0) == pytest.approx(0.01)


def test_ledger_fold():
    E = EntryType
    entries = [
        LedgerEntry(1, E.EARNED, 5.0),
        LedgerEntry(1, E.CANARY_PENALTY, 0.5),
        LedgerEntry(1, E.PAYOUT_REQUESTED, 3.0),
        LedgerEntry(1, E.PAYOUT_SETTLED, 2.0),
    ]
    b = fold_balance(entries)
    assert b.available == pytest.approx(1.5) and b.pending == pytest.approx(1.0)
    failed = fold_balance([*entries, LedgerEntry(1, E.PAYOUT_FAILED, 1.0)])
    assert failed.available == pytest.approx(2.5) and failed.pending == pytest.approx(0.0)
    assert fold_balance([LedgerEntry(1, E.CANARY_PENALTY, 9.0)]).available == 0.0
    with pytest.raises(ValueError):
        LedgerEntry(1, E.EARNED, -1.0)


def test_local_adapter_journal(tmp_path):
    j = tmp_path / "journal.jsonl"
    res = LocalLedgerAdapter(j).settle(PayoutRequest(7, 1, 2.5, "local"))
    assert res.status == "settled" and res.external_ref == "local-7"
    assert json.loads(j.read_text())["amount_usd"] == 2.5


def test_stripe_stub():
    req = PayoutRequest(1, 1, 1.0, "stripe", "acct_123")
    assert StripeConnectAdapter(api_key="").settle(req).status == "pending"
    assert StripeConnectAdapter(api_key="sk").settle(PayoutRequest(1, 1, 1.0, "stripe", "bad")).status == "failed"
    assert StripeConnectAdapter(api_key="sk").settle(req).status == "pending"


def test_webhook_adapter_signs_and_settles():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["sig"] = request.headers["x-leftoverbench-signature"]
        seen["body"] = request.content
        return httpx.Response(200, json={"status": "settled", "external_ref": "tx-1"})

    a = WebhookPayoutAdapter("https://pay.example/hook", "s3cret", transport=httpx.MockTransport(handler))
    res = a.settle(PayoutRequest(3, 9, 4.0, "usdc", "0xabc"))
    assert res.status == "settled" and res.external_ref == "tx-1"
    expected = "sha256=" + hmac.new(b"s3cret", seen["body"], hashlib.sha256).hexdigest()
    assert seen["sig"] == expected
    down = WebhookPayoutAdapter("https://x", "s", transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    assert down.settle(PayoutRequest(3, 9, 4.0, "usdc")).status == "pending"


def test_build_adapter():
    assert build_adapter("local").name == "local"
    assert build_adapter("stripe").name == "stripe"
    assert build_adapter("webhook", url="https://x", secret="s").name == "webhook"
    with pytest.raises(ValueError):
        build_adapter("paypal")
