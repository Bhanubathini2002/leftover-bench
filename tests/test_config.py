from __future__ import annotations

from datetime import date

from leftover_bench.config import ContributorConfig, load_config, save_config
from leftover_bench.hashing import estimate_tokens, sha256_json, sha256_text


def test_roundtrip_and_defaults(tmp_path):
    p = tmp_path / "c.json"
    assert load_config(p).provider == "mock"
    save_config(ContributorConfig(model="gpt-4o-mini", provider="openai"), p)
    assert load_config(p).model == "gpt-4o-mini"


def test_days_until_reset():
    c = ContributorConfig(reset_day_of_month=15)
    assert c.days_until_reset(date(2026, 12, 1)) == 14
    assert c.days_until_reset(date(2026, 12, 20)) == 26
    assert ContributorConfig(reset_day_of_month=31).days_until_reset(date(2027, 2, 1)) == 27
    assert ContributorConfig().days_until_reset() is None


def test_provider_api_key_from_env(monkeypatch):
    monkeypatch.setenv("MY_KEY", "secret")
    assert ContributorConfig(api_key_env="MY_KEY").provider_api_key() == "secret"
    assert ContributorConfig().provider_api_key() is None


def test_hashing():
    assert sha256_text("a") == sha256_text("a") != sha256_text("b")
    assert sha256_json({"b": 1, "a": 2}) == sha256_json({"a": 2, "b": 1})
    assert estimate_tokens("") == 0 and estimate_tokens("abcd") == 1 and estimate_tokens("abcde") == 2
