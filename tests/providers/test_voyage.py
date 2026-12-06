"""VoyageEmbedder against a mocked HTTP transport: no real API calls."""

import json

import httpx2
import pytest

from legacylens.providers.base import ProviderError
from legacylens.providers.voyage import MAX_BATCH_TEXTS, VoyageEmbedder


def make_embedder(handler, sleeps: list[float] | None = None) -> VoyageEmbedder:
    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    return VoyageEmbedder(
        "secret",
        "voyage-code-3",
        4,
        client=client,
        sleep=(sleeps.append if sleeps is not None else lambda _: None),
    )


def ok_response(request: httpx2.Request) -> httpx2.Response:
    body = json.loads(request.content)
    data = [
        {"index": i, "embedding": [float(len(text)), 0.0, 0.0, 1.0]}
        for i, text in reversed(list(enumerate(body["input"])))
    ]
    return httpx2.Response(200, json={"data": data, "usage": {"total_tokens": 7}})


def test_sends_model_input_type_and_dimension_and_keeps_order() -> None:
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return ok_response(request)

    result = make_embedder(handler).embed(["a", "bbb"], "query")

    body = json.loads(requests[0].content)
    assert requests[0].headers["authorization"] == "Bearer secret"
    assert body == {
        "input": ["a", "bbb"],
        "model": "voyage-code-3",
        "input_type": "query",
        "output_dimension": 4,
    }
    assert [v[0] for v in result.vectors] == [1.0, 3.0]
    assert result.tokens == 7


def test_large_inputs_are_split_into_batches() -> None:
    sizes: list[int] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        sizes.append(len(json.loads(request.content)["input"]))
        return ok_response(request)

    result = make_embedder(handler).embed(["x"] * (MAX_BATCH_TEXTS + 5), "document")

    assert sizes == [MAX_BATCH_TEXTS, 5]
    assert len(result.vectors) == MAX_BATCH_TEXTS + 5
    assert result.tokens == 14


def test_rate_limits_are_retried_after_the_advertised_delay() -> None:
    sleeps: list[float] = []
    responses = iter([httpx2.Response(429, headers={"retry-after": "20"}), None])

    def handler(request: httpx2.Request) -> httpx2.Response:
        return next(responses) or ok_response(request)

    result = make_embedder(handler, sleeps).embed(["a"], "document")

    assert sleeps == [20.0]
    assert len(result.vectors) == 1


def test_client_errors_raise_provider_error() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(401, json={"detail": "invalid key"})

    with pytest.raises(ProviderError, match="401"):
        make_embedder(handler).embed(["a"], "document")
