"""Deterministic fakes of the provider interfaces: tests never call real APIs."""

import hashlib
import math
import re
from collections.abc import Sequence

from legacylens.providers.base import Completion, Embeddings, InputType

_WORD = re.compile(r"[a-z0-9]+")


class FakeEmbedder:
    """Bag-of-words hashed into a vector: texts that share words end up close together,
    so vector search behaves sensibly in tests."""

    model = "fake-embedder"

    def __init__(self, dimensions: int = 1024) -> None:
        self.dimensions = dimensions
        self.calls: list[list[str]] = []

    def embed(self, texts: Sequence[str], input_type: InputType) -> Embeddings:
        self.calls.append(list(texts))
        vectors = [self._vector(text) for text in texts]
        tokens = sum(len(_WORD.findall(text.lower())) for text in texts)
        return Embeddings(vectors=vectors, tokens=tokens)

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        for word in _WORD.findall(text.lower()):
            digest = hashlib.blake2b(word.encode(), digest_size=4).digest()
            vector[int.from_bytes(digest) % self.dimensions] += 1.0
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]


class FakeLLM:
    """Answers by citing the first fragment it was given, like a well-behaved model."""

    model = "fake-llm"

    def __init__(self) -> None:
        self.context_tokens = 100_000
        self.max_output_tokens = 1024
        self.prompts: list[tuple[str, str]] = []

    def complete(self, system: str, prompt: str) -> Completion:
        self.prompts.append((system, prompt))
        first = re.search(r"^\[1\] (\S+:\d+-\d+)", prompt, re.MULTILINE)
        cited = f" [{first.group(1)}]" if first else ""
        text = f"Fake answer based on the context.{cited}"
        return Completion(
            text=text,
            input_tokens=len(prompt) // 4,
            output_tokens=len(text) // 4,
            stop_reason="end_turn",
        )
