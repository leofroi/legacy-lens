import pytest

from legacylens.config import Settings
from legacylens.providers.base import Pricing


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
    assert settings.llm_model == "claude-haiku-5-5"
