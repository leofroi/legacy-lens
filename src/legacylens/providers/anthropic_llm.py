"""Claude through the official Anthropic SDK."""

from typing import Literal

import anthropic

from legacylens.providers.base import Completion, ProviderError

Effort = Literal["low", "medium", "high"]


class ClaudeClient:
    def __init__(
        self,
        model: str,
        effort: Effort,
        max_tokens: int,
        context_tokens: int,
        client: anthropic.Anthropic | None = None,
    ) -> None:
        self.model = model
        self.context_tokens = context_tokens
        self.max_output_tokens = max_tokens
        self._effort: Effort = effort
        self._max_tokens = max_tokens
        self._client = client

    def complete(self, system: str, prompt: str) -> Completion:
        try:
            # Created lazily: without an API key the SDK looks for an `ant auth login` profile.
            client = self._client = self._client or anthropic.Anthropic()
            # Thinking stays at the model default (adaptive); `effort` bounds how much it is used.
            response = client.messages.create(
                model=self.model,
                max_tokens=self._max_tokens,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                output_config={"effort": self._effort},
            )
        except anthropic.APIStatusError as exc:
            raise ProviderError(f"Anthropic returned {exc.status_code}: {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError(f"Could not reach Anthropic: {exc}") from exc
        except anthropic.AnthropicError as exc:  # e.g. no credentials configured
            raise ProviderError(f"Anthropic client error: {exc}") from exc

        text = "".join(block.text for block in response.content if block.type == "text")
        return Completion(
            text=text,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            stop_reason=response.stop_reason,
        )
