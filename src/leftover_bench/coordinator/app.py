"""FastAPI coordinator: contributor registry, task leasing, grading, credits and payouts."""
# NOTE: no `from __future__ import annotations` here - FastAPI resolves the local Depends alias at runtime.

import random
import secrets
import uuid
from datetime import timedelta
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from leftover_bench import __version__
from leftover_bench.benchmarks.evaluators import evaluate
from leftover_bench.benchmarks.models import BenchmarkTask
from leftover_bench.benchmarks.registry import load_suites
from leftover_bench.coordinator.dashboard import DASHBOARD_HTML
from leftover_bench.coordinator.db import Store, iso, utcnow
from leftover_bench.coordinator.settings import CoordinatorSettings
from leftover_bench.coordinator.verification import credit_usage, pick_task, trust_score
from leftover_bench.hashing import sha256_text
from leftover_bench.payouts.adapters import LocalLedgerAdapter, PayoutAdapter, PayoutRequest, build_adapter
from leftover_bench.payouts.ledger import EntryType, LedgerEntry
from leftover_bench.payouts.pricing import PricingTable


# ---------------------------------------------------------------- schemas
class RegisterIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    email: str | None = Field(default=None, max_length=254)


class ClaimIn(BaseModel):
    provider: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=128)
    max_tokens: int = Field(default=4096, ge=1)
    suites: list[str] | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)
    client_version: str | None = None


class SubmitIn(BaseModel):
    output: str = Field(max_length=200_000)
    prompt_sha256: str
    output_sha256: str
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    latency_ms: float | None = Field(default=None, ge=0)


class PayoutIn(BaseModel):
    amount_usd: float | None = Field(default=None, gt=0)
    method: str = "local"
    destination: str | None = Field(default=None, max_length=256)


# ---------------------------------------------------------------- app factory
def create_app(
    settings: CoordinatorSettings | None = None,
    store: Store | None = None,
    payout_adapter: PayoutAdapter | None = None,
) -> FastAPI:
    settings = settings or CoordinatorSettings()
    store = store or Store(settings.db_path)
    pricing = PricingTable.from_json(settings.pricing_file) if settings.pricing_file else PricingTable()
    if payout_adapter is None:
        payout_adapter = (
            LocalLedgerAdapter(settings.payout_journal)
            if settings.payout_adapter == "local"
            else build_adapter(settings.payout_adapter)
        )
    rng = random.Random(settings.seed) if settings.seed is not None else random.SystemRandom()
    suites = load_suites()
    tasks: dict[str, BenchmarkTask] = {t.id: t for s in suites.values() for t in s.tasks}
    canaries = [t for s in suites.values() if s.kind == "canary" for t in s.tasks]

    app = FastAPI(
        title="leftover-bench coordinator",
        version=__version__,
        description="Distributes open benchmark tasks to contributors' leftover AI tokens, verifies results "
        "with canaries and deterministic grading, and credits a payout ledger.",
    )
    app.state.store = store
    app.state.settings = settings

    def auth(
        authorization: Annotated[str | None, Header()] = None,
        x_api_key: Annotated[str | None, Header()] = None,
    ) -> Any:
        key = x_api_key or (
            authorization[7:] if authorization and authorization.lower().startswith("bearer ") else None
        )
        if not key:
            raise HTTPException(401, "missing API key (Authorization: Bearer lb_...)")
        row = store.contributor_by_key_hash(sha256_text(key))
        if row is None:
            raise HTTPException(401, "invalid API key")
        return row

    Contributor = Annotated[Any, Depends(auth)]

    def me_payload(cid: int) -> dict[str, Any]:
        row = store.contributor(cid)
        assert row is not None
        verified = store.one(
            "SELECT COUNT(*) AS n, SUM(reward_usd) AS r FROM submissions WHERE contributor_id=? AND is_canary=0", (cid,)
        )
        return {
            "id": row["id"],
            "name": row["name"],
            "created_at": row["created_at"],
            "trust": trust_score(row["canary_passed"], row["canary_failed"]),
            "canary_passed": row["canary_passed"],
            "canary_failed": row["canary_failed"],
            "tokens_contributed": row["tokens_contributed"],
            "verified_tasks": verified["n"] if verified else 0,
            "suspended": bool(row["suspended"]),
            "balance": store.balance(cid).as_dict(),
        }

    # ------------------------------------------------------------ public
    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def dashboard() -> str:
        return DASHBOARD_HTML

    @app.get("/health")
    def health() -> dict[str, Any]:
        store.one("SELECT 1")
        return {"status": "ok", "version": __version__, "suites": len(suites), "tasks": len(tasks)}

    @app.get("/api/v1/benchmarks")
    def benchmarks() -> dict[str, Any]:
        public = []
        for s in suites.values():
            if s.kind == "canary":
                continue
            public.append(
                {
                    **s.summary(),
                    "tasks": [
                        {"id": t.id, "grader": t.grader, "difficulty": t.difficulty, "tags": t.tags} for t in s.tasks
                    ],
                }
            )
        return {"suites": public}

    @app.get("/api/v1/leaderboard")
    def leaderboard() -> dict[str, Any]:
        return {"models": store.leaderboard(), "generated_at": iso(utcnow())}

    @app.get("/api/v1/stats")
    def stats() -> dict[str, Any]:
        return {**store.stats(), "version": __version__, "generated_at": iso(utcnow())}

    # ------------------------------------------------------------ contributors
    @app.post("/api/v1/contributors/register", status_code=201)
    def register(body: RegisterIn) -> dict[str, Any]:
        key = "lb_" + secrets.token_urlsafe(32)
        cid = store.create_contributor(body.name.strip(), body.email, sha256_text(key), key[:10])
        return {
            "contributor_id": cid,
            "api_key": key,
            "trust": trust_score(0, 0),
            "note": "Store this key now - only its SHA-256 hash is kept on the server.",
        }

    @app.get("/api/v1/contributors/me")
    def me(c: Contributor) -> dict[str, Any]:
        return me_payload(c["id"])

    # ------------------------------------------------------------ tasks
    @app.post("/api/v1/tasks/claim")
    def claim(body: ClaimIn, c: Contributor) -> dict[str, Any]:
        cid = c["id"]
        if c["suspended"]:
            raise HTTPException(403, "contributor suspended after failing calibration canaries")
        store.touch(cid)
        if body.idempotency_key:
            existing = store.lease_by_idempotency(cid, body.idempotency_key)
            if existing is not None:
                return {"lease": _lease_out(existing, tasks[existing["task_id"]]), "idempotent_replay": True}
        recent = store.claims_since(cid, utcnow() - timedelta(minutes=1))
        if recent >= settings.rate_limit_per_minute:
            raise HTTPException(429, "rate limit exceeded; slow down")
        store.expire_leases()
        if body.max_tokens < 32:
            return {"lease": None, "reason": "max_tokens too small for any task"}
        done = store.done_task_ids(cid, body.model)
        wanted = set(body.suites) if body.suites else None
        candidates = [
            t
            for t in tasks.values()
            if suites[t.suite].kind != "canary" and t.id not in done and (wanted is None or t.suite in wanted)
        ]
        open_canaries = [t for t in canaries if t.id not in done]
        picked = pick_task(
            candidates, open_canaries if candidates else [], settings.canary_rate, store.task_coverage(body.model), rng
        )
        if picked is None:
            return {"lease": None, "reason": "no remaining tasks for this model - thank you!"}
        task, is_canary = picked
        run_id = store.get_or_create_run(cid, body.provider, body.model, body.client_version)
        now = utcnow()
        lease = {
            "id": "ls_" + uuid.uuid4().hex,
            "contributor_id": cid,
            "run_id": run_id,
            "task_id": task.id,
            "suite": task.suite,
            "is_canary": int(is_canary),
            "prompt_sha256": task.prompt_sha256,
            "max_tokens": min(task.max_tokens, body.max_tokens),
            "idempotency_key": body.idempotency_key,
            "created_at": iso(now),
            "expires_at": iso(now + timedelta(seconds=settings.lease_ttl_seconds)),
        }
        store.create_lease(**lease)
        row = store.lease(lease["id"])
        return {"lease": _lease_out(row, task), "idempotent_replay": False}

    @app.post("/api/v1/tasks/{lease_id}/submit")
    def submit(lease_id: str, body: SubmitIn, c: Contributor) -> dict[str, Any]:
        cid = c["id"]
        lease = store.lease(lease_id)
        if lease is None:
            raise HTTPException(404, "unknown lease")
        if lease["contributor_id"] != cid:
            raise HTTPException(403, "lease belongs to another contributor")
        prior = store.submission_by_lease(lease_id)
        if prior is not None:
            return {**_submission_out(prior), "duplicate": True, "trust": me_payload(cid)["trust"]}
        if lease["status"] == "expired" or lease["expires_at"] < iso(utcnow()):
            raise HTTPException(410, "lease expired; claim a new task")
        if body.prompt_sha256 != lease["prompt_sha256"]:
            raise HTTPException(422, "prompt_sha256 mismatch - the prompt was altered")
        if body.output_sha256 != sha256_text(body.output):
            raise HTTPException(422, "output_sha256 does not match output")

        task = tasks[lease["task_id"]]
        run = store.one("SELECT * FROM runs WHERE id=?", (lease["run_id"],))
        result = evaluate(task, body.output)
        usage = credit_usage(
            task.rendered_prompt(), body.output, body.prompt_tokens, body.completion_tokens, lease["max_tokens"]
        )
        cost = pricing.get(run["model"]).cost(usage.prompt_tokens, usage.completion_tokens)
        is_canary = bool(lease["is_canary"])
        canary_outcome = result.passed if is_canary else None
        passed_n = c["canary_passed"] + (1 if canary_outcome is True else 0)
        failed_n = c["canary_failed"] + (1 if canary_outcome is False else 0)
        trust = trust_score(passed_n, failed_n)

        entries: list[LedgerEntry] = []
        reward = 0.0
        if is_canary and not result.passed:
            entries.append(
                LedgerEntry(
                    cid,
                    EntryType.CANARY_PENALTY,
                    settings.reward.canary_penalty_usd,
                    f"lease:{lease_id}",
                    "failed calibration task",
                )
            )
        elif "empty_output" not in usage.flags:
            reward = settings.reward.reward(cost, trust)
            if reward > 0:
                entries.append(
                    LedgerEntry(cid, EntryType.EARNED, reward, f"lease:{lease_id}", f"{run['provider']}/{run['model']}")
                )
        sub = {
            "lease_id": lease_id,
            "contributor_id": cid,
            "run_id": lease["run_id"],
            "task_id": task.id,
            "suite": task.suite,
            "is_canary": int(is_canary),
            "provider": run["provider"],
            "model": run["model"],
            "output_sha256": body.output_sha256,
            "output_preview": body.output[:500],
            "prompt_tokens": usage.prompt_tokens,
            "completion_tokens": usage.completion_tokens,
            "credited_tokens": usage.total,
            "latency_ms": body.latency_ms,
            "verified_cost_usd": round(cost, 8),
            "score": result.score,
            "passed": int(result.passed),
            "reward_usd": reward,
            "flags": ",".join(usage.flags),
        }
        store.record_submission(sub, entries, canary_outcome)
        if trust < settings.suspend_below_trust:
            store.set_suspended(cid, True)
        saved = store.submission_by_lease(lease_id)
        return {
            **_submission_out(saved),
            "duplicate": False,
            "trust": trust,
            "consensus": store.consensus(task.id, run["model"]) if not is_canary else None,
            "balance": store.balance(cid).as_dict(),
        }

    # ------------------------------------------------------------ payouts
    @app.post("/api/v1/payouts/request", status_code=201)
    def request_payout(body: PayoutIn, c: Contributor) -> dict[str, Any]:
        cid = c["id"]
        if c["suspended"]:
            raise HTTPException(403, "payouts are frozen for suspended contributors")
        available = store.balance(cid).available
        amount = round(body.amount_usd if body.amount_usd is not None else available, 8)
        if amount <= 0 or amount > available + 1e-9:
            raise HTTPException(400, f"amount must be > 0 and <= available balance ({available:.6f} USD)")
        if amount < settings.min_payout_usd:
            raise HTTPException(400, f"minimum payout is {settings.min_payout_usd:.2f} USD")
        pid = store.create_payout(cid, amount, body.method, body.destination)
        result = payout_adapter.settle(PayoutRequest(pid, cid, amount, body.method, body.destination))
        store.finish_payout(pid, cid, amount, result.status, result.external_ref, result.message)
        row = store.one("SELECT * FROM payouts WHERE id=?", (pid,))
        return {"payout": dict(row), "balance": store.balance(cid).as_dict()}

    @app.get("/api/v1/payouts")
    def list_payouts(c: Contributor) -> dict[str, Any]:
        cid = c["id"]
        return {
            "payouts": [dict(r) for r in store.payouts(cid)],
            "ledger": [
                {
                    "id": e.id,
                    "type": str(e.entry_type),
                    "amount_usd": e.amount_usd,
                    "reference": e.reference,
                    "memo": e.memo,
                    "created_at": e.created_at,
                }
                for e in store.ledger_entries(cid)
            ],
            "balance": store.balance(cid).as_dict(),
            "min_payout_usd": settings.min_payout_usd,
        }

    @app.exception_handler(ValueError)
    async def value_error(_: Request, exc: ValueError) -> Any:  # pragma: no cover - defensive
        from fastapi.responses import JSONResponse

        return JSONResponse({"detail": str(exc)}, status_code=400)

    return app


def _lease_out(row: Any, task: BenchmarkTask) -> dict[str, Any]:
    view = task.public_view()
    return {
        "lease_id": row["id"],
        "expires_at": row["expires_at"],
        "prompt": view["prompt"],
        "system": view["system"],
        "max_tokens": row["max_tokens"],
        "prompt_sha256": row["prompt_sha256"],
    }


def _submission_out(row: Any) -> dict[str, Any]:
    return {
        "submission_id": row["id"],
        "lease_id": row["lease_id"],
        "passed": bool(row["passed"]),
        "score": row["score"],
        "reward_usd": row["reward_usd"],
        "credited_tokens": row["credited_tokens"],
        "verified_cost_usd": row["verified_cost_usd"],
        "flags": [f for f in (row["flags"] or "").split(",") if f],
    }
