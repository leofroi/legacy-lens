"""A local model behind an OpenAI-compatible chat endpoint (Ollama, LM Studio, llama.cpp server).

The context length is configured on the server, not per request: Ollama, for example, silently
truncates prompts longer than its context (set OLLAMA_CONTEXT_LENGTH, see .env.example).
"""

from typing import Any

import httpx2

from legacylens.providers.base import Completion, ProviderError


class LocalLLMClient:
    def __init__(
        self,
        base_url: str,
        model: str,
        max_tokens: int,
        context_tokens: int,
        client: httpx2.Client | None = None,
        timeout_s: float = 600.0,
    ) -> None:
        """`context_tokens` must match the server's context length (OLLAMA_CONTEXT_LENGTH)."""
        self.model = model
        self.timeout_s = timeout_s
        self.context_tokens = context_tokens
        self.max_output_tokens = max_tokens
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._max_tokens = max_tokens
        # Generous timeout: the first call also loads the model from disk.
        self._client = client or httpx2.Client(timeout=timeout_s)

    def complete(self, system: str, prompt: str) -> Completion:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": self._max_tokens,
            "temperature": 0,  # reproducible answers for the evaluation
            "stream": False,
        }
        try:
            response = self._client.post(self._url, json=payload)
        except httpx2.TransportError as exc:
            raise ProviderError(
                f"Could not reach the local LLM at {self._url}. Is the server running? ({exc})"
            ) from exc
        if response.status_code != 200:
            raise ProviderError(
                f"Local LLM returned {response.status_code}: {_error_message(response)}"
            )

        body = response.json()
        choice = body["choices"][0]
        usage = body.get("usage") or {}
        return Completion(
            text=choice["message"].get("content") or "",
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
            stop_reason=choice.get("finish_reason"),
        )


def _error_message(response: httpx2.Response) -> str:
    try:
        body: Any = response.json()
    except ValueError:
        return response.text[:200]
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        return str(error.get("message", error))
    return str(error or body)[:200]
