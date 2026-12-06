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
    ) -> None:
        self.model = model
        self.dimensions = dimensions
        self._api_key = api_key
        self._client = client or httpx2.Client(timeout=60.0)
        self._sleep = sleep

    def embed(self, texts: Sequence[str], input_type: InputType) -> Embeddings:
        vectors: list[list[float]] = []
        tokens = 0
        for batch in _batches(texts):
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
            tokens += data["usage"]["total_tokens"]
        return Embeddings(vectors=vectors, tokens=tokens)

    def _post(self, payload: dict[str, object]) -> dict:
        headers = {"Authorization": f"Bearer {self._api_key}"}
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                response = self._client.post(API_URL, json=payload, headers=headers)
            except httpx2.TransportError as exc:
                if attempt == MAX_ATTEMPTS:
                    raise ProviderError(f"Voyage request failed: {exc}") from exc
                self._sleep(2.0**attempt)
                continue
            if response.status_code in RETRY_STATUS and attempt < MAX_ATTEMPTS:
                # The free tier without a payment method allows very few requests per minute.
                retry_after = response.headers.get("retry-after")
                self._sleep(float(retry_after) if retry_after else 2.0**attempt)
                continue
            if response.status_code != 200:
                raise ProviderError(
                    f"Voyage returned {response.status_code}: {response.text[:300]}"
                )
            return response.json()
        raise AssertionError("unreachable")


def _batches(texts: Sequence[str]) -> Iterator[list[str]]:
    batch: list[str] = []
    batch_tokens = 0
    for text in texts:
        tokens = len(text) // 3 + 1
        if batch and (len(batch) == MAX_BATCH_TEXTS or batch_tokens + tokens > MAX_BATCH_TOKENS):
            yield batch
            batch, batch_tokens = [], 0
        batch.append(text)
        batch_tokens += tokens
    if batch:
        yield batch
