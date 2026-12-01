# Contributing to leftover-bench

Thanks for helping turn wasted tokens into open science! All contributions are welcome — new benchmark tasks,
provider adapters, payout rails, dashboard polish, docs, and bug reports.

By participating you agree to the [Code of Conduct](CODE_OF_CONDUCT.md).

## Dev setup

```bash
git clone https://github.com/<you>/leftover-bench && cd leftover-bench
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
ruff check .          # lint (CI runs this)
ruff format .         # optional autoformat
pytest                # full suite, offline, ~4 s
```

No API keys are needed for development — the `mock` provider is deterministic and offline.

## Add a benchmark task or suite

Suites live in `src/leftover_bench/benchmarks/data/*.jsonl`. **Line 1 is the suite header, every other line is a task.**

```json
{"suite": {"id": "my-suite", "name": "My Suite", "kind": "reasoning", "version": "0.1.0", "description": "..."}}
{"id": "ms-001", "prompt": "What is 6 * 7?", "grader": "numeric", "answer": 42, "difficulty": "easy", "tags": ["arithmetic"], "max_tokens": 512, "reference_output": "Answer: 42"}
```

`kind` is one of `reasoning`, `code`, `instruction`, `canary`. Graders and their `grader_config`:

| grader | answer / grader_config |
| ------ | ---------------------- |
| `numeric` | `answer`: number or `"a/b"`; `tolerance` (relative, default 1e-6). Reads the last `Answer:` line. |
| `exact` | `answer`: string; `whole_output: true` compares the full output instead of the `Answer:` line. |
| `normalized` | `answer`: string or list of accepted strings; case/punctuation/article-insensitive. |
| `python_tests` | `tests`: list of Python statements (asserts) run after the candidate code; `timeout` seconds; `entry_point` (docs). |
| `constraints` | `constraints`: list of `{type: ...}` — `json_schema`, `word_count`, `line_count`, `char_count`, `contains`, `not_contains`, `regex`, `starts_with`, `ends_with`, `lowercase`, `uppercase`, `each_line_regex`. |

Rules for a mergeable task:

1. **Unique `id`** across all suites (prefix with your suite's short code).
2. **Must include `reference_output`** — `tests/test_suites.py` proves it passes, and that a junk answer fails.
3. **Objectively gradable** — one verifiable answer; no opinions, no time-sensitive facts.
4. **Original or permissively licensed** — cite the source in the PR if adapted; never paste copyrighted test sets.
5. Numeric answers: verify them with code and include the snippet in your PR description.
6. Don't add canaries to the public repo unless they're just examples — real canary packs are private to each coordinator.

Run `pytest tests/test_suites.py` and `leftover-bench bench-local --suite my-suite` before opening a PR.

### Add an evaluator

```python
from leftover_bench.benchmarks.evaluators import register
from leftover_bench.benchmarks.models import BenchmarkTask, EvalResult


@register("my_grader")
def my_grader(task: BenchmarkTask, output: str) -> EvalResult:
    ok = ...
    return EvalResult(task_id=task.id, passed=ok, score=1.0 if ok else 0.0, details={})
```

Graders must be **deterministic**, must never trust the model output (treat it as hostile), and need tests in
`tests/test_evaluators.py`.

## Add a provider

1. Create `src/leftover_bench/providers/<name>.py` subclassing `Provider`:
   - implement `complete(prompt, *, system, max_tokens, temperature) -> Completion` (text, prompt/completion
     tokens from the API's usage block, latency, `self.cost(...)`);
   - optionally override `acomplete` with a native async call;
   - accept `transport=` / `async_transport=` (`httpx`) so tests can use `httpx.MockTransport` — **tests must never hit the network**.
2. Register it in `providers/__init__.py:get_provider` and `PROVIDERS`. If the API is OpenAI-compatible, just add its
   base URL to `KNOWN_BASE_URLS` in `providers/openai.py`.
3. Add pricing rows to `payouts/pricing.py:DEFAULT_PRICES` (longest-prefix match on model name).
4. Add tests to `tests/test_providers.py` (request shape, auth header, usage parsing, error handling).

## Add a payout adapter

Subclass `PayoutAdapter` in `payouts/adapters.py`, implement an **idempotent** `settle()` (key on `payout_id`), return
`SettlementResult("settled" | "pending" | "failed", external_ref, message)`, wire it into `build_adapter`, and test
it with `httpx.MockTransport`. Never log or persist raw credentials.

## Pull requests

1. Fork, then branch from `main`: `git checkout -b feat/gemini-provider`.
2. Keep PRs focused; add/adjust tests; update `CHANGELOG.md` under *Unreleased* and docs if behaviour changes.
3. `ruff check .` and `pytest` must pass (CI runs both on Python 3.11 and 3.12).
4. Use clear commit messages (Conventional Commits like `feat:`, `fix:`, `docs:` appreciated).
5. Open the PR using the template; link the issue (`Closes #12`).

Maintainers aim to review within a few days. Looking for something to do? Check
[`good first issue`](https://github.com/Bhanubathini2002/leftover-bench/labels/good%20first%20issue) and
[`help wanted`](https://github.com/Bhanubathini2002/leftover-bench/labels/help%20wanted).
