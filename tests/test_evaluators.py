from __future__ import annotations

import pytest

from leftover_bench.benchmarks.evaluators import (
    EVALUATORS,
    check_constraint,
    evaluate,
    extract_answer,
    extract_code,
    get_evaluator,
    normalize,
    parse_number,
    register,
)
from leftover_bench.benchmarks.models import BenchmarkTask


def task(grader: str, answer=None, **cfg) -> BenchmarkTask:
    return BenchmarkTask(id="t", suite="s", prompt="p", grader=grader, answer=answer, grader_config=cfg)


def test_extract_answer_prefers_last_answer_line():
    out = "Answer: 3\nwait, recompute...\n**Final Answer:** 42"
    assert extract_answer(out) == "42"
    assert extract_answer("just\n  the last line  ") == "the last line"
    assert extract_answer("") == ""


def test_normalize_and_parse_number():
    assert normalize("  The Carol. ") == "carol"
    assert normalize(r"\boxed{Sunday}") == "sunday"
    assert parse_number("so the total is 1,060.") == 1060
    assert parse_number("probability 1/6") == pytest.approx(1 / 6)
    assert parse_number("-3.5 degrees") == -3.5
    assert parse_number("no digits") is None


def test_numeric_grader():
    t = task("numeric", 89)
    assert evaluate(t, "Fibonacci...\nAnswer: 89").passed
    assert not evaluate(t, "Answer: 88").passed
    assert evaluate(task("numeric", "1/3", tolerance=1e-3), "Answer: 0.3333").passed
    assert not evaluate(t, "Answer: unknown").passed


def test_exact_and_normalized_graders():
    assert evaluate(task("exact", "TOKEN", whole_output=True), "TOKEN\n").passed
    assert not evaluate(task("exact", "TOKEN", whole_output=True), "token").passed
    assert evaluate(task("normalized", "Carol"), "Answer: carol.").passed
    assert evaluate(task("normalized", ["1/6", "one sixth"]), "Answer: One sixth").passed
    assert not evaluate(task("normalized", "Carol"), "Answer: Dave").passed


def test_extract_code_picks_longest_fence():
    out = "```python\nx=1\n```\ntext\n```python\ndef f():\n    return 2\n```"
    assert "def f" in extract_code(out)
    assert extract_code("def g(): pass") == "def g(): pass"


def test_python_tests_pass_partial_and_errors():
    t = task("python_tests", tests=["assert add(1, 2) == 3", "assert add(-1, 1) == 0", "assert add(2, 2) == 5"])
    r = evaluate(t, "```python\ndef add(a, b):\n    return a + b\n```")
    assert not r.passed and r.score == pytest.approx(2 / 3, abs=1e-3)
    assert r.details["tests_passed"] == 2
    ok = evaluate(task("python_tests", tests=["assert add(1, 2) == 3"]), "def add(a, b): return a + b")
    assert ok.passed and ok.score == 1.0
    bad = evaluate(t, "def add(a, b) return")  # syntax error
    assert not bad.passed and bad.score == 0.0


def test_python_tests_timeout_is_enforced():
    t = task("python_tests", tests=["assert True"], timeout=1)
    r = evaluate(t, "while True:\n    pass")
    assert not r.passed and r.details["timed_out"]


def test_python_tests_no_env_leak(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    t = task("python_tests", tests=["import os; assert 'OPENAI_API_KEY' not in os.environ"])
    assert evaluate(t, "x = 1").passed


@pytest.mark.parametrize(
    ("constraint", "output", "ok"),
    [
        ({"type": "word_count", "min": 2, "max": 3}, "one two three", True),
        ({"type": "word_count", "exact": 2}, "one two three", False),
        ({"type": "line_count", "exact": 2}, "a\n\nb", True),
        ({"type": "char_count", "max": 3}, "abcd", False),
        ({"type": "contains", "values": ["Foo"], "case_insensitive": True}, "foo bar", True),
        ({"type": "contains", "values": ["foo", "baz"]}, "foo bar", False),
        ({"type": "not_contains", "values": ["z"]}, "lazy", False),
        ({"type": "regex", "pattern": r"^\d{4}$"}, "2027", True),
        ({"type": "regex", "pattern": r"[!?]", "negate": True}, "hello!", False),
        ({"type": "starts_with", "value": "Hi"}, "Hi there", True),
        ({"type": "ends_with", "value": "!"}, "done.", False),
        ({"type": "lowercase"}, "all lower", True),
        ({"type": "uppercase"}, "NOT all", False),
        ({"type": "each_line_regex", "pattern": "- [a-z]+"}, "- a\n- b", True),
        ({"type": "each_line_regex", "pattern": "- [a-z]+"}, "- a\nB", False),
    ],
)
def test_constraints(constraint, output, ok):
    assert check_constraint(constraint, output)[0] is ok


def test_json_schema_constraint():
    schema = {
        "type": "object",
        "required": ["a"],
        "additionalProperties": False,
        "properties": {"a": {"type": "integer", "minimum": 0}, "b": {"type": "array", "maxItems": 1}},
    }
    c = {"type": "json_schema", "schema": schema}
    assert check_constraint(c, '{"a": 1}')[0]
    assert not check_constraint(c, '{"a": -1}')[0]
    assert not check_constraint(c, '{"a": true}')[0]  # bool is not an integer
    assert not check_constraint(c, '{"a": 1, "c": 2}')[0]
    assert not check_constraint(c, '{"a": 1, "b": [1, 2]}')[0]
    assert not check_constraint(c, "not json")[0]
    assert check_constraint({**c, "allow_fence": True}, '```json\n{"a": 2}\n```')[0]


def test_constraints_grader_partial_score():
    t = task("constraints", constraints=[{"type": "lowercase"}, {"type": "word_count", "exact": 1}])
    r = evaluate(t, "two words")
    assert not r.passed and r.score == 0.5


def test_unknown_constraint_and_evaluator():
    with pytest.raises(ValueError):
        check_constraint({"type": "nope"}, "x")
    with pytest.raises(KeyError):
        get_evaluator("does-not-exist")


def test_register_custom_evaluator():
    @register("always_pass_test_only")
    def _always(task, output):
        from leftover_bench.benchmarks.models import EvalResult

        return EvalResult(task_id=task.id, passed=True, score=1.0)

    try:
        assert evaluate(task("always_pass_test_only"), "").passed
        with pytest.raises(ValueError):
            register("always_pass_test_only")(_always)
    finally:
        EVALUATORS.pop("always_pass_test_only")
