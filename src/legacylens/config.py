"""Application settings, loaded from environment variables (and `.env` in development)."""

from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

EMBEDDING_DIMENSIONS = 1024
"""Size of every stored vector. Fixed by migration 0003: changing it needs a new migration."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="LEGACYLENS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://legacylens:legacylens@localhost:5433/legacylens"
    max_unit_tokens: int = 1500
    """Units above this estimated size are split into overlapping parts (DESIGN.md §4.2)."""

    # Fixed-window chunking, the baseline of evaluation config A (DESIGN.md §8.3).
    window_tokens: int = 800
    window_overlap_tokens: int = 100

    # Embeddings (Voyage AI). The vector size is fixed by the migration: see EMBEDDING_DIMENSIONS.
    voyage_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("VOYAGE_API_KEY", "LEGACYLENS_VOYAGE_API_KEY")
    )
    embedding_model: str = "voyage-code-3"
    embedding_price_per_mtok: float = 0.18
    # Client-side pacing. Defaults are Voyage's limits without a payment method; raise them
    # (or leave them empty) on an account with standard limits.
    embedding_requests_per_minute: int | None = 3
    embedding_tokens_per_minute: int | None = 10_000

    # LLM used to answer: a local OpenAI-compatible server (free) or Anthropic (paid credits).
    llm_provider: Literal["local", "anthropic"] = "local"

    # Local server (Ollama by default; LM Studio serves the same API at http://localhost:1234/v1).
    local_llm_base_url: str = "http://localhost:11434/v1"
    local_llm_model: str = "qwen2.5-coder:7b"
    local_llm_max_tokens: int = 1024
    local_llm_context_tokens: int = 8192
    """Must match the server's context length (OLLAMA_CONTEXT_LENGTH for Ollama)."""
    local_llm_timeout_s: float = 600.0
    """A 7B model that does not fit entirely in a 6 GB GPU can take over 5 minutes to answer."""

    # Anthropic. Without a key the SDK falls back to an `ant auth login` profile.
    anthropic_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("ANTHROPIC_API_KEY", "LEGACYLENS_ANTHROPIC_API_KEY"),
    )
    anthropic_model: str = "claude-haiku-5-5"
    anthropic_effort: Literal["low", "medium", "high"] = "low"
    anthropic_max_tokens: int = 4096
    """Includes thinking tokens, so it is not the answer length."""
    anthropic_context_tokens: int = 32_000
    """A cost cap on each prompt, well below the model's context window."""
    anthropic_input_price_per_mtok: float = 0.10
    anthropic_output_price_per_mtok: float = 0.50

    retrieval_k: int = 8


@lru_cache
def get_settings() -> Settings:
    return Settings()
