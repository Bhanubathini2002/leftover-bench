"""Benchmark suites, task models and evaluators."""

from leftover_bench.benchmarks.evaluators import EVALUATORS, evaluate, register
from leftover_bench.benchmarks.models import BenchmarkSuite, BenchmarkTask, EvalResult
from leftover_bench.benchmarks.registry import all_tasks, get_suite, load_suites

__all__ = [
    "EVALUATORS",
    "BenchmarkSuite",
    "BenchmarkTask",
    "EvalResult",
    "all_tasks",
    "evaluate",
    "get_suite",
    "load_suites",
    "register",
]
