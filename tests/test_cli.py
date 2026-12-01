from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from leftover_bench import __version__
from leftover_bench.cli import client as client_mod
from leftover_bench.cli.main import app
from leftover_bench.config import load_config

runner = CliRunner()


@pytest.fixture
def coordinator(make_client, monkeypatch) -> TestClient:
    tc = make_client(canary_rate=0.2)
    monkeypatch.setattr(client_mod, "make_http_client", lambda base_url: tc)
    return tc


def invoke(*args: str):
    result = runner.invoke(app, list(args))
    assert result.exit_code == 0, result.output
    return result


def flat(result) -> str:
    """Rich wraps long lines at 80 columns in tests; collapse whitespace before matching."""
    return " ".join(result.output.split())


def test_version():
    assert __version__ in invoke("--version").output


def test_init_writes_config(tmp_path):
    cfg = tmp_path / "config.json"
    invoke(
        "init",
        "--config",
        str(cfg),
        "--provider",
        "xai",
        "--model",
        "grok-3-mini",
        "--max-usd",
        "1.5",
        "--max-tokens",
        "5000",
        "--reset-day",
        "15",
        "--name",
        "bhanu",
    )
    c = load_config(cfg)
    assert (c.provider, c.model, c.max_usd, c.max_tokens) == ("xai", "grok-3-mini", 1.5, 5000)
    assert c.api_key_env == "XAI_API_KEY" and c.reset_day_of_month == 15
    assert "sk-" not in cfg.read_text()
    assert runner.invoke(app, ["init", "--config", str(cfg)]).exit_code == 1  # no overwrite without --force
    invoke("init", "--config", str(cfg), "--force")
    assert runner.invoke(app, ["init", "--config", str(cfg), "--force", "--provider", "bogus"]).exit_code == 1


def test_bench_local_mock(tmp_path):
    out = tmp_path / "report.json"
    res = invoke("bench-local", "--provider", "mock", "--model", "mock-oracle", "-o", str(out))
    assert "code-synthesis" in res.output
    report = json.loads(out.read_text())
    assert {r["suite"] for r in report} == {"frontier-reasoning", "code-synthesis", "instruction-following"}
    assert all(r["pass_rate"] == 1.0 for r in report)


def test_bench_local_budget_and_unknown_suite():
    res = invoke("bench-local", "--suite", "frontier-reasoning", "--max-tokens", "200")
    assert "stopped early" in res.output
    assert runner.invoke(app, ["bench-local", "--suite", "nope"]).exit_code == 1


def test_run_status_payout_end_to_end(tmp_path, coordinator):
    cfg = tmp_path / "config.json"
    invoke("init", "--config", str(cfg), "--name", "bhanu", "--max-tokens", "100000", "--max-usd", "1")
    dry = invoke("run", "--config", str(cfg), "--dry-run")
    assert "nothing spent" in dry.output
    assert coordinator.get("/api/v1/stats").json()["contributors"] == 0

    once = invoke("run", "--config", str(cfg), "--once")
    assert "Registered" in once.output and "1 tasks" in once.output
    assert load_config(cfg).coordinator_api_key.startswith("lb_")

    many = invoke("run", "--config", str(cfg), "--max-tasks", "8")
    assert "8 tasks" in many.output

    status = invoke("status", "--config", str(cfg))
    assert "trust score" in status.output and "available" in status.output

    pay = invoke("payout", "--config", str(cfg), "--request")
    assert "settled" in pay.output and "PAYOUT_SETTLED" in pay.output
    stats = coordinator.get("/api/v1/stats").json()
    assert stats["submissions"] == 9 and stats["payout_pool"]["settled_usd"] > 0


def test_run_stops_at_usd_cap(tmp_path, coordinator):
    cfg = tmp_path / "config.json"
    invoke("init", "--config", str(cfg), "--max-usd", "0.0003")
    res = flat(invoke("run", "--config", str(cfg)))
    assert "budget" in res
    usd = float(re.search(r"\$([\d.]+) burned", res).group(1))
    assert 0 < usd <= 0.0003


def test_run_until_exhausted(tmp_path, coordinator):
    cfg = tmp_path / "config.json"
    invoke("init", "--config", str(cfg), "--max-usd", "100", "--max-tokens", "10000000")
    res = flat(invoke("run", "--config", str(cfg), "--suite", "instruction-following"))
    assert "no more tasks available" in res


def test_status_requires_registration(tmp_path):
    cfg = tmp_path / "config.json"
    invoke("init", "--config", str(cfg))
    assert runner.invoke(app, ["status", "--config", str(cfg)]).exit_code == 1
    assert runner.invoke(app, ["payout", "--config", str(cfg)]).exit_code == 1


def test_run_unreachable_coordinator(tmp_path):
    cfg = tmp_path / "config.json"
    invoke("init", "--config", str(cfg), "--coordinator-url", "http://127.0.0.1:9")
    res = runner.invoke(app, ["run", "--config", str(cfg), "--dry-run"])
    assert res.exit_code == 1 and "cannot reach" in res.output
