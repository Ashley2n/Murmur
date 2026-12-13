"""OpenRouter chat completions over httpx (spec 0002 AC-7). Only `providers/router.py` imports this (R2)."""

import math
import time
from collections.abc import Callable
from typing import Any

import httpx

from murmur.providers.base import Completion, Message, ProviderError, ProviderFailureReason

COMPLETIONS_URL = "https://openrouter.ai/api/v1/chat/completions"
CONNECT_TIMEOUT_S = 10

# Spec 0002 AC-8: statuses that fail at once with a specific reason.
STATUS_REASONS: dict[int, ProviderFailureReason] = {
    401: "auth_failed",
    402: "no_credits",
    403: "refused",
    404: "model_not_found",
}
FINISH_REASON_ERRORS: dict[str, ProviderFailureReason] = {
    "length": "truncated",
    "content_filter": "refused",
}
RETRYABLE_TRANSPORT_ERRORS = (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)
RETRY_AFTER_CAP_S = 60


class RetryableFailure(Exception):
    def __init__(self, detail: str, status_code: int | None = None, retry_after_s: float | None = None) -> None:
        self.detail = detail
        self.status_code = status_code
        self.retry_after_s = retry_after_s
        super().__init__(detail)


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
        last_failure: RetryableFailure | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                return self._parse_response(self._post(body))
            except RetryableFailure as failure:
                last_failure = failure
                if attempt < self.max_attempts:
                    self._sleep(failure.retry_after_s or self.base_delay_s * 2 ** (attempt - 1))
        assert last_failure is not None
        raise ProviderError(
            "unavailable",
            f"gave up after {self.max_attempts} attempts; last: {last_failure.detail}",
            status_code=last_failure.status_code,
        )

    def _post(self, body: dict[str, Any]) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self._api_key}"}
        timeout = httpx.Timeout(self.timeout_s, connect=CONNECT_TIMEOUT_S)
        try:
            if self._client is not None:
                # An injected client (tests) belongs to the caller, so it is never closed here.
                return self._client.post(COMPLETIONS_URL, json=body, headers=headers, timeout=timeout)
            with httpx.Client(timeout=timeout) as client:
                return client.post(COMPLETIONS_URL, json=body, headers=headers)
        except RETRYABLE_TRANSPORT_ERRORS as error:
            raise RetryableFailure(self._transport_detail(error)) from error
        except httpx.TransportError as error:
            raise ProviderError("unavailable", self._transport_detail(error)) from error

    def _transport_detail(self, error: httpx.TransportError) -> str:
        return f"{type(error).__name__}: {self._without_key(str(error))}"

    def _parse_response(self, response: httpx.Response) -> Completion:
        if response.status_code != 200:
            raise self._status_failure(response)
        try:
            data = response.json()
        except ValueError as error:
            raise ProviderError("bad_response", "HTTP 200 with a body that is not JSON") from error
        if isinstance(data, dict) and data.get("error") is not None:
            raise self._error_object_failure(response, data["error"])
        try:
            choice = data["choices"][0]
        except (KeyError, IndexError, TypeError) as error:
            raise ProviderError("bad_response", f"HTTP 200 without a usable `choices` list ({type(error).__name__})") from error
        if not isinstance(choice, dict):
            raise ProviderError("bad_response", "HTTP 200 with a choice that is not an object")

        finish_reason = choice.get("finish_reason")
        if finish_reason in FINISH_REASON_ERRORS:
            raise ProviderError(FINISH_REASON_ERRORS[finish_reason], f"HTTP 200 with finish_reason {finish_reason}", status_code=200)

        # Spec 0002 "Usage when fields are missing": a null content goes to validation as "".
        usage = data.get("usage") or {}
        return Completion(
            text=(choice.get("message") or {}).get("content") or "",
            model=data.get("model") or self.model,
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
            cost_usd=usage.get("cost"),
        )

    def _status_failure(self, response: httpx.Response) -> ProviderError | RetryableFailure:
        status = response.status_code
        return self._classify(status, response, f"HTTP {status}: {self._error_message(response)}", status_code=status)

    def _error_object_failure(self, response: httpx.Response, error: Any) -> ProviderError | RetryableFailure:
        code = error.get("code") if isinstance(error, dict) else None
        message = self._error_message(response)
        if not isinstance(code, int) or isinstance(code, bool):
            return ProviderError("bad_response", f"HTTP 200 with an error object without a numeric code: {message}", status_code=200)
        return self._classify(code, response, f"HTTP 200 with error {code}: {message}", status_code=200)

    def _classify(
        self, code: int, response: httpx.Response, detail: str, *, status_code: int
    ) -> ProviderError | RetryableFailure:
        if code in (408, 429) or 500 <= code <= 599:
            retry_after_s = self._retry_after_s(response) if code == 429 else None
            return RetryableFailure(detail, status_code=status_code, retry_after_s=retry_after_s)
        if code in STATUS_REASONS:
            reason = STATUS_REASONS[code]
        elif 400 <= code < 500:
            reason = "bad_request"
        else:
            reason = "unavailable"
        return ProviderError(reason, detail, status_code=status_code)

    def _retry_after_s(self, response: httpx.Response) -> float | None:
        try:
            seconds = float(response.headers.get("Retry-After", ""))
        except ValueError:
            return None
        if not math.isfinite(seconds) or seconds <= 0:
            return None
        return min(seconds, RETRY_AFTER_CAP_S)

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
