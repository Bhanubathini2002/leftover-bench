from __future__ import annotations

import json

import httpx
import pytest

from leftover_bench.providers import (
    AnthropicProvider,
    MockProvider,
    OpenAICompatibleProvider,
    ProviderError,
    get_provider,
)


def openai_handler(captured: dict):
    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "Answer: 42"}}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 500},
            },
        )

    return handler


def test_openai_compatible_request_and_parse():
    cap: dict = {}
    p = OpenAICompatibleProvider(
        "gpt-4o-mini",
        api_key="sk-test",
        base_url="https://api.x.ai/v1/",
        transport=httpx.MockTransport(openai_handler(cap)),
    )
    c = p.complete("hi", system="be brief", max_tokens=77)
    assert cap["url"] == "https://api.x.ai/v1/chat/completions"
    assert cap["headers"]["authorization"] == "Bearer sk-test"
    assert cap["body"]["max_tokens"] == 77 and cap["body"]["temperature"] == 0.0
    assert cap["body"]["messages"][0] == {"role": "system", "content": "be brief"}
    assert c.text == "Answer: 42" and c.prompt_tokens == 1000 and c.completion_tokens == 500
    assert c.cost_usd == pytest.approx((1000 * 0.15 + 500 * 0.60) / 1e6)
    assert c.latency_ms >= 0 and c.total_tokens == 1500


async def test_openai_async():
    cap: dict = {}
    p = OpenAICompatibleProvider("gpt-4o", async_transport=httpx.MockTransport(openai_handler(cap)))
    c = await p.acomplete("hi")
    assert c.text == "Answer: 42" and "authorization" not in cap["headers"]


def test_openai_http_error_and_malformed():
    p = OpenAICompatibleProvider("m", transport=httpx.MockTransport(lambda r: httpx.Response(429, text="slow")))
    with pytest.raises(ProviderError, match="429"):
        p.complete("x")
    p2 = OpenAICompatibleProvider("m", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    with pytest.raises(ProviderError, match="malformed"):
        p2.complete("x")


def anthropic_handler(cap: dict):
    def handler(request: httpx.Request) -> httpx.Response:
        cap["url"] = str(request.url)
        cap["headers"] = dict(request.headers)
        cap["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": "Hello"}, {"type": "text", "text": " world"}],
                "usage": {"input_tokens": 10, "output_tokens": 2},
            },
        )

    return handler


def test_anthropic_request_and_parse():
    cap: dict = {}
    p = AnthropicProvider("claude-sonnet-4", api_key="ak", transport=httpx.MockTransport(anthropic_handler(cap)))
    c = p.complete("hi", system="sys", max_tokens=50)
    assert cap["url"] == "https://api.anthropic.com/v1/messages"
    assert cap["headers"]["x-api-key"] == "ak" and cap["headers"]["anthropic-version"]
    assert cap["body"]["system"] == "sys" and cap["body"]["max_tokens"] == 50
    assert c.text == "Hello world" and (c.prompt_tokens, c.completion_tokens) == (10, 2)
    assert c.cost_usd == pytest.approx((10 * 3 + 2 * 15) / 1e6)


async def test_anthropic_async_and_errors():
    cap: dict = {}
    p = AnthropicProvider("claude-haiku", async_transport=httpx.MockTransport(anthropic_handler(cap)))
    assert (await p.acomplete("x")).text == "Hello world"
    bad = AnthropicProvider("c", transport=httpx.MockTransport(lambda r: httpx.Response(500, text="boom")))
    with pytest.raises(ProviderError):
        bad.complete("x")


def test_mock_is_deterministic_and_respects_max_tokens():
    a, b = MockProvider("mock-mid"), MockProvider("mock-mid")
    prompts = [f"prompt {i}" for i in range(5)]
    assert [a.complete(p).text for p in prompts] == [b.complete(p).text for p in prompts]
    c = MockProvider("mock-oracle").complete("x" * 400, max_tokens=5)
    assert c.completion_tokens <= 5
    assert MockProvider("mock-85").accuracy == 0.85
    assert MockProvider("mock-lazy").complete("anything").text == "ok"


async def test_default_async_wrapper():
    c = await MockProvider().acomplete("hello")
    assert c.provider == "mock"


def test_factory():
    assert isinstance(get_provider("mock", "mock-oracle"), MockProvider)
    xai = get_provider("xai", "grok-3-mini", api_key="k")
    assert isinstance(xai, OpenAICompatibleProvider) and xai.base_url == "https://api.x.ai/v1"
    assert xai.name == "xai"
    assert get_provider("ollama", "llama3").base_url.startswith("http://localhost:11434")
    assert get_provider("openai", "m", base_url="http://vllm:8000/v1").base_url == "http://vllm:8000/v1"
    assert isinstance(get_provider("anthropic", "claude-opus-4"), AnthropicProvider)
    with pytest.raises(ValueError):
        get_provider("nope", "m")
