# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [SemVer](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-12-01

First public release.

### Added
- **Benchmarks**: `BenchmarkTask` / `BenchmarkSuite` / `EvalResult` models, a pluggable evaluator registry
  (`exact`, `normalized`, `numeric`, `python_tests`, `constraints`) and four JSONL starter suites:
  `frontier-reasoning` (24 tasks), `code-synthesis` (10), `instruction-following` (10), `canary-suite` (8).
- **Code grading** in a timeout-bounded, isolated-mode subprocess with a scrubbed environment and POSIX rlimits.
- **Providers**: unified sync/async `Provider` interface; OpenAI-compatible adapter (OpenAI, xAI/Grok, OpenRouter,
  Together, Groq, Ollama, vLLM via `base_url`), Anthropic Messages adapter, deterministic offline `mock` provider.
- **Budgets**: pessimistic `BudgetTracker` that never lets a call exceed the token or USD cap.
- **Payouts**: pricing table, reward formula, append-only ledger (`EARNED`, `CANARY_PENALTY`, `PAYOUT_REQUESTED`,
  `PAYOUT_SETTLED`, `PAYOUT_FAILED`), `LocalLedgerAdapter`, HMAC-signed `WebhookPayoutAdapter`, `StripeConnectAdapter` stub.
- **Coordinator**: FastAPI + SQLite (versioned migrations, trigger-enforced immutable ledger), hashed API keys,
  TTL task leases with idempotency keys, canary injection and trust scoring, token-claim capping, prompt/output
  SHA-256 integrity checks, multi-worker consensus, rate limiting, leaderboard and stats endpoints.
- **Dashboard**: self-contained live web dashboard at `/` (auto-refresh every 5 s).
- **CLI**: `leftover-bench init | server | run | bench-local | status | payout`.
- 194 pytest tests, ruff lint, GitHub Actions CI (Python 3.11 / 3.12), Dockerfile and docker-compose.
- Community files: README, ARCHITECTURE, CONTRIBUTING, Code of Conduct, Security policy, issue & PR templates.
