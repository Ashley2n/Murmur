"""OpenRouter chat completions over httpx (spec 0002 AC-7). Only `providers/router.py` imports this (R2)."""

import time
from collections.abc import Callable
from typing import Any

import httpx

from murmur.providers.base import Completion, Message, ProviderError, ProviderFailureReason

COMPLETIONS_URL = "https://openrouter.ai/api/v1/chat/completions"
CONNECT_TIMEOUT_S = 10

# Spec 0002 AC-8: statuses that fail at once with a specific reason. Retries arrive with build task 6.
STATUS_REASONS: dict[int, ProviderFailureReason] = {
    401: "auth_failed",
    402: "no_credits",
    403: "refused",
    404: "model_not_found",
}


class OpenRouterProvider:
    name = "openrouter"
    is_local = False

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        context_tokens: int,
        max_output_tokens: int,
        timeout_s: float,
        max_attempts: int,
        base_delay_s: float,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        # Private, and left out of __repr__, so the key never lands in a log or traceback (NFR-05, AC-10).
        self._api_key = api_key
        self.model = model
        self.context_tokens = context_tokens
        self.max_output_tokens = max_output_tokens
        self.timeout_s = timeout_s
        self.max_attempts = max_attempts
        self.base_delay_s = base_delay_s
        self._client = client
        self._sleep = sleep

    def __repr__(self) -> str:
        return f"OpenRouterProvider(model={self.model!r}, context_tokens={self.context_tokens})"

    def complete(self, messages: list[Message], *, json_schema: dict, max_tokens: int) -> Completion:
        body = {
            "model": self.model,
            "messages": [message.model_dump() for message in messages],
            "max_tokens": max_tokens,
            # strict false: the schema is a hint; summarize.py validates the reply itself (spec 0002 Decision).
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "meeting_summary", "strict": False, "schema": json_schema},
            },
            # Only route to endpoints that don't store or train on prompts (spec 0002 Security model).
            "provider": {"data_collection": "deny"},
        }
        response = self._post(body)
        return self._parse_response(response)

    def _post(self, body: dict[str, Any]) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self._api_key}"}
        timeout = httpx.Timeout(self.timeout_s, connect=CONNECT_TIMEOUT_S)
        try:
            if self._client is not None:
                # An injected client (tests) belongs to the caller, so it is never closed here.
                return self._client.post(COMPLETIONS_URL, json=body, headers=headers, timeout=timeout)
            with httpx.Client(timeout=timeout) as client:
                return client.post(COMPLETIONS_URL, json=body, headers=headers)
        except httpx.TransportError as error:
            raise ProviderError("unavailable", f"{type(error).__name__}: {self._without_key(str(error))}") from error

    def _parse_response(self, response: httpx.Response) -> Completion:
        if response.status_code != 200:
            raise self._status_error(response)
        try:
            data = response.json()
            choice = data["choices"][0]
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise ProviderError("bad_response", f"HTTP 200 without a usable `choices` list ({type(error).__name__})") from error

        # Spec 0002 "Usage when fields are missing": a null content goes to validation as "".
        usage = data.get("usage") or {}
        return Completion(
            text=(choice.get("message") or {}).get("content") or "",
            model=data.get("model") or self.model,
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
            cost_usd=usage.get("cost"),
        )

    def _status_error(self, response: httpx.Response) -> ProviderError:
        status = response.status_code
        if status in STATUS_REASONS:
            reason = STATUS_REASONS[status]
        elif 400 <= status < 500 and status not in (408, 429):
            reason = "bad_request"
        else:
            reason = "unavailable"
        return ProviderError(reason, f"HTTP {status}: {self._error_message(response)}", status_code=status)

    def _error_message(self, response: httpx.Response) -> str:
        """OpenRouter's `error.message`, which describes the request, never our prompt (spec 0002 API surface)."""
        try:
            message = response.json()["error"]["message"]
        except (ValueError, KeyError, TypeError):
            return "no error message"
        return self._without_key(str(message))

    def _without_key(self, text: str) -> str:
        # Belt and braces: no upstream message should echo the key, but if one does it stops here (R7).
        return text.replace(self._api_key, "***")
