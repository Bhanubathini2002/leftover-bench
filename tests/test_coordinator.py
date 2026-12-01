from __future__ import annotations

import sqlite3

import pytest

from leftover_bench.coordinator import CoordinatorSettings, Store, create_app
from leftover_bench.hashing import sha256_text
from leftover_bench.providers import MockProvider

from .conftest import register

ORACLE = MockProvider("mock-oracle")
LAZY = MockProvider("mock-lazy")


def claim(client, headers, model="mock-oracle", **extra):
    r = client.post(
        "/api/v1/tasks/claim", headers=headers, json={"provider": "mock", "model": model, "max_tokens": 4096, **extra}
    )
    assert r.status_code == 200, r.text
    return r.json()["lease"]


def submit(client, headers, lease, provider=ORACLE, **override):
    comp = provider.complete(lease["prompt"], max_tokens=lease["max_tokens"])
    body = {
        "output": comp.text,
        "prompt_sha256": lease["prompt_sha256"],
        "output_sha256": sha256_text(comp.text),
        "prompt_tokens": comp.prompt_tokens,
        "completion_tokens": comp.completion_tokens,
        "latency_ms": 5.0,
    }
    body.update(override)
    return client.post(f"/api/v1/tasks/{lease['lease_id']}/submit", headers=headers, json=body)


def test_health_dashboard_docs(client):
    h = client.get("/health").json()
    assert h["status"] == "ok" and h["tasks"] >= 50
    page = client.get("/")
    assert page.status_code == 200 and "leftover" in page.text and "/api/v1/stats" in page.text
    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").json()["info"]["title"] == "leftover-bench coordinator"


def test_benchmarks_hide_canaries_and_answers(client):
    data = client.get("/api/v1/benchmarks").json()
    ids = {s["id"] for s in data["suites"]}
    assert ids == {"frontier-reasoning", "code-synthesis", "instruction-following"}
    assert "answer" not in str(data) and "reference_output" not in str(data)


def test_register_and_auth(client):
    r = client.post("/api/v1/contributors/register", json={"name": "bob", "email": "b@example.com"})
    key = r.json()["api_key"]
    assert key.startswith("lb_") and r.json()["trust"] == 0.8
    store = client.app.state.store
    assert store.one("SELECT COUNT(*) AS n FROM contributors WHERE api_key_hash=?", (key,))["n"] == 0
    assert client.get("/api/v1/contributors/me").status_code == 401
    assert client.get("/api/v1/contributors/me", headers={"Authorization": "Bearer nope"}).status_code == 401
    me = client.get("/api/v1/contributors/me", headers={"X-API-Key": key}).json()
    assert me["name"] == "bob" and me["balance"]["available_usd"] == 0
    assert client.post("/api/v1/contributors/register", json={"name": ""}).status_code == 422


def test_full_lifecycle(make_client):
    """register -> canary check -> verified credit -> payout -> leaderboard/stats."""
    client = make_client(canary_rate=1.0)
    h = register(client)
    lease = claim(client, h)
    assert set(lease) == {"lease_id", "expires_at", "prompt", "system", "max_tokens", "prompt_sha256"}
    res = submit(client, h, lease).json()
    assert res["passed"] and res["trust"] > 0.8 and res["reward_usd"] > 0  # canary passed -> trust up

    client.app.state.settings.canary_rate = 0.0
    for _ in range(5):
        res = submit(client, h, claim(client, h)).json()
        assert res["passed"] and res["reward_usd"] > 0 and res["consensus"]["workers"] == 1

    me = client.get("/api/v1/contributors/me", headers=h).json()
    assert me["verified_tasks"] == 5 and me["canary_passed"] == 1 and me["tokens_contributed"] > 0
    available = me["balance"]["available_usd"]
    assert available > 0

    p = client.post("/api/v1/payouts/request", headers=h, json={"method": "local"})
    assert p.status_code == 201, p.text
    assert p.json()["payout"]["status"] == "settled"
    assert p.json()["payout"]["amount_usd"] == pytest.approx(available)
    assert p.json()["balance"]["available_usd"] == 0 and p.json()["balance"]["settled_usd"] == pytest.approx(available)

    ledger = client.get("/api/v1/payouts", headers=h).json()
    types = [e["type"] for e in ledger["ledger"]]
    assert types.count("EARNED") == 6 and types[-2:] == ["PAYOUT_REQUESTED", "PAYOUT_SETTLED"]

    lb = client.get("/api/v1/leaderboard").json()["models"]
    assert lb[0]["model"] == "mock-oracle" and lb[0]["pass_rate"] == 1.0 and lb[0]["tasks"] == 5
    stats = client.get("/api/v1/stats").json()
    assert stats["verified_tasks"] == 5 and stats["submissions"] == 6 and stats["canary_pass_rate"] == 1.0
    assert stats["payout_pool"]["settled_usd"] == pytest.approx(available, abs=1e-5)
    assert stats["contributors"] == 1 and stats["active_contributors_24h"] == 1


def test_lazy_worker_is_penalised_and_suspended(make_client):
    client = make_client(canary_rate=1.0)
    h = register(client, "lazy")
    trust = 0.8
    for _ in range(4):
        res = submit(client, h, claim(client, h, model="mock-lazy"), provider=LAZY).json()
        assert not res["passed"] and res["reward_usd"] == 0 and res["trust"] < trust
        trust = res["trust"]
    me = client.get("/api/v1/contributors/me", headers=h).json()
    assert me["suspended"] and me["canary_failed"] == 4 and me["balance"]["penalties_usd"] > 0
    r = client.post("/api/v1/tasks/claim", headers=h, json={"provider": "mock", "model": "mock-lazy"})
    assert r.status_code == 403
    assert client.post("/api/v1/payouts/request", headers=h, json={}).status_code == 403


def test_wrong_answers_still_credit_honest_work(client):
    h = register(client)
    res = submit(client, h, claim(client, h, model="mock-0"), provider=MockProvider("mock-0")).json()
    assert not res["passed"] and res["reward_usd"] > 0


def test_integrity_checks(client):
    h = register(client)
    lease = claim(client, h)
    assert submit(client, h, lease, prompt_sha256="0" * 64).status_code == 422
    assert submit(client, h, lease, output_sha256="0" * 64).status_code == 422
    other = register(client, "mallory")
    assert submit(client, other, lease).status_code == 403
    assert (
        client.post(
            "/api/v1/tasks/ls_missing/submit",
            headers=h,
            json={"output": "", "prompt_sha256": "", "output_sha256": "", "prompt_tokens": 0, "completion_tokens": 0},
        ).status_code
        == 404
    )


def test_duplicate_submission_is_idempotent(client):
    h = register(client)
    lease = claim(client, h)
    first = submit(client, h, lease).json()
    second = submit(client, h, lease).json()
    assert second["duplicate"] and second["submission_id"] == first["submission_id"]
    assert len(client.get("/api/v1/payouts", headers=h).json()["ledger"]) == 1


def test_claim_idempotency_key(client):
    h = register(client)
    a = claim(client, h, idempotency_key="abc")
    b = claim(client, h, idempotency_key="abc")
    assert a["lease_id"] == b["lease_id"]
    assert claim(client, h, idempotency_key="xyz")["lease_id"] != a["lease_id"]


def test_lease_expiry(make_client):
    client = make_client(lease_ttl_seconds=-1)
    h = register(client)
    lease = claim(client, h)
    assert submit(client, h, lease).status_code == 410


def test_rate_limit(make_client):
    client = make_client(rate_limit_per_minute=2)
    h = register(client)
    claim(client, h)
    claim(client, h)
    r = client.post("/api/v1/tasks/claim", headers=h, json={"provider": "mock", "model": "mock-oracle"})
    assert r.status_code == 429


def test_token_inflation_is_capped(client):
    h = register(client)
    lease = claim(client, h)
    honest = submit(client, h, lease).json()
    lease2 = claim(client, h)
    inflated = submit(client, h, lease2, prompt_tokens=10_000_000, completion_tokens=10_000_000).json()
    assert "prompt_tokens_capped" in inflated["flags"] and "completion_tokens_capped" in inflated["flags"]
    assert inflated["credited_tokens"] <= lease2["max_tokens"] + 2 * 10_000
    assert inflated["verified_cost_usd"] < 0.01
    assert honest["flags"] == []


def test_empty_output_earns_nothing(client):
    h = register(client)
    res = submit(client, h, claim(client, h), output="", output_sha256=sha256_text("")).json()
    assert res["reward_usd"] == 0 and "empty_output" in res["flags"]


def test_each_task_once_per_model_and_exhaustion(client):
    h = register(client)
    seen = set()
    while (lease := claim(client, h, suites=["instruction-following"])) is not None:
        assert lease["prompt_sha256"] not in seen
        seen.add(lease["prompt_sha256"])
        submit(client, h, lease)
    assert len(seen) == 10
    r = client.post(
        "/api/v1/tasks/claim",
        headers=h,
        json={"provider": "mock", "model": "mock-oracle", "suites": ["instruction-following"]},
    )
    assert r.json()["lease"] is None and "no remaining" in r.json()["reason"]
    assert claim(client, h, model="other-model", suites=["instruction-following"]) is not None


def test_tiny_token_budget_gets_no_lease(client):
    h = register(client)
    r = client.post("/api/v1/tasks/claim", headers=h, json={"provider": "mock", "model": "m", "max_tokens": 8})
    assert r.json()["lease"] is None


def test_consensus_across_workers(client):
    a, b = register(client, "a"), register(client, "b")
    la = claim(client, a, suites=["frontier-reasoning"])
    submit(client, a, la)
    # second worker gets the least-covered task first, so drain until it hits the same prompt
    while True:
        lb = claim(client, b, suites=["frontier-reasoning"])
        res = submit(client, b, lb).json()
        if lb["prompt_sha256"] == la["prompt_sha256"]:
            break
    assert res["consensus"]["workers"] == 2 and res["consensus"]["confirmed"]
    assert res["consensus"]["agreement"] == 1.0


def test_payout_validation(make_client):
    client = make_client(min_payout_usd=1000.0)
    h = register(client)
    submit(client, h, claim(client, h))
    assert client.post("/api/v1/payouts/request", headers=h, json={"amount_usd": 5000}).status_code == 400
    r = client.post("/api/v1/payouts/request", headers=h, json={})
    assert r.status_code == 400 and "minimum" in r.json()["detail"]


def test_ledger_is_append_only(client):
    h = register(client)
    submit(client, h, claim(client, h))
    store = client.app.state.store
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        store.conn.execute("UPDATE ledger SET amount_usd = 1000")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        store.conn.execute("DELETE FROM ledger")


def test_file_db_persists_and_migrations_idempotent(tmp_path):
    db = tmp_path / "c.db"
    s = Store(db)
    assert s.migrate() == 1
    s.create_contributor("x", None, "hash", "lb_x")
    s.close()
    s2 = Store(db)
    assert s2.one("SELECT COUNT(*) AS n FROM contributors")["n"] == 1
    assert s2.one("SELECT MAX(version) AS v FROM schema_version")["v"] == 1
    s2.close()


def test_settings_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("LB_CANARY_RATE", "0.5")
    monkeypatch.setenv("LB_MIN_PAYOUT_USD", "3")
    monkeypatch.setenv("LB_DB_PATH", str(tmp_path / "e.db"))
    s = CoordinatorSettings()
    assert s.canary_rate == 0.5 and s.min_payout_usd == 3.0
    app = create_app(s)
    assert app.state.store.path.endswith("e.db")
