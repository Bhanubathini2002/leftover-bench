"""Pluggable evaluator registry.

An evaluator is ``fn(task, output) -> EvalResult``. Register new ones with
``@register("name")`` and reference them from a task's ``grader`` field.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable
from fractions import Fraction
from typing import Any

from leftover_bench.benchmarks.models import BenchmarkTask, EvalResult
from leftover_bench.benchmarks.sandbox import run_python

Evaluator = Callable[[BenchmarkTask, str], EvalResult]
EVALUATORS: dict[str, Evaluator] = {}


def register(name: str) -> Callable[[Evaluator], Evaluator]:
    def deco(fn: Evaluator) -> Evaluator:
        if name in EVALUATORS:
            raise ValueError(f"evaluator {name!r} already registered")
        EVALUATORS[name] = fn
        return fn

    return deco


def get_evaluator(name: str) -> Evaluator:
    try:
        return EVALUATORS[name]
    except KeyError as exc:
        raise KeyError(f"unknown evaluator {name!r}; known: {sorted(EVALUATORS)}") from exc


def evaluate(task: BenchmarkTask, output: str) -> EvalResult:
    return get_evaluator(task.grader)(task, output or "")


# ---------------------------------------------------------------- helpers
_ANSWER_RE = re.compile(r"(?im)^\s*\**\s*(?:final\s+)?answer\s*\**\s*[:：]\s*(.+?)\s*$")


def extract_answer(output: str) -> str:
    """Return the text after the last 'Answer:' line, else the last non-empty line."""
    matches = _ANSWER_RE.findall(output or "")
    if matches:
        return matches[-1].strip().strip("*").strip()
    lines = [ln.strip() for ln in (output or "").strip().splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", str(text)).lower()
    text = re.sub(r"\\boxed\{(.*?)\}", r"\1", text)
    text = re.sub(r"[`*_$\"'.,;:!?()\[\]{}]", " ", text)
    text = re.sub(r"^(the|a|an)\s+", "", text.strip())
    return re.sub(r"\s+", " ", text).strip()


_NUM_RE = re.compile(r"-?\d[\d,]*(?:\.\d+)?(?:/\d+)?|-?\.\d+")


def parse_number(text: str) -> float | None:
    found = _NUM_RE.findall(text.replace("\u2212", "-"))
    if not found:
        return None
    raw = found[-1].replace(",", "")
    try:
        return float(Fraction(raw)) if "/" in raw else float(raw)
    except (ValueError, ZeroDivisionError):
        return None


def _result(task: BenchmarkTask, passed: bool, **details: Any) -> EvalResult:
    return EvalResult(task_id=task.id, passed=passed, score=1.0 if passed else 0.0, details=details)


# ---------------------------------------------------------------- answer graders
@register("exact")
def exact(task: BenchmarkTask, output: str) -> EvalResult:
    got = extract_answer(output) if not task.grader_config.get("whole_output") else output.strip()
    return _result(task, got == str(task.answer).strip(), got=got[:200])


@register("normalized")
def normalized(task: BenchmarkTask, output: str) -> EvalResult:
    got = extract_answer(output) if not task.grader_config.get("whole_output") else output
    answers = task.answer if isinstance(task.answer, list) else [task.answer]
    ok = normalize(got) in {normalize(a) for a in answers}
    return _result(task, ok, got=got[:200])


@register("numeric")
def numeric(task: BenchmarkTask, output: str) -> EvalResult:
    got = parse_number(extract_answer(output))
    tol = float(task.grader_config.get("tolerance", 1e-6))
    expected = float(Fraction(str(task.answer)))
    ok = got is not None and abs(got - expected) <= tol * max(1.0, abs(expected))
    return _result(task, ok, got=got, expected=expected)


# ---------------------------------------------------------------- code
_FENCE_RE = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.S | re.I)


def extract_code(output: str) -> str:
    blocks = _FENCE_RE.findall(output or "")
    return max(blocks, key=len) if blocks else (output or "")


@register("python_tests")
def python_tests(task: BenchmarkTask, output: str) -> EvalResult:
    code = extract_code(output)
    tests = task.grader_config.get("tests", [])
    timeout = float(task.grader_config.get("timeout", 10))
    harness = [code, "", "_lb_passed = 0"]
    for i, test in enumerate(tests):
        harness.append(
            f"try:\n    {test}\n    _lb_passed += 1\nexcept Exception as _e:\n"
            f"    print('FAIL {i}:', type(_e).__name__, _e)"
        )
    harness.append(f"print('LB_RESULT', _lb_passed, {len(tests)})")
    res = run_python("\n".join(harness), timeout=timeout)
    passed_n = 0
    for line in res.stdout.splitlines():
        if line.startswith("LB_RESULT"):
            passed_n = int(line.split()[1])
    total = max(1, len(tests))
    score = passed_n / total if not res.timed_out else 0.0
    return EvalResult(
        task_id=task.id,
        passed=bool(tests) and passed_n == len(tests) and not res.timed_out,
        score=round(score, 4),
        details={
            "tests_passed": passed_n,
            "tests_total": len(tests),
            "timed_out": res.timed_out,
            "stderr": res.stderr[-500:],
        },
    )


# ---------------------------------------------------------------- instruction following
def _validate_schema(value: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    """Tiny JSON-schema subset validator (type, required, properties, enum, items, min/max)."""
    errors: list[str] = []
    types = {
        "object": dict,
        "array": list,
        "string": str,
        "boolean": bool,
        "integer": int,
        "number": (int, float),
        "null": type(None),
    }
    t = schema.get("type")
    if t:
        py = types[t]
        bad = not isinstance(value, py) or (t in {"integer", "number"} and isinstance(value, bool))
        if bad:
            return [f"{path}: expected {t}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: not in enum")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}: missing {key}")
        props = schema.get("properties", {})
        for key, sub in props.items():
            if key in value:
                errors += _validate_schema(value[key], sub, f"{path}.{key}")
        if schema.get("additionalProperties") is False:
            extra = set(value) - set(props)
            if extra:
                errors.append(f"{path}: unexpected keys {sorted(extra)}")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{path}: too few items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path}: too many items")
        if "items" in schema:
            for i, item in enumerate(value):
                errors += _validate_schema(item, schema["items"], f"{path}[{i}]")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: string too short")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path}: string too long")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: below minimum")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: above maximum")
    return errors


def _strip_json_fence(text: str) -> str:
    m = re.search(r"```(?:json)?\s*\n(.*?)```", text, re.S)
    return m.group(1) if m else text


def _count_ok(n: int, c: dict[str, Any]) -> bool:
    if "exact" in c and n != c["exact"]:
        return False
    if "min" in c and n < c["min"]:
        return False
    return not ("max" in c and n > c["max"])


def check_constraint(c: dict[str, Any], output: str) -> tuple[bool, str]:
    kind = c["type"]
    text = output.strip()
    ci = c.get("case_insensitive", False)
    hay = text.lower() if ci else text
    if kind == "json_schema":
        try:
            value = json.loads(_strip_json_fence(text) if c.get("allow_fence") else text)
        except json.JSONDecodeError as exc:
            return False, f"invalid JSON: {exc.msg}"
        errs = _validate_schema(value, c["schema"])
        return not errs, "; ".join(errs[:5])
    if kind == "word_count":
        n = len(re.findall(r"\b[\w'-]+\b", text))
        return _count_ok(n, c), f"words={n}"
    if kind == "line_count":
        n = len([ln for ln in text.splitlines() if ln.strip()])
        return _count_ok(n, c), f"lines={n}"
    if kind == "char_count":
        return _count_ok(len(text), c), f"chars={len(text)}"
    if kind in {"contains", "not_contains"}:
        values = c["values"]
        found = [v for v in values if (v.lower() if ci else v) in hay]
        if kind == "contains":
            return len(found) == len(values), f"missing={[v for v in values if v not in found]}"
        return not found, f"forbidden_present={found}"
    if kind == "regex":
        flags = re.I if ci else 0
        if c.get("multiline"):
            flags |= re.M
        ok = re.search(c["pattern"], text, flags) is not None
        return (not ok if c.get("negate") else ok), c["pattern"]
    if kind == "starts_with":
        return hay.startswith(c["value"].lower() if ci else c["value"]), c["value"]
    if kind == "ends_with":
        return hay.endswith(c["value"].lower() if ci else c["value"]), c["value"]
    if kind == "lowercase":
        return text == text.lower(), "lowercase"
    if kind == "uppercase":
        return text == text.upper(), "uppercase"
    if kind == "each_line_regex":
        lines = [ln for ln in text.splitlines() if ln.strip()]
        bad = [ln for ln in lines if not re.fullmatch(c["pattern"], ln.strip())]
        return not bad and bool(lines), f"bad_lines={len(bad)}"
    raise ValueError(f"unknown constraint type {kind!r}")


@register("constraints")
def constraints(task: BenchmarkTask, output: str) -> EvalResult:
    checks = task.grader_config.get("constraints", [])
    results = []
    for c in checks:
        ok, why = check_constraint(c, output)
        results.append({"type": c["type"], "ok": ok, "detail": why})
    n_ok = sum(r["ok"] for r in results)
    total = max(1, len(results))
    return EvalResult(
        task_id=task.id,
        passed=bool(results) and n_ok == len(results),
        score=round(n_ok / total, 4),
        details={"constraints": results},
    )
