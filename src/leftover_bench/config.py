"""Contributor configuration (``~/.leftover-bench/config.json``)."""

from __future__ import annotations

import contextlib
import json
import os
from datetime import date
from pathlib import Path

from pydantic import BaseModel, Field

DEFAULT_CONFIG_PATH = Path(os.environ.get("LEFTOVER_BENCH_HOME", Path.home() / ".leftover-bench")) / "config.json"


class ContributorConfig(BaseModel):
    provider: str = "mock"
    model: str = "mock-oracle"
    base_url: str | None = None
    api_key_env: str | None = Field(
        default=None, description="Name of the env var holding the provider API key (never the key itself)."
    )
    max_tokens: int = 200_000
    max_usd: float = 2.0
    coordinator_url: str = "http://127.0.0.1:8787"
    contributor_name: str = "anonymous"
    contributor_email: str | None = None
    coordinator_api_key: str | None = None
    reset_day_of_month: int | None = Field(default=None, ge=1, le=31)
    reset_schedule: str = "monthly"

    def days_until_reset(self, today: date | None = None) -> int | None:
        if self.reset_day_of_month is None:
            return None
        today = today or date.today()
        day = self.reset_day_of_month
        if today.day < day:
            target = _safe_date(today.year, today.month, day)
        else:
            year, month = (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
            target = _safe_date(year, month, day)
        return (target - today).days

    def provider_api_key(self) -> str | None:
        return os.environ.get(self.api_key_env) if self.api_key_env else None


def _safe_date(year: int, month: int, day: int) -> date:
    for d in range(day, 27, -1):
        try:
            return date(year, month, d)
        except ValueError:
            continue
    return date(year, month, min(day, 28))


def load_config(path: Path | None = None) -> ContributorConfig:
    path = Path(path or DEFAULT_CONFIG_PATH)
    if not path.exists():
        return ContributorConfig()
    return ContributorConfig.model_validate(json.loads(path.read_text(encoding="utf-8")))


def save_config(config: ContributorConfig, path: Path | None = None) -> Path:
    path = Path(path or DEFAULT_CONFIG_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(config.model_dump_json(indent=2), encoding="utf-8")
    with contextlib.suppress(OSError):  # best effort; no-op on Windows
        os.chmod(path, 0o600)
    return path
