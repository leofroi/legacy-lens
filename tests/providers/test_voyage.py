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


class FakeClock:
    """time.monotonic / time.sleep pair where sleeping advances the clock."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(round(seconds, 3))
        self.now += seconds


def paced_embedder(clock: FakeClock, **limits: int) -> VoyageEmbedder:
    client = httpx2.Client(transport=httpx2.MockTransport(ok_response))
    return VoyageEmbedder(
        "secret",
        "voyage-code-3",
        4,
        client=client,
        sleep=clock.sleep,
        clock=clock.monotonic,
        **limits,
    )


def test_requests_per_minute_are_spaced_evenly() -> None:
    clock = FakeClock()
    embedder = paced_embedder(clock, requests_per_minute=3)

    for _ in range(3):
        embedder.embed(["a"], "query")

    assert clock.sleeps == [20.0, 20.0]


def test_tokens_per_minute_cap_the_batch_size_and_space_requests_by_tokens_used() -> None:
    clock = FakeClock()
    sizes: list[int] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        sizes.append(len(json.loads(request.content)["input"]))
        return ok_response(request)  # reports 7 tokens per request

    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    embedder = VoyageEmbedder(
        "secret",
        "voyage-code-3",
        4,
        client=client,
        sleep=clock.sleep,
        clock=clock.monotonic,
        tokens_per_minute=100,
    )

    # ~51 estimated tokens each; a batch may hold 80% of the per-minute budget (80).
    result = embedder.embed(["x" * 150] * 3, "document")

    assert sizes == [1, 1, 1]
    assert clock.sleeps == [4.2, 4.2]  # 7 tokens of a 100-per-minute budget
    assert len(result.vectors) == 3


def test_time_spent_elsewhere_counts_towards_the_spacing() -> None:
    clock = FakeClock()
    embedder = paced_embedder(clock, requests_per_minute=3)

    embedder.embed(["a"], "query")
    clock.now += 15  # e.g. writing the previous batch to the database
    embedder.embed(["b"], "query")

    assert clock.sleeps == [5.0]
