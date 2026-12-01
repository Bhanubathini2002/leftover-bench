<div align="center">

# leftover-bench

**Burn your leftover AI tokens on open frontier benchmarks — and get paid back for verified work.**

[![CI](https://github.com/Bhanubathini2002/leftover-bench/actions/workflows/ci.yml/badge.svg)](https://github.com/Bhanubathini2002/leftover-bench/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%20%7C%203.12-blue.svg)](pyproject.toml)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTING.md)
[![good first issues](https://img.shields.io/github/issues/Bhanubathini2002/leftover-bench/good%20first%20issue?label=good%20first%20issues)](https://github.com/Bhanubathini2002/leftover-bench/issues?q=is%3Aopen+label%3A%22good+first+issue%22)

</div>

Every month millions of people let paid AI allowances expire unused — API credits, monthly token quotas,
prepaid balances. Meanwhile, independent, reproducible benchmarks of frontier models are expensive to run.

**leftover-bench connects the two.** You point the CLI at a model you already pay for, set a hard token / dollar
cap, and it pulls open benchmark tasks from a coordinator, runs them on *your* leftover tokens, and submits the
answers. The coordinator grades everything deterministically, checks your honesty with hidden canary tasks, and
credits an append-only ledger you can cash out from. The results feed a public, open leaderboard.

> Status: **v0.1.0 alpha** — fully working end-to-end locally (mock + real providers). The payout rails beyond the
> local ledger / webhook are stubs looking for contributors. See [open issues](https://github.com/Bhanubathini2002/leftover-bench/issues).

## Architecture

```mermaid
flowchart LR
    subgraph Contributor machine
        CLI["leftover-bench run<br/>(caps: tokens / USD)"]
        P["Provider adapter<br/>OpenAI-compatible · Anthropic · mock"]
        CLI -->|prompt| P
        P -->|text + usage| CLI
    end
    subgraph Model APIs
        M["OpenAI · xAI/Grok · Anthropic · OpenRouter<br/>Groq · Together · Ollama · vLLM"]
    end
    P <-->|your API key, never shared| M

    subgraph Coordinator - FastAPI + SQLite
        API["REST API /api/v1"]
        V["Verification<br/>graders · canaries · trust · consensus · token caps"]
        L[("Append-only ledger<br/>EARNED · CANARY_PENALTY · PAYOUT_*")]
        D["Live dashboard /"]
        PA["Payout adapters<br/>local · webhook · Stripe (stub)"]
        API --> V --> L
        L --> PA
        API --> D
    end
    CLI -->|claim lease| API
    CLI -->|submit output + hashes| API
```

## 60-second quickstart (no API keys)

```bash
git clone https://github.com/Bhanubathini2002/leftover-bench && cd leftover-bench
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

# 1. Run every suite locally against the deterministic mock model (~1 s)
leftover-bench bench-local --provider mock --model mock-oracle

# 2. Start the coordinator + live dashboard  ->  http://127.0.0.1:8787  (API docs at /docs)
leftover-bench server &

# 3. Contribute: claim tasks, run them within your caps, get credited
leftover-bench init --provider mock --model mock-oracle --name you
leftover-bench run --max-tasks 20
leftover-bench status
leftover-bench payout --request          # min payout defaults to $1.00 (LB_MIN_PAYOUT_USD)
```

Try `--model mock-mid` (≈60 % accurate) or `--model mock-lazy` (always answers "ok") to watch the leaderboard and the
anti-gaming system react — the lazy worker fails canaries, loses trust and is suspended.

## Using real leftover tokens

```bash
export XAI_API_KEY=xai-...            # the key stays in your environment; config stores only the variable name
leftover-bench init --force --provider xai --model grok-3-mini --max-usd 1.50 --max-tokens 300000 --reset-day 1
leftover-bench run --dry-run          # check everything, spend nothing
leftover-bench run                    # stops automatically at whichever cap hits first
```

| `--provider`   | Endpoint (override with `--base-url`)  | Key env var (default)  |
| -------------- | -------------------------------------- | ---------------------- |
| `openai`       | `https://api.openai.com/v1`            | `OPENAI_API_KEY`       |
| `xai`          | `https://api.x.ai/v1`                  | `XAI_API_KEY`          |
| `anthropic`    | `https://api.anthropic.com/v1`         | `ANTHROPIC_API_KEY`    |
| `openrouter`   | `https://openrouter.ai/api/v1`         | `OPENROUTER_API_KEY`   |
| `groq`         | `https://api.groq.com/openai/v1`       | `GROQ_API_KEY`         |
| `together`     | `https://api.together.xyz/v1`          | `TOGETHER_API_KEY`     |
| `ollama`/`vllm`| `http://localhost:11434/v1` / `:8000`  | —                      |
| `mock`         | offline, deterministic                 | —                      |

Benchmark a model locally without a coordinator:
`leftover-bench bench-local --provider openai --model gpt-4o-mini --api-key-env OPENAI_API_KEY --max-usd 0.25 -o report.json`

## CLI

| Command | What it does |
| ------- | ------------ |
| `leftover-bench init` | Write `~/.leftover-bench/config.json`: provider, model, token cap, USD cap, coordinator URL, reset day |
| `leftover-bench server` | Run the coordinator API + live dashboard (uvicorn, SQLite) |
| `leftover-bench run` | Register, claim tasks, run them within `--max-tokens` / `--max-usd`, submit, print rewards (`--once`, `--max-tasks`, `--suite`, `--dry-run`) |
| `leftover-bench bench-local` | Run suites locally against any provider, optional JSON report |
| `leftover-bench status` | Tokens contributed, verified tasks, trust score, balance, days until your allowance resets |
| `leftover-bench payout` | Show your ledger; `--request [--amount] [--method] [--destination]` to cash out |

## Benchmarks (v0.1)

| Suite | Tasks | Grading |
| ----- | ----- | ------- |
| `frontier-reasoning` | 24 | multi-step math / combinatorics / logic / algorithms — numeric, exact & normalized answer matching |
| `code-synthesis` | 10 | Python problems graded by hidden unit tests in a timeout-bounded subprocess |
| `instruction-following` | 10 | verifiable constraints: JSON schema, word/line/char counts, required/forbidden text, regex |
| `canary-suite` | 8 | golden-answer calibration tasks, mixed in at random to measure worker honesty |

Every task ships a `reference_output`, and CI proves each one passes its own grader — so the suites can't silently rot.
Adding a task is one line of JSON: see [CONTRIBUTING.md](CONTRIBUTING.md#add-a-benchmark-task-or-suite).

## Verification & payout economics

1. **Leases.** A contributor claims a task and gets an opaque lease (prompt + `prompt_sha256` + `max_tokens`, TTL 15 min).
   Leases never reveal the suite, task id, answer or tests — canaries look like any other task.
2. **Deterministic grading.** The coordinator grades the submitted text itself; clients can't self-report scores.
3. **Integrity.** Submissions must echo `prompt_sha256` and include a matching `output_sha256`. Duplicate submits are idempotent.
4. **Canaries & trust.** ~15 % of claims are calibration tasks any working model gets right. Trust is a smoothed pass rate
   (new contributors start at 0.80); each failure costs a `CANARY_PENALTY` and trust drops fast. Below 0.30 you're suspended.
5. **Token caps.** Reported token counts are capped (prompt ≤ 2× the server's estimate + 64; completion ≤ lease `max_tokens`),
   and cost is recomputed from the coordinator's pricing table.
6. **Consensus.** When several contributors run the same task on the same model, agreement is tracked and exposed per submission.

**Reward per verified task**

```
reward = (base_task_reward + reimbursement_rate × market_value_of_credited_tokens) × trust
```

Defaults: `base_task_reward = $0.002`, `reimbursement_rate = 1.0` (the pool pays back what your tokens were worth at
list price), `canary_penalty = $0.01`, `min_payout = $1.00`. Honest work is paid even when the *model* answers wrong — you're
paid for contributing compute, the model is graded on correctness. All values are configurable via `LB_*` env vars
(see [.env.example](.env.example)). Who funds the pool (sponsors, labs, grants) is up to each coordinator operator.

## Deploy a coordinator

```bash
cp .env.example .env    # tune LB_* settings
docker compose up -d    # -> http://localhost:8787
```

## Development

```bash
pip install -e ".[dev]"
ruff check .
pytest                   # 194 tests, ~4 s, no network or API keys needed
```

Read [ARCHITECTURE.md](ARCHITECTURE.md) for the protocol and ledger design, [CONTRIBUTING.md](CONTRIBUTING.md) to add
benchmarks or providers, and [SECURITY.md](SECURITY.md) before running a public coordinator.

## Roadmap — come build it

- Gemini & AWS Bedrock native adapters
- Container sandbox for code grading
- SWE-bench-lite / GPQA-style benchmark packs
- Live Stripe Connect & USDC settlement
- WebSocket live feed + historical charts on the dashboard

Pick one from the [issues](https://github.com/Bhanubathini2002/leftover-bench/issues) — `good first issue`s are labelled.

## License

[MIT](LICENSE) © 2026 Bhanu Prakash Bathini
