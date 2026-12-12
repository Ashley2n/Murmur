import json

import httpx
import pytest

from murmur.providers.base import Message, ProviderError
from murmur.providers.openrouter import COMPLETIONS_URL, OpenRouterProvider

FAKE_KEY = "sk-or-v1-test-key-123"
SCHEMA = {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"]}
MESSAGES = [Message(role="user", content="Summarize this.")]

OK_BODY = {
    "model": "anthropic/claude-haiku-5.5",
    "choices": [{"message": {"role": "assistant", "content": '{"title": "Hi"}'}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 120, "completion_tokens": 30, "cost": 0.00042},
}


class RecordingTransport(httpx.MockTransport):
    """Answers every request with one canned reply and keeps the requests (R9: no network)."""

    def __init__(self, status_code=200, json_body=None, content=None):
        self.requests: list[httpx.Request] = []

        def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            if content is not None:
                return httpx.Response(status_code, content=content)
            return httpx.Response(status_code, json=OK_BODY if json_body is None else json_body)

        super().__init__(handle)


def make_provider(transport: httpx.MockTransport, model="anthropic/claude-haiku-5.5") -> OpenRouterProvider:
    return OpenRouterProvider(
        api_key=FAKE_KEY,
        model=model,
        context_tokens=200_000,
        max_output_tokens=8000,
        timeout_s=120,
        max_attempts=3,
        base_delay_s=2,
        client=httpx.Client(transport=transport),
        sleep=lambda seconds: None,
    )


def sent_body(transport: RecordingTransport) -> dict:
    [request] = transport.requests
    return json.loads(request.content)


# --- AC-7: request shape -------------------------------------------------------------------------


def test_ac7_posts_to_chat_completions_with_bearer_key():
    transport = RecordingTransport()

    make_provider(transport).complete(MESSAGES, json_schema=SCHEMA, max_tokens=8000)

    [request] = transport.requests
    assert request.method == "POST"
    assert str(request.url) == COMPLETIONS_URL == "https://openrouter.ai/api/v1/chat/completions"
    assert request.headers["Authorization"] == f"Bearer {FAKE_KEY}"


def test_ac7_body_holds_exactly_the_agreed_fields():
    transport = RecordingTransport()

    make_provider(transport).complete(MESSAGES, json_schema=SCHEMA, max_tokens=8000)

    assert sent_body(transport) == {
        "model": "anthropic/claude-haiku-5.5",
        "messages": [{"role": "user", "content": "Summarize this."}],
        "max_tokens": 8000,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "meeting_summary", "strict": False, "schema": SCHEMA},
        },
        "provider": {"data_collection": "deny"},
    }


def test_ac7_sends_no_system_message_reasoning_or_require_parameters():
    transport = RecordingTransport()

    make_provider(transport).complete(MESSAGES, json_schema=SCHEMA, max_tokens=8000)

    body = sent_body(transport)
    assert all(message["role"] != "system" for message in body["messages"])
    assert "reasoning" not in body
    assert "require_parameters" not in body["provider"]


def test_ac7_uses_the_configured_read_timeout_and_a_ten_second_connect():
    transport = RecordingTransport()

    make_provider(transport).complete(MESSAGES, json_schema=SCHEMA, max_tokens=8000)

    [request] = transport.requests
    assert request.extensions["timeout"] == {"connect": 10, "read": 120, "write": 120, "pool": 120}


def test_ac6_model_in_the_request_follows_the_provider_model():
    transport = RecordingTransport()

    make_provider(transport, model="anthropic/claude-sonnet-5.5").complete(MESSAGES, json_schema=SCHEMA, max_tokens=10)

    assert sent_body(transport)["model"] == "anthropic/claude-sonnet-5.5"


# --- Reply parsing and usage defaults (spec 0002 "Usage when fields are missing") ---------------


def test_reads_text_model_tokens_and_cost():
    completion = make_provider(RecordingTransport()).complete(MESSAGES, json_schema=SCHEMA, max_tokens=8000)

    assert completion.text == '{"title": "Hi"}'
    assert completion.model == "anthropic/claude-haiku-5.5"
    assert (completion.input_tokens, completion.output_tokens, completion.cost_usd) == (120, 30, 0.00042)


def test_missing_usage_and_model_fall_back_to_defaults():
    body = {"choices": [{"message": {"content": "{}"}}]}

    completion = make_provider(RecordingTransport(json_body=body), model="configured/model").complete(
        MESSAGES, json_schema=SCHEMA, max_tokens=8000
    )

    assert completion.model == "configured/model"
    assert (completion.input_tokens, completion.output_tokens, completion.cost_usd) == (0, 0, None)


def test_null_content_becomes_an_empty_string():
    body = {"choices": [{"message": {"content": None}}]}

    completion = make_provider(RecordingTransport(json_body=body)).complete(MESSAGES, json_schema=SCHEMA, max_tokens=1)

    assert completion.text == ""


@pytest.mark.parametrize(
    "transport",
    [
        RecordingTransport(content=b"<html>Bad gateway</html>"),
        RecordingTransport(json_body={"id": "gen-1"}),
        RecordingTransport(json_body={"choices": []}),
    ],
)
def test_ac8_reply_without_usable_choices_is_bad_response(transport):
    with pytest.raises(ProviderError) as raised:
        make_provider(transport).complete(MESSAGES, json_schema=SCHEMA, max_tokens=8000)

    assert raised.value.reason == "bad_response"


# --- AC-8 (milestone 2 part): status classes; retries arrive with build task 6 ------------------


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (400, "bad_request"),
        (401, "auth_failed"),
        (402, "no_credits"),
        (403, "refused"),
        (404, "model_not_found"),
        (422, "bad_request"),
        (503, "unavailable"),
    ],
)
def test_ac8_error_status_maps_to_a_reason(status, reason):
    transport = RecordingTransport(status, json_body={"error": {"code": status, "message": "Something went wrong"}})

    with pytest.raises(ProviderError) as raised:
        make_provider(transport).complete(MESSAGES, json_schema=SCHEMA, max_tokens=8000)

    assert raised.value.reason == reason
    assert raised.value.status_code == status
    assert raised.value.detail == f"HTTP {status}: Something went wrong"


def test_ac8_connection_error_is_unavailable():
    def refuse(request):
        raise httpx.ConnectError("Connection refused")

    with pytest.raises(ProviderError) as raised:
        make_provider(httpx.MockTransport(refuse)).complete(MESSAGES, json_schema=SCHEMA, max_tokens=8000)

    assert raised.value.reason == "unavailable"


# --- AC-10: the key never leaks ------------------------------------------------------------------


def test_ac10_repr_never_shows_the_key():
    provider = make_provider(RecordingTransport())

    assert FAKE_KEY not in repr(provider)
    assert "claude-haiku" in repr(provider)


def test_ac10_error_detail_never_shows_the_key_even_if_upstream_echoes_it():
    transport = RecordingTransport(401, json_body={"error": {"code": 401, "message": f"Bad key {FAKE_KEY}"}})

    with pytest.raises(ProviderError) as raised:
        make_provider(transport).complete(MESSAGES, json_schema=SCHEMA, max_tokens=8000)

    assert FAKE_KEY not in str(raised.value)
    assert raised.value.detail == "HTTP 401: Bad key ***"


def test_detail_is_capped_at_500_characters():
    transport = RecordingTransport(400, json_body={"error": {"code": 400, "message": "x" * 2000}})

    with pytest.raises(ProviderError) as raised:
        make_provider(transport).complete(MESSAGES, json_schema=SCHEMA, max_tokens=8000)

    assert len(raised.value.detail) == 500
