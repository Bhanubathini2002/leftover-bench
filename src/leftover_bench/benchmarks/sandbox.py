"""Timeout-bounded subprocess execution for code-synthesis grading.

This is *process-level* isolation only (separate interpreter, isolated mode, scrubbed
environment, temp working directory, POSIX resource limits). It is NOT a security
sandbox against hostile code - see SECURITY.md and the container-sandbox roadmap issue.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass
class SandboxResult:
    ok: bool
    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool


def _limits() -> None:  # pragma: no cover - runs in the child process
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
        mem = 512 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
        resource.setrlimit(resource.RLIMIT_FSIZE, (10 * 1024 * 1024, 10 * 1024 * 1024))
    except Exception:
        pass


def run_python(source: str, timeout: float = 10.0) -> SandboxResult:
    with tempfile.TemporaryDirectory(prefix="lb-sandbox-") as tmp:
        script = Path(tmp) / "candidate.py"
        script.write_text(source, encoding="utf-8")
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONHASHSEED": "0", "PYTHONIOENCODING": "utf-8"}
        if os.name == "nt":  # pragma: no cover
            env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", "")
        try:
            proc = subprocess.run(
                [sys.executable, "-I", str(script)],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
                preexec_fn=_limits if os.name == "posix" else None,  # noqa: PLW1509
            )
        except subprocess.TimeoutExpired as exc:
            return SandboxResult(False, None, _s(exc.stdout), _s(exc.stderr), True)
        return SandboxResult(proc.returncode == 0, proc.returncode, proc.stdout[-4000:], proc.stderr[-4000:], False)


def _s(value: bytes | str | None) -> str:
    if value is None:
        return ""
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else value
