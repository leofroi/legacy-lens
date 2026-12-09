"""LocalLLMClient against a mocked HTTP transport: no real server needed."""

import json

import httpx2
import pytest

from legacylens.providers.base import ProviderError
from legacylens.providers.local_llm import LocalLLMClient


def make_client(handler) -> LocalLLMClient:
    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    return LocalLLMClient(
        base_url="http://localhost:11434/v1/",
        model="qwen2.5-coder:7b",
        max_tokens=512,
        context_tokens=8192,
        client=client,
    )


def chat_response(content: str | None, finish_reason: str = "stop") -> dict:
    return {
        "choices": [
            {"message": {"role": "assistant", "content": content}, "finish_reason": finish_reason}
        ],
        "usage": {"prompt_tokens": 1200, "completion_tokens": 80},
    }


def test_sends_an_openai_style_chat_request_and_reads_the_answer() -> None:
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(200, json=chat_response("It is in [a.asp:1-2]."))

    completion = make_client(handler).complete("Be precise.", "Where?")

    assert str(requests[0].url) == "http://localhost:11434/v1/chat/completions"
    assert json.loads(requests[0].content) == {
        "model": "qwen2.5-coder:7b",
        "messages": [
            {"role": "system", "content": "Be precise."},
            {"role": "user", "content": "Where?"},
        ],
        "max_tokens": 512,
        "temperature": 0,
        "stream": False,
    }
    assert completion.text == "It is in [a.asp:1-2]."
    assert (completion.input_tokens, completion.output_tokens) == (1200, 80)
    assert completion.stop_reason == "stop"


def test_answer_cut_by_max_tokens_keeps_its_finish_reason() -> None:
    completion = make_client(
        lambda request: httpx2.Response(200, json=chat_response("partial", "length"))
    ).complete("s", "p")

    assert completion.stop_reason == "length"


def test_empty_content_becomes_an_empty_answer() -> None:
    completion = make_client(
        lambda request: httpx2.Response(200, json=chat_response(None))
    ).complete("s", "p")

    assert completion.text == ""


def test_server_error_is_a_provider_error() -> None:
    client = make_client(
        lambda request: httpx2.Response(404, json={"error": {"message": "model not found"}})
    )

    with pytest.raises(ProviderError, match="404.*model not found"):
        client.complete("s", "p")


def test_unreachable_server_is_a_provider_error() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection refused", request=request)

    with pytest.raises(ProviderError, match="Is the server running"):
        make_client(handler).complete("s", "p")
