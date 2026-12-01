"""Core benchmark data models."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from leftover_bench.hashing import sha256_text

SuiteKind = Literal["reasoning", "code", "instruction", "canary"]

REASONING_SUFFIX = "\n\nThink step by step if helpful, then finish with a final line of the form 'Answer: <answer>'."


class BenchmarkTask(BaseModel):
    """A single gradable task. ``grader`` names an evaluator in the registry."""

    id: str
    suite: str
    prompt: str
    grader: str
    answer: Any | None = None
    grader_config: dict[str, Any] = Field(default_factory=dict)
    system: str | None = None
    max_tokens: int = 1024
    tags: list[str] = Field(default_factory=list)
    difficulty: Literal["easy", "medium", "hard"] = "medium"
    reference_output: str | None = Field(
        default=None, description="A known-good output; used by the mock provider and by self-tests."
    )

    def rendered_prompt(self) -> str:
        cfg = self.grader_config
        if self.grader in {"exact", "numeric", "normalized"} and not (cfg.get("raw_prompt") or cfg.get("whole_output")):
            return self.prompt + REASONING_SUFFIX
        return self.prompt

    @property
    def prompt_sha256(self) -> str:
        return sha256_text((self.system or "") + "\x00" + self.rendered_prompt())

    def public_view(self) -> dict[str, Any]:
        """What a worker is allowed to see: never the answer or grader config."""
        return {
            "prompt": self.rendered_prompt(),
            "system": self.system,
            "max_tokens": self.max_tokens,
            "prompt_sha256": self.prompt_sha256,
        }


class BenchmarkSuite(BaseModel):
    id: str
    name: str
    kind: SuiteKind
    description: str = ""
    version: str = "0.1.0"
    tasks: list[BenchmarkTask] = Field(default_factory=list)

    def get(self, task_id: str) -> BenchmarkTask:
        for task in self.tasks:
            if task.id == task_id:
                return task
        raise KeyError(task_id)

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "description": self.description,
            "version": self.version,
            "num_tasks": len(self.tasks),
        }


class EvalResult(BaseModel):
    task_id: str
    passed: bool
    score: float = Field(ge=0.0, le=1.0)
    details: dict[str, Any] = Field(default_factory=dict)
