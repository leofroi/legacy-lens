import pytest

from legacylens.config import Settings
from legacylens.providers.anthropic_llm import ClaudeClient
from legacylens.providers.base import Pricing, ProviderError
from legacylens.providers.factory import build_embedder, build_llm, llm_pricing
from legacylens.providers.local_llm import LocalLLMClient


def test_pricing_is_per_million_tokens() -> None:
    pricing = Pricing(input_per_mtok=0.10, output_per_mtok=0.50)

    assert pricing.cost(1_000_000, 0) == pytest.approx(0.10)
    assert pricing.cost(5_000, 500) == pytest.approx(0.00075)


def test_provider_keys_use_the_vendor_variable_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOYAGE_API_KEY", "voyage-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "anthropic-key")

    settings = Settings(_env_file=None)

    assert settings.voyage_api_key is not None
    assert settings.voyage_api_key.get_secret_value() == "voyage-key"
    assert settings.anthropic_api_key is not None
    assert settings.anthropic_api_key.get_secret_value() == "anthropic-key"
    assert settings.anthropic_model == "claude-haiku-5-5"


@pytest.mark.parametrize("key", [None, "", "   "])
def test_a_missing_or_empty_voyage_key_fails_with_a_clear_message(
    monkeypatch: pytest.MonkeyPatch, key: str | None
) -> None:
    monkeypatch.delenv("VOYAGE_API_KEY", raising=False)
    settings = (
        Settings(_env_file=None) if key is None else Settings(_env_file=None, voyage_api_key=key)
    )

    with pytest.raises(ProviderError, match=r"VOYAGE_API_KEY is not set in \.env"):
        build_embedder(settings)


def test_a_voyage_key_builds_the_embedder() -> None:
    embedder = build_embedder(Settings(_env_file=None, voyage_api_key="voyage-key"))

    assert embedder.model == "voyage-code-3"


def test_local_llm_is_the_default_and_costs_nothing() -> None:
    settings = Settings(_env_file=None)

    llm = build_llm(settings)

    assert isinstance(llm, LocalLLMClient)
    assert llm.model == "qwen2.5-coder:7b"
    assert llm_pricing(settings).cost(1_000_000, 1_000_000) == 0


def test_local_llm_timeout_comes_from_settings() -> None:
    default = build_llm(Settings(_env_file=None))
    custom = build_llm(Settings(_env_file=None, local_llm_timeout_s=900))

    assert isinstance(default, LocalLLMClient) and isinstance(custom, LocalLLMClient)
    assert (default.timeout_s, custom.timeout_s) == (600, 900)


def test_anthropic_provider_builds_claude_with_its_prices() -> None:
    settings = Settings(_env_file=None, llm_provider="anthropic")

    llm = build_llm(settings)

    assert isinstance(llm, ClaudeClient)
    assert llm.model == "claude-haiku-5-5"
    assert llm_pricing(settings).cost(1_000_000, 0) == pytest.approx(0.10)
