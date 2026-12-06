"""Application settings, loaded from environment variables (and `.env` in development)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="LEGACYLENS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://legacylens:legacylens@localhost:5433/legacylens"


@lru_cache
def get_settings() -> Settings:
    return Settings()
