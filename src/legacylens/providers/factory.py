"""Build the configured providers. Also used as FastAPI dependencies (overridden in tests)."""

from functools import lru_cache

import anthropic

from legacylens.config import EMBEDDING_DIMENSIONS, Settings, get_settings
from legacylens.providers.anthropic_llm import ClaudeClient
from legacylens.providers.base import Embedder, LLMClient, Pricing, ProviderError
from legacylens.providers.local_llm import LocalLLMClient
from legacylens.providers.voyage import VoyageEmbedder


@lru_cache
def get_embedder() -> Embedder:
    return build_embedder(get_settings())


def build_embedder(settings: Settings) -> Embedder:
    # `VOYAGE_API_KEY=` in .env arrives as an empty string, not None.
    key = settings.voyage_api_key.get_secret_value().strip() if settings.voyage_api_key else ""
    if not key:
        raise ProviderError("VOYAGE_API_KEY is not set in .env (see .env.example)")
    return VoyageEmbedder(
        api_key=key,
        model=settings.embedding_model,
        dimensions=EMBEDDING_DIMENSIONS,
        requests_per_minute=settings.embedding_requests_per_minute,
        tokens_per_minute=settings.embedding_tokens_per_minute,
    )


@lru_cache
def get_llm() -> LLMClient:
    return build_llm(get_settings())


def build_llm(settings: Settings) -> LLMClient:
    if settings.llm_provider == "local":
        return LocalLLMClient(
            base_url=settings.local_llm_base_url,
            model=settings.local_llm_model,
            max_tokens=settings.local_llm_max_tokens,
            context_tokens=settings.local_llm_context_tokens,
            timeout_s=settings.local_llm_timeout_s,
        )
    key = settings.anthropic_api_key
    client = anthropic.Anthropic(api_key=key.get_secret_value()) if key else None
    return ClaudeClient(
        model=settings.anthropic_model,
        effort=settings.anthropic_effort,
        max_tokens=settings.anthropic_max_tokens,
        context_tokens=settings.anthropic_context_tokens,
        client=client,
    )


def embedding_pricing() -> Pricing:
    return Pricing(input_per_mtok=get_settings().embedding_price_per_mtok)


def llm_pricing(settings: Settings | None = None) -> Pricing:
    settings = settings or get_settings()
    if settings.llm_provider == "local":
        return Pricing(input_per_mtok=0.0)  # runs on this machine: no per-token cost
    return Pricing(
        settings.anthropic_input_price_per_mtok, settings.anthropic_output_price_per_mtok
    )
