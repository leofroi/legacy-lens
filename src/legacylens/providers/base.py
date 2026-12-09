"""Provider interfaces. The rest of the code depends on these, never on a vendor SDK.

Concrete providers live next to this module (`voyage.py`, `anthropic_llm.py`); tests use
fakes that implement the same protocols.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

InputType = Literal["document", "query"]
"""Retrieval embedders encode documents and queries slightly differently."""


class ProviderError(RuntimeError):
    """A provider failed (missing key, network, API error). The API maps it to 502."""


@dataclass(frozen=True)
class Embeddings:
    vectors: list[list[float]]
    tokens: int
    """Tokens billed by the provider for this call."""


class Embedder(Protocol):
    model: str
    dimensions: int

    def embed(self, texts: Sequence[str], input_type: InputType) -> Embeddings:
        """Return one vector per text, in order."""
        ...


@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int
    output_tokens: int
    stop_reason: str | None


class LLMClient(Protocol):
    model: str
    context_tokens: int
    """Tokens the model may see per call, prompt and answer together."""
    max_output_tokens: int
    """Tokens reserved for the answer (thinking included, where the model has it)."""

    def complete(self, system: str, prompt: str) -> Completion:
        """Single-turn completion: a system prompt and one user message."""
        ...


@dataclass(frozen=True)
class Pricing:
    """USD per million tokens. Kept in settings so a model change does not need code changes."""

    input_per_mtok: float
    output_per_mtok: float = 0.0

    def cost(self, input_tokens: int, output_tokens: int = 0) -> float:
        return (input_tokens * self.input_per_mtok + output_tokens * self.output_per_mtok) / 1e6
