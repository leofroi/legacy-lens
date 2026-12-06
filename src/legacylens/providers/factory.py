"""Build the configured providers. Also used as FastAPI dependencies (overridden in tests)."""

from functools import lru_cache

import anthropic

from legacylens.config import EMBEDDING_DIMENSIONS, get_settings
from legacylens.providers.anthropic_llm import ClaudeClient
from legacylens.providers.base import Embedder, LLMClient, Pricing, ProviderError
from legacylens.providers.voyage import VoyageEmbedder


@lru_cache
def get_embedder() -> Embedder:
    settings = get_settings()
    if settings.voyage_api_key is None:
        raise ProviderError("VOYAGE_API_KEY is not set (see .env.example)")
    return VoyageEmbedder(
        api_key=settings.voyage_api_key.get_secret_value(),
        model=settings.embedding_model,
        dimensions=EMBEDDING_DIMENSIONS,
    )


@lru_cache
def get_llm() -> LLMClient:
    settings = get_settings()
    key = settings.anthropic_api_key
    client = anthropic.Anthropic(api_key=key.get_secret_value()) if key else None
    return ClaudeClient(
        model=settings.llm_model,
        effort=settings.llm_effort,
        max_tokens=settings.llm_max_tokens,
        client=client,
    )


def embedding_pricing() -> Pricing:
    return Pricing(input_per_mtok=get_settings().embedding_price_per_mtok)


def llm_pricing() -> Pricing:
    settings = get_settings()
    return Pricing(settings.llm_input_price_per_mtok, settings.llm_output_price_per_mtok)
