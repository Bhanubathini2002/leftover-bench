"""Model provider adapters and a small factory."""

from __future__ import annotations

from leftover_bench.payouts.pricing import PricingTable
from leftover_bench.providers.anthropic import AnthropicProvider
from leftover_bench.providers.base import Completion, Provider, ProviderError
from leftover_bench.providers.mock import MockProvider
from leftover_bench.providers.openai import KNOWN_BASE_URLS, OpenAICompatibleProvider

PROVIDERS = ["mock", "openai", "anthropic", *sorted(k for k in KNOWN_BASE_URLS if k != "openai")]


def get_provider(
    name: str,
    model: str,
    api_key: str | None = None,
    base_url: str | None = None,
    pricing: PricingTable | None = None,
) -> Provider:
    """Build a provider. OpenAI-compatible hosts (xai, openrouter, groq, ...) are aliases."""
    name = name.lower()
    if name == "mock":
        return MockProvider(model, pricing=pricing)
    if name == "anthropic":
        return AnthropicProvider(model, api_key=api_key, base_url=base_url, pricing=pricing)
    if name in KNOWN_BASE_URLS:
        provider = OpenAICompatibleProvider(
            model, api_key=api_key, base_url=base_url or KNOWN_BASE_URLS[name], pricing=pricing
        )
        provider.name = name
        return provider
    raise ValueError(f"unknown provider {name!r}; choose from {PROVIDERS}")


__all__ = [
    "PROVIDERS",
    "AnthropicProvider",
    "Completion",
    "MockProvider",
    "OpenAICompatibleProvider",
    "Provider",
    "ProviderError",
    "get_provider",
]
