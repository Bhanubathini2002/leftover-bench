"""Anthropic Messages API adapter (plain httpx, no SDK dependency)."""

from __future__ import annotations

import time
from typing import Any

import httpx

from leftover_bench.payouts.pricing import PricingTable
from leftover_bench.providers.base import Completion, Provider, ProviderError

ANTHROPIC_VERSION = "2023-06-01"


class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(
        self,
        model: str,
        api_key: str | None = None,
        base_url: str | None = None,
        pricing: PricingTable | None = None,
        timeout: float = 120.0,
        transport: httpx.BaseTransport | None = None,
        async_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(model, pricing)
        self.base_url = (base_url or "https://api.anthropic.com/v1").rstrip("/")
        self._headers = {
            "content-type": "application/json",
            "anthropic-version": ANTHROPIC_VERSION,
            **({"x-api-key": api_key} if api_key else {}),
        }
        self._timeout = timeout
        self._client = httpx.Client(headers=self._headers, timeout=timeout, transport=transport)
        self._async_transport = async_transport

    def _payload(self, prompt: str, system: str | None, max_tokens: int, temperature: float) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system:
            body["system"] = system
        return body

    def _parse(self, data: dict[str, Any], latency_ms: float) -> Completion:
        if "content" not in data:
            raise ProviderError(f"malformed response: {str(data)[:300]}")
        text = "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
        usage = data.get("usage") or {}
        pt = int(usage.get("input_tokens", 0))
        ct = int(usage.get("output_tokens", 0))
        return Completion(text, pt, ct, latency_ms, self.cost(pt, ct), self.model, self.name, data)

    def complete(
        self, prompt: str, *, system: str | None = None, max_tokens: int = 1024, temperature: float = 0.0
    ) -> Completion:
        start = time.perf_counter()
        try:
            resp = self._client.post(
                f"{self.base_url}/messages", json=self._payload(prompt, system, max_tokens, temperature)
            )
        except httpx.HTTPError as exc:
            raise ProviderError(f"request failed: {exc}") from exc
        if resp.status_code >= 400:
            raise ProviderError(f"HTTP {resp.status_code}: {resp.text[:300]}")
        return self._parse(resp.json(), (time.perf_counter() - start) * 1000)

    async def acomplete(
        self, prompt: str, *, system: str | None = None, max_tokens: int = 1024, temperature: float = 0.0
    ) -> Completion:
        start = time.perf_counter()
        async with httpx.AsyncClient(
            headers=self._headers, timeout=self._timeout, transport=self._async_transport
        ) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/messages", json=self._payload(prompt, system, max_tokens, temperature)
                )
            except httpx.HTTPError as exc:
                raise ProviderError(f"request failed: {exc}") from exc
        if resp.status_code >= 400:
            raise ProviderError(f"HTTP {resp.status_code}: {resp.text[:300]}")
        return self._parse(resp.json(), (time.perf_counter() - start) * 1000)

    def close(self) -> None:
        self._client.close()
