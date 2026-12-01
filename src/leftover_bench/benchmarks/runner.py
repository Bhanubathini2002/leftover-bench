"""Run a suite locally against any provider (no coordinator needed)."""

from __future__ import annotations

from dataclasses import dataclass, field

from leftover_bench.benchmarks.evaluators import evaluate
from leftover_bench.benchmarks.models import BenchmarkSuite, EvalResult
from leftover_bench.budget import BudgetExceeded, BudgetTracker
from leftover_bench.providers.base import Provider


@dataclass
class LocalRunReport:
    suite: str
    model: str
    results: list[EvalResult] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    stopped_reason: str | None = None

    @property
    def passed(self) -> int:
        return sum(r.passed for r in self.results)

    @property
    def pass_rate(self) -> float:
        return self.passed / len(self.results) if self.results else 0.0

    @property
    def mean_score(self) -> float:
        return sum(r.score for r in self.results) / len(self.results) if self.results else 0.0


def run_suite(
    suite: BenchmarkSuite,
    provider: Provider,
    budget: BudgetTracker | None = None,
    limit: int | None = None,
) -> LocalRunReport:
    budget = budget or BudgetTracker()
    report = LocalRunReport(suite=suite.id, model=provider.model)
    for task in suite.tasks[: limit or None]:
        prompt = task.rendered_prompt()
        try:
            max_out = budget.plan(prompt, provider.model, task.max_tokens)
        except BudgetExceeded as exc:
            report.stopped_reason = str(exc)
            break
        completion = provider.complete(prompt, system=task.system, max_tokens=max_out)
        report.cost_usd += budget.record(provider.model, completion.prompt_tokens, completion.completion_tokens)
        report.prompt_tokens += completion.prompt_tokens
        report.completion_tokens += completion.completion_tokens
        report.results.append(evaluate(task, completion.text))
    return report
