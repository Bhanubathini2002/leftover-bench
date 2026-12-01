from __future__ import annotations

import pytest

from leftover_bench.benchmarks import get_suite
from leftover_bench.benchmarks.runner import run_suite
from leftover_bench.budget import BudgetExceeded, BudgetTracker
from leftover_bench.payouts.pricing import ModelPrice, PricingTable
from leftover_bench.providers import MockProvider


def test_plan_limits_completion_to_remaining_tokens():
    b = BudgetTracker(max_tokens=100)
    assert b.plan("x" * 40, "mock", 1000) == 90  # 10 prompt tokens
    b.record("mock", 10, 70)
    assert b.tokens_remaining == 20
    with pytest.raises(BudgetExceeded):
        b.plan("x" * 40, "mock", 1000)


def test_plan_limits_by_usd():
    pricing = PricingTable({"m": ModelPrice(0.0, 1_000_000.0)})  # $1 per output token
    b = BudgetTracker(max_usd=50.0, pricing=pricing)
    assert b.plan("hi", "m", 1000) == 50
    b.record("m", 0, 40)
    assert b.usd_remaining == pytest.approx(10.0)
    with pytest.raises(BudgetExceeded):
        b.plan("hi", "m", 1000)


def test_unlimited_budget():
    b = BudgetTracker()
    assert b.plan("hi", "mock", 512) == 512 and not b.exhausted()


@pytest.mark.parametrize("cap", [50, 300, 1000])
def test_run_suite_never_exceeds_token_cap(cap):
    budget = BudgetTracker(max_tokens=cap)
    report = run_suite(get_suite("frontier-reasoning"), MockProvider(), budget=budget)
    assert budget.tokens_used <= cap
    assert report.prompt_tokens + report.completion_tokens == budget.tokens_used
    assert report.stopped_reason is not None


def test_run_suite_never_exceeds_usd_cap():
    budget = BudgetTracker(max_usd=0.0005)
    run_suite(get_suite("code-synthesis"), MockProvider(), budget=budget)
    assert budget.usd_used <= 0.0005


def test_run_suite_full_and_limit():
    r = run_suite(get_suite("instruction-following"), MockProvider(), limit=3)
    assert len(r.results) == 3 and r.pass_rate == 1.0 and r.mean_score == 1.0
