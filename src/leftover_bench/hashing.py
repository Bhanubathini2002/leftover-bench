"""Hashing helpers used for prompt/result integrity and API-key storage."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def sha256_text(text: str) -> str:
    """Return the hex SHA-256 of a UTF-8 string."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_json(obj: Any) -> str:
    """Canonical (sorted, compact) JSON hash, stable across processes."""
    return sha256_text(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False))


def estimate_tokens(text: str) -> int:
    """Cheap, provider-agnostic token estimate (~4 chars per token, minimum 1)."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)
