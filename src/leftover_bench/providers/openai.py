"""OpenAI-compatible Chat Completions adapter.

Works with any server that speaks ``POST {base_url}/chat/completions``: OpenAI, xAI (Grok),
OpenRouter, Together, Groq, Fireworks, DeepInfra, and local Ollama / vLLM / llama.cpp.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from leftover_bench.payouts.pricing import PricingTable
from leftover_bench.providers.base import Completion, Provider, ProviderError

KNOWN_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "xai": "https://api.x.ai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "together": "https://api.together.xyz/v1",
    "groq": "https://api.groq.com/openai/v1",
    "ollama": "http://localhost:11434/v1",
    "vllm": "http://localhost:8000/v1",
}


class OpenAICompatibleProvider(Provider):
    name = "openai"

    def __init__(
        self,
        model: str,
        api_key: str | None = None,
        base_url: str | None = None,
        pricing: PricingTable | None = None,
        timeout: float = 120.0,
        transport: httpx.BaseTransport | None = None,
        async_transport: httpx.AsyncBaseTransport | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(model, pricing)
        self.base_url = (base_url or KNOWN_BASE_URLS["openai"]).rstrip("/")
        headers = {"Content-Type": "application/json", **(extra_headers or {})}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._headers = headers
        self._timeout = timeout
        self._client = httpx.Client(headers=headers, timeout=timeout, transport=transport)
        self._async_transport = async_transport

    def _payload(self, prompt: str, system: str | None, max_tokens: int, temperature: float) -> dict[str, Any]:
        messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        return {"model": self.model, "messages": messages, "max_tokens": max_tokens, "temperature": temperature}

    def _parse(self, data: dict[str, Any], latency_ms: float) -> Completion:
        try:
            text = data["choices"][0]["message"].get("content") or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"malformed response: {str(data)[:300]}") from exc
        usage = data.get("usage") or {}
        pt = int(usage.get("prompt_tokens", 0))
        ct = int(usage.get("completion_tokens", 0))
        return Completion(text, pt, ct, latency_ms, self.cost(pt, ct), self.model, self.name, data)

    def complete(
        self, prompt: str, *, system: str | None = None, max_tokens: int = 1024, temperature: float = 0.0
    ) -> Completion:
        start = time.perf_counter()
        try:
            resp = self._client.post(
                f"{self.base_url}/chat/completions", json=self._payload(prompt, system, max_tokens, temperature)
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
                    f"{self.base_url}/chat/completions",
                    json=self._payload(prompt, system, max_tokens, temperature),
                )
            except httpx.HTTPError as exc:
                raise ProviderError(f"request failed: {exc}") from exc
        if resp.status_code >= 400:
            raise ProviderError(f"HTTP {resp.status_code}: {resp.text[:300]}")
        return self._parse(resp.json(), (time.perf_counter() - start) * 1000)

    def close(self) -> None:
        self._client.close()
