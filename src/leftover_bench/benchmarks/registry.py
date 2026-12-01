"""Load benchmark suites from JSONL data files.

Each file in ``benchmarks/data`` is JSONL: the first line is the suite header
(``{"suite": {...}}``) and every following line is a task. Extra directories can be
added with the ``LEFTOVER_BENCH_SUITES`` env var (os.pathsep-separated), which is how
coordinators load *private* canary packs.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

from leftover_bench.benchmarks.evaluators import get_evaluator
from leftover_bench.benchmarks.models import BenchmarkSuite, BenchmarkTask

DATA_DIR = Path(__file__).parent / "data"


def load_suite_file(path: Path) -> BenchmarkSuite:
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not lines:
        raise ValueError(f"{path} is empty")
    header = json.loads(lines[0])["suite"]
    tasks = []
    seen: set[str] = set()
    for n, line in enumerate(lines[1:], start=2):
        raw = json.loads(line)
        raw.setdefault("suite", header["id"])
        task = BenchmarkTask.model_validate(raw)
        if task.id in seen:
            raise ValueError(f"{path}:{n}: duplicate task id {task.id}")
        get_evaluator(task.grader)  # fail fast on typos
        seen.add(task.id)
        tasks.append(task)
    return BenchmarkSuite(**header, tasks=tasks)


def _dirs() -> list[Path]:
    dirs = [DATA_DIR]
    extra = os.environ.get("LEFTOVER_BENCH_SUITES")
    if extra:
        dirs += [Path(p) for p in extra.split(os.pathsep) if p]
    return dirs


@lru_cache(maxsize=4)
def _load_all(key: tuple[str, ...]) -> dict[str, BenchmarkSuite]:
    suites: dict[str, BenchmarkSuite] = {}
    for d in map(Path, key):
        for path in sorted(d.glob("*.jsonl")):
            suite = load_suite_file(path)
            suites[suite.id] = suite
    return suites


def load_suites() -> dict[str, BenchmarkSuite]:
    return _load_all(tuple(str(d) for d in _dirs()))


def get_suite(suite_id: str) -> BenchmarkSuite:
    suites = load_suites()
    if suite_id not in suites:
        raise KeyError(f"unknown suite {suite_id!r}; available: {sorted(suites)}")
    return suites[suite_id]


def all_tasks(include_canary: bool = True) -> list[BenchmarkTask]:
    return [t for s in load_suites().values() if include_canary or s.kind != "canary" for t in s.tasks]
