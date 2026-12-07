"""Voyage AI embeddings over plain HTTP (one endpoint; the official SDK would add numpy,
aiohttp and tokenizers for a single POST)."""

import time
from collections.abc import Callable, Iterator, Sequence

import httpx2

from legacylens.providers.base import Embeddings, InputType, ProviderError

API_URL = "https://api.voyageai.com/v1/embeddings"
MAX_BATCH_TEXTS = 128
MAX_BATCH_TOKENS = 80_000
"""Below the API limit (120K tokens per request for voyage-code-3), because our token count
is an estimate: code tokenizes denser than prose, so it is taken as characters / 3."""
BATCH_SHARE_OF_TPM = 0.8
"""With a tokens-per-minute limit, one batch uses at most this share of it (the count is an
estimate, so it keeps a margin)."""
RETRY_STATUS = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 6


class VoyageEmbedder:
    def __init__(
        self,
        api_key: str,
        model: str,
        dimensions: int,
        client: httpx2.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        requests_per_minute: int | None = None,
        tokens_per_minute: int | None = None,
    ) -> None:
        """`requests_per_minute` and `tokens_per_minute` pace the calls to stay under the
        account's rate limits (very low on the free tier without a payment method)."""
        self.model = model
        self.dimensions = dimensions
        self._api_key = api_key
        self._client = client or httpx2.Client(timeout=60.0)
        self._sleep = sleep
        self._clock = clock
        self._rpm = requests_per_minute
        self._tpm = tokens_per_minute
        self._max_batch_tokens = MAX_BATCH_TOKENS
        if tokens_per_minute:
            self._max_batch_tokens = min(
                MAX_BATCH_TOKENS, int(tokens_per_minute * BATCH_SHARE_OF_TPM)
            )
        self._next_request_at = 0.0

    def embed(self, texts: Sequence[str], input_type: InputType) -> Embeddings:
        vectors: list[list[float]] = []
        tokens = 0
        for batch in _batches(texts, self._max_batch_tokens):
            data = self._post(
                {
                    "input": batch,
                    "model": self.model,
                    "input_type": input_type,
                    "output_dimension": self.dimensions,
                }
            )
            ordered = sorted(data["data"], key=lambda item: item["index"])
            vectors.extend(item["embedding"] for item in ordered)
            used = data["usage"]["total_tokens"]
            tokens += used
            self._schedule_next(used)
        return Embeddings(vectors=vectors, tokens=tokens)

    def _schedule_next(self, tokens_used: int) -> None:
        """Space requests so that neither per-minute limit is exceeded."""
        interval = 0.0
        if self._rpm:
            interval = 60.0 / self._rpm
        if self._tpm:
            interval = max(interval, 60.0 * tokens_used / self._tpm)
        self._next_request_at = self._clock() + interval

    def _wait_for_turn(self) -> None:
        wait = self._next_request_at - self._clock()
        if wait > 0:
            self._sleep(wait)

    def _post(self, payload: dict[str, object]) -> dict:
        headers = {"Authorization": f"Bearer {self._api_key}"}
        min_backoff = 60.0 / self._rpm if self._rpm else 0.0
        for attempt in range(1, MAX_ATTEMPTS + 1):
            self._wait_for_turn()
            try:
                response = self._client.post(API_URL, json=payload, headers=headers)
            except httpx2.TransportError as exc:
                if attempt == MAX_ATTEMPTS:
                    raise ProviderError(f"Voyage request failed: {exc}") from exc
                self._sleep(2.0**attempt)
                continue
            if response.status_code in RETRY_STATUS and attempt < MAX_ATTEMPTS:
                retry_after = response.headers.get("retry-after")
                delay = float(retry_after) if retry_after else max(2.0**attempt, min_backoff)
                self._sleep(delay)
                continue
            if response.status_code != 200:
                raise ProviderError(
                    f"Voyage returned {response.status_code}: {response.text[:300]}"
                )
            return response.json()
        raise AssertionError("unreachable")


def _batches(texts: Sequence[str], max_tokens: int) -> Iterator[list[str]]:
    batch: list[str] = []
    batch_tokens = 0
    for text in texts:
        tokens = len(text) // 3 + 1
        if batch and (len(batch) == MAX_BATCH_TEXTS or batch_tokens + tokens > max_tokens):
            yield batch
            batch, batch_tokens = [], 0
        batch.append(text)
        batch_tokens += tokens
    if batch:
        yield batch
