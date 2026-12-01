# Architecture

leftover-bench has three moving parts:

| Component | Package | Runs on |
| --------- | ------- | ------- |
| Contributor CLI + provider adapters + budget tracker | `leftover_bench.cli`, `.providers`, `.budget` | contributor's machine |
| Coordinator API, verification engine, SQLite store, dashboard | `leftover_bench.coordinator` | operator's server |
| Benchmark suites + evaluators, payouts | `leftover_bench.benchmarks`, `.payouts` | shared library |

## Protocol

```mermaid
sequenceDiagram
    participant C as Contributor CLI
    participant M as Model API (contributor's key)
    participant S as Coordinator
    C->>S: POST /api/v1/contributors/register {name}
    S-->>C: {api_key: lb_...}   (server stores sha256(api_key) only)
    loop until a cap is hit or no tasks remain
        C->>S: POST /api/v1/tasks/claim {provider, model, max_tokens=remaining, idempotency_key}
        S-->>C: {lease_id, prompt, system, max_tokens, prompt_sha256, expires_at}
        Note over C: BudgetTracker.plan(): refuse if worst-case<br/>prompt+max_tokens would break a cap
        C->>M: prompt (temperature 0, max_tokens = planned)
        M-->>C: text + usage
        C->>S: POST /api/v1/tasks/{lease_id}/submit {output, output_sha256, prompt_sha256, tokens, latency}
        Note over S: verify hashes → grade → cap tokens → price →<br/>canary/trust → reward → append ledger
        S-->>C: {passed, score, reward_usd, trust, consensus, balance}
    end
    C->>S: POST /api/v1/payouts/request {amount_usd?, method, destination}
    S-->>C: {payout: {status: settled|pending|failed}, balance}
```

### Leases

- `leases` rows have a TTL (`LB_LEASE_TTL_SECONDS`, default 900 s). Expired leases are swept on every claim and can't be
  submitted (`410`). An expired task becomes claimable again.
- `idempotency_key` is unique per contributor: a retried claim returns the same lease (`idempotent_replay: true`).
- Each contributor runs each task at most once per model; the coordinator prefers the least-covered task for that model
  so coverage spreads across contributors.
- Per-contributor claim rate limit (`LB_RATE_LIMIT_PER_MINUTE`) returns `429`.

### What a worker sees

Only `prompt`, `system`, `max_tokens`, `prompt_sha256`, `lease_id`, `expires_at`. No suite id, task id, answer, tests,
or canary flag — so canaries are indistinguishable from real work.

## Verification engine

`coordinator/verification.py` + `benchmarks/evaluators.py`:

1. **Integrity** — `prompt_sha256` must match the lease (prompt not altered); `output_sha256` must equal
   `sha256(output)` (transport integrity, and a stable id for result dedup / consensus).
2. **Deterministic grading** — the coordinator runs the task's evaluator itself (`exact`, `normalized`, `numeric`,
   `python_tests`, `constraints`). Code runs in an isolated subprocess with a timeout (see SECURITY.md).
3. **Token crediting** — `credit_usage()` caps prompt tokens at `2 × estimate + 64` and completion tokens at the lease's
   `max_tokens`, flags under-reporting and empty outputs. Cost is recomputed server-side from `PricingTable`.
4. **Canaries & trust** — with probability `LB_CANARY_RATE` a claim is a canary. Trust is a Beta-smoothed canary pass
   rate with a prior of 4 passes in 5 (new contributors start at 0.80), minus 0.05 per failure beyond the first:

   ```
   trust = (passed + 4) / (passed + failed + 5) − 0.05 × max(0, failed − 1)
   ```

   A failed canary earns nothing and appends a `CANARY_PENALTY`. Below `LB_SUSPEND_BELOW_TRUST` (0.3) the contributor
   is suspended: claims and payouts return `403`. A lazy worker (always "ok") is suspended after 4 canaries.
5. **Consensus** — `Store.consensus(task, model)` counts distinct workers and their pass/fail agreement; a result is
   `confirmed` once ≥ 2 workers agree with ≥ 2/3 majority. With temperature-0 decoding, disagreement on the same model is
   a strong spoofing signal and is surfaced to operators.

### Threat model (v0.1)

| Attack | Mitigation |
| ------ | ---------- |
| Return garbage / cached text without calling the model | Canaries, trust decay, suspension, consensus disagreement |
| Inflate token counts to inflate rewards | Server-side caps + server-side pricing |
| Replay a submission for double credit | `submissions.lease_id` is UNIQUE; duplicate submit returns the original |
| Edit the prompt (e.g. jailbreak a shorter one) | `prompt_sha256` check |
| Memorise public canaries | Load a private, rotated canary pack via `LEFTOVER_BENCH_SUITES` |
| Sybil accounts | Rate limits + min payout + trust prior; KYC/payout-rail identity is a future adapter concern |
| Tamper with balances in the DB | Ledger is append-only (SQLite triggers abort UPDATE/DELETE) |

## Payout ledger

`payouts/ledger.py` + `coordinator/db.py`.

- Money movements are **immutable `ledger` rows**; amounts are always ≥ 0 and the `entry_type` carries the sign.
  SQLite triggers reject `UPDATE`/`DELETE` on `ledger`.
- Entry types: `EARNED` (+), `CANARY_PENALTY` (−), `PAYOUT_REQUESTED` (moves funds from available to pending),
  `PAYOUT_SETTLED` (pending → paid), `PAYOUT_FAILED` (pending → available again).
- Balances are a pure fold (`fold_balance`):

  ```
  available = max(0, earned − penalties − (requested − failed))
  pending   = requested − settled − failed
  ```

- `payouts` is the mutable *state machine* (`requested → settled | pending | failed`) pointing at ledger references
  `payout:<id>`. Requesting a payout writes the payout row and `PAYOUT_REQUESTED` in one transaction, then calls the
  `PayoutAdapter`, then records `PAYOUT_SETTLED` / `PAYOUT_FAILED` atomically with the status change.

### Settlement adapters

```python
class PayoutAdapter(ABC):
    def settle(self, request: PayoutRequest) -> SettlementResult: ...  # must be idempotent on payout_id
```

- `LocalLedgerAdapter` — settles instantly, optionally appending to a JSONL journal (`LB_PAYOUT_JOURNAL`) the operator pays from.
- `WebhookPayoutAdapter` — POSTs an HMAC-SHA256-signed (`X-LeftoverBench-Signature: sha256=…`) instruction with an
  `Idempotency-Key`; a `{"status": "settled"}` reply settles it.
- `StripeConnectAdapter` — stub with the extension point documented (Transfers API to `acct_…`, idempotency key per payout).

## Storage schema

`contributors` (hashed key, canary counters, tokens, suspended) · `runs` (contributor × provider × model) ·
`leases` · `submissions` (hashes, credited tokens, cost, score, reward, flags) · `ledger` (append-only) · `payouts` ·
`schema_version`. Migrations are an ordered list in `db.py`; add a new string to `MIGRATIONS` to evolve the schema.

## Dashboard

`GET /` serves a single self-contained HTML page (no CDN, no build) that polls `/api/v1/stats` and
`/api/v1/leaderboard` every 5 s: tokens contributed, verified tasks, active contributors, models, payout pool, canary
pass rate, per-suite pass rates and the model leaderboard. OpenAPI docs live at `/docs`.
