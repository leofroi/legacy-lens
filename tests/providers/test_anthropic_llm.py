"""ClaudeClient against a mocked HTTP transport: no real API calls."""

import json

import anthropic
import httpx2
import pytest

from legacylens.providers.anthropic_llm import ClaudeClient
from legacylens.providers.base import ProviderError


def make_client(handler) -> ClaudeClient:
    sdk = anthropic.Anthropic(
        api_key="test-key",
        max_retries=0,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)),
    )
    return ClaudeClient("claude-haiku-5-5", "low", 4096, context_tokens=32_000, client=sdk)


def message(content: list[dict], stop_reason: str = "end_turn") -> dict:
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-haiku-5-5",
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 1200, "output_tokens": 80},
    }


def test_sends_system_prompt_effort_and_returns_text_and_usage() -> None:
    bodies: list[dict] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        bodies.append(json.loads(request.content))
        content = [
            {"type": "thinking", "thinking": "", "signature": "sig"},
            {"type": "text", "text": "It saves the order "},
            {"type": "text", "text": "[orders.asp:10-20]"},
        ]
        return httpx2.Response(200, json=message(content))

    completion = make_client(handler).complete("system rules", "the question")

    body = bodies[0]
    assert body["model"] == "claude-haiku-5-5"
    assert body["system"] == "system rules"
    assert body["messages"] == [{"role": "user", "content": "the question"}]
    assert body["output_config"] == {"effort": "low"}
    assert completion.text == "It saves the order [orders.asp:10-20]"
    assert (completion.input_tokens, completion.output_tokens) == (1200, 80)
    assert completion.stop_reason == "end_turn"


def test_refusal_is_reported_through_stop_reason() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json=message([], stop_reason="refusal"))

    completion = make_client(handler).complete("s", "q")

    assert completion.text == ""
    assert completion.stop_reason == "refusal"


def test_api_errors_raise_provider_error() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        error = {"type": "authentication_error", "message": "invalid x-api-key"}
        return httpx2.Response(401, json={"type": "error", "error": error})

    with pytest.raises(ProviderError, match="401"):
        make_client(handler).complete("s", "q")
