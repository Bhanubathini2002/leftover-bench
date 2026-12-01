from __future__ import annotations

import json

import pytest

from leftover_bench.benchmarks import all_tasks, evaluate, get_suite, load_suites
from leftover_bench.benchmarks.registry import _load_all
from leftover_bench.providers import MockProvider

EXPECTED = {"frontier-reasoning", "code-synthesis", "instruction-following", "canary-suite"}


def test_all_starter_suites_load():
    suites = load_suites()
    assert set(suites) >= EXPECTED
    assert get_suite("canary-suite").kind == "canary"
    ids = [t.id for t in all_tasks()]
    assert len(ids) == len(set(ids)), "task ids must be globally unique"
    assert len(get_suite("frontier-reasoning").tasks) >= 20


@pytest.mark.parametrize("task", all_tasks(), ids=lambda t: t.id)
def test_reference_outputs_pass(task):
    """Every bundled task must be solvable: its reference output passes its own grader."""
    assert task.reference_output, f"{task.id} needs a reference_output"
    result = evaluate(task, task.reference_output)
    assert result.passed, (task.id, result.details)


@pytest.mark.parametrize("task", all_tasks(), ids=lambda t: t.id)
def test_wrong_outputs_fail(task):
    assert not evaluate(task, "I refuse.\nAnswer: 999999999").passed


def test_public_view_never_leaks_answers():
    for t in all_tasks():
        view = json.dumps(t.public_view())
        assert "reference_output" not in view and "grader_config" not in view
        if t.grader == "python_tests":
            for test in t.grader_config["tests"]:
                assert test not in view


def test_mock_models_behave_as_documented():
    suite = get_suite("canary-suite")
    oracle, lazy = MockProvider("mock-oracle"), MockProvider("mock-lazy")
    for t in suite.tasks:
        assert evaluate(t, oracle.complete(t.rendered_prompt()).text).passed
        assert not evaluate(t, lazy.complete(t.rendered_prompt()).text).passed


def test_unknown_suite():
    with pytest.raises(KeyError):
        get_suite("nope")


def test_extra_suite_dir(tmp_path, monkeypatch):
    path = tmp_path / "private-canaries.jsonl"
    path.write_text(
        json.dumps({"suite": {"id": "private-canary", "name": "P", "kind": "canary"}})
        + "\n"
        + json.dumps(
            {
                "id": "pc-1",
                "prompt": "Say X",
                "grader": "exact",
                "answer": "X",
                "grader_config": {"whole_output": True},
                "reference_output": "X",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("LEFTOVER_BENCH_SUITES", str(tmp_path))
    _load_all.cache_clear()
    try:
        assert get_suite("private-canary").tasks[0].id == "pc-1"
    finally:
        monkeypatch.delenv("LEFTOVER_BENCH_SUITES")
        _load_all.cache_clear()


def test_duplicate_ids_rejected(tmp_path):
    from leftover_bench.benchmarks.registry import load_suite_file

    p = tmp_path / "dup.jsonl"
    row = json.dumps({"id": "a", "prompt": "p", "grader": "exact", "answer": "x"})
    p.write_text(json.dumps({"suite": {"id": "d", "name": "D", "kind": "reasoning"}}) + f"\n{row}\n{row}\n")
    with pytest.raises(ValueError, match="duplicate"):
        load_suite_file(p)
