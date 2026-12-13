import json
from datetime import UTC, date, datetime

import httpx
import pytest

from murmur.providers.base import Message, ProviderError
from murmur.providers.openrouter import COMPLETIONS_URL, OpenRouterProvider
from murmur.summarize import MeetingDetails, SummarizationFailed, summarize_transcript, write_raw_response
from murmur.transcribe import Segment, Transcript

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
        RecordingTransport(json_body={"choices": ["not an object"]}),
        RecordingTransport(json_body=["not", "an", "object"]),
    ],
)
def test_ac8_reply_without_usable_choices_is_bad_response(transport):
    with pytest.raises(ProviderError) as raised:
        make_provider(transport).complete(MESSAGES, json_schema=SCHEMA, max_tokens=8000)

    assert raised.value.reason == "bad_response"


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (400, "bad_request"),
        (401, "auth_failed"),
        (402, "no_credits"),
        (403, "refused"),
        (404, "model_not_found"),
        (422, "bad_request"),
        (418, "bad_request"),
    ],
)
def test_ac8_error_status_maps_to_a_reason(status, reason):
    transport = RecordingTransport(status, json_body={"error": {"code": status, "message": "Something went wrong"}})

    with pytest.raises(ProviderError) as raised:
        make_provider(transport).complete(MESSAGES, json_schema=SCHEMA, max_tokens=8000)

    assert raised.value.reason == reason
    assert raised.value.status_code == status
    assert raised.value.detail == f"HTTP {status}: Something went wrong"


class ScriptedTransport(httpx.MockTransport):
    """Plays one scripted reply per request, in order; an exception in the script is raised."""

    def __init__(self, *script):
        self.requests: list[httpx.Request] = []
        replies = list(script)

        def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply

        super().__init__(handle)


def reply(status_code=200, json_body=None, headers=None) -> httpx.Response:
    return httpx.Response(status_code, json=OK_BODY if json_body is None else json_body, headers=headers)


def error_reply(status_code, headers=None) -> httpx.Response:
    return reply(status_code, {"error": {"code": status_code, "message": "Upstream trouble"}}, headers)


def ok_with_error_object(code) -> httpx.Response:
    return reply(200, {"error": {"code": code, "message": "Provider returned error"}})


def provider_with_waits(transport: ScriptedTransport, max_attempts=3, base_delay_s=2):
    waits: list[float] = []
    provider = OpenRouterProvider(
        api_key=FAKE_KEY,
        model="anthropic/claude-haiku-5.5",
        context_tokens=200_000,
        max_output_tokens=8000,
        timeout_s=120,
        max_attempts=max_attempts,
        base_delay_s=base_delay_s,
        client=httpx.Client(transport=transport),
        sleep=waits.append,
    )
    return provider, waits


def run_with_waits(transport: ScriptedTransport, max_attempts=3, base_delay_s=2):
    provider, waits = provider_with_waits(transport, max_attempts, base_delay_s)
    try:
        return provider.complete(MESSAGES, json_schema=SCHEMA, max_tokens=8000), waits
    except ProviderError as error:
        return error, waits


def test_ac8_503_503_200_succeeds_after_waiting_2_then_4_seconds():
    transport = ScriptedTransport(error_reply(503), error_reply(503), reply())

    completion, waits = run_with_waits(transport)

    assert completion.text == '{"title": "Hi"}'
    assert waits == [2, 4]
    assert len(transport.requests) == 3


def test_ac8_503_three_times_is_unavailable_with_no_wait_after_the_last_attempt():
    transport = ScriptedTransport(error_reply(503), error_reply(503), error_reply(503))

    error, waits = run_with_waits(transport)

    assert isinstance(error, ProviderError)
    assert error.reason == "unavailable"
    assert error.status_code == 503
    assert error.detail == "gave up after 3 attempts; last: HTTP 503: Upstream trouble"
    assert waits == [2, 4]
    assert len(transport.requests) == 3


def test_ac8_backoff_doubles_from_the_configured_base_delay():
    transport = ScriptedTransport(*[error_reply(500)] * 4, reply())

    completion, waits = run_with_waits(transport, max_attempts=5, base_delay_s=0.5)

    assert completion.text == '{"title": "Hi"}'
    assert waits == [0.5, 1, 2, 4]


def test_ac8_one_attempt_means_no_retry_and_no_wait():
    transport = ScriptedTransport(error_reply(503))

    error, waits = run_with_waits(transport, max_attempts=1)

    assert error.reason == "unavailable"
    assert waits == []
    assert len(transport.requests) == 1


@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504, 599])
def test_ac8_retryable_status_is_retried(status):
    transport = ScriptedTransport(error_reply(status), reply())

    completion, waits = run_with_waits(transport)

    assert completion.text == '{"title": "Hi"}'
    assert waits == [2]


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectError("Connection refused"),
        httpx.ConnectTimeout("connect timed out"),
        httpx.ReadTimeout("read timed out"),
    ],
)
def test_ac8_timeouts_and_connection_errors_are_retried(failure):
    transport = ScriptedTransport(failure, reply())

    completion, waits = run_with_waits(transport)

    assert completion.text == '{"title": "Hi"}'
    assert waits == [2]


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ReadError("connection reset"),
        httpx.WriteTimeout("write timed out"),
        httpx.RemoteProtocolError("Server disconnected without sending a response."),
    ],
)
def test_ac8_other_transport_errors_fail_at_once_as_unavailable(failure):
    transport = ScriptedTransport(failure, reply())

    error, waits = run_with_waits(transport)

    assert error.reason == "unavailable"
    assert waits == []


def test_ac8_connection_errors_every_time_are_unavailable_after_all_attempts():
    transport = ScriptedTransport(*[httpx.ConnectError("Connection refused")] * 3)

    error, waits = run_with_waits(transport)

    assert error.reason == "unavailable"
    assert error.status_code is None
    assert error.detail == "gave up after 3 attempts; last: ConnectError: Connection refused"
    assert waits == [2, 4]


def test_ac8_unsupported_protocol_fails_at_once_as_unavailable():
    transport = ScriptedTransport(httpx.UnsupportedProtocol("Request URL has an unsupported protocol"))

    error, waits = run_with_waits(transport)

    assert error.reason == "unavailable"
    assert waits == []
    assert len(transport.requests) == 1


def test_ac8_429_with_retry_after_waits_that_long():
    transport = ScriptedTransport(error_reply(429, headers={"Retry-After": "7"}), reply())

    completion, waits = run_with_waits(transport)

    assert completion.text == '{"title": "Hi"}'
    assert waits == [7]


def test_ac8_429_retry_after_is_capped_at_60_seconds():
    transport = ScriptedTransport(error_reply(429, headers={"Retry-After": "3600"}), reply())

    _, waits = run_with_waits(transport)

    assert waits == [60]


@pytest.mark.parametrize("retry_after", [None, "0", "soon", "Wed, 21 Oct 2026 07:28:00 GMT", "-5", "nan", "inf"])
def test_ac8_429_without_a_usable_retry_after_uses_the_normal_wait(retry_after):
    headers = {} if retry_after is None else {"Retry-After": retry_after}
    transport = ScriptedTransport(error_reply(429, headers=headers), error_reply(429, headers=headers), reply())

    _, waits = run_with_waits(transport)

    assert waits == [2, 4]


def test_ac8_retry_after_on_a_503_is_ignored():
    transport = ScriptedTransport(error_reply(503, headers={"Retry-After": "30"}), reply())

    _, waits = run_with_waits(transport)

    assert waits == [2]


def test_ac8_retry_after_does_not_add_a_wait_after_the_last_attempt():
    transport = ScriptedTransport(*[error_reply(429, headers={"Retry-After": "7"})] * 3)

    error, waits = run_with_waits(transport)

    assert error.reason == "unavailable"
    assert waits == [7, 7]


@pytest.mark.parametrize(
    ("status", "reason"),
    [(400, "bad_request"), (401, "auth_failed"), (402, "no_credits"), (403, "refused"), (404, "model_not_found")],
)
def test_ac8_fail_at_once_statuses_make_one_call_and_never_wait(status, reason):
    transport = ScriptedTransport(error_reply(status))

    error, waits = run_with_waits(transport)

    assert error.reason == reason
    assert waits == []
    assert len(transport.requests) == 1


def test_ac8_non_json_200_fails_at_once_as_bad_response():
    transport = ScriptedTransport(httpx.Response(200, content=b"<html>Bad gateway</html>"))

    error, waits = run_with_waits(transport)

    assert error.reason == "bad_response"
    assert waits == []
    assert len(transport.requests) == 1


def test_ac8_200_with_error_502_is_retried():
    transport = ScriptedTransport(ok_with_error_object(502), reply())

    completion, waits = run_with_waits(transport)

    assert completion.text == '{"title": "Hi"}'
    assert waits == [2]


def test_ac8_200_with_error_502_every_time_is_unavailable():
    transport = ScriptedTransport(*[ok_with_error_object(502)] * 3)

    error, waits = run_with_waits(transport)

    assert error.reason == "unavailable"
    assert error.detail == "gave up after 3 attempts; last: HTTP 200 with error 502: Provider returned error"
    assert waits == [2, 4]


@pytest.mark.parametrize(
    ("code", "reason"),
    [(400, "bad_request"), (401, "auth_failed"), (402, "no_credits"), (403, "refused"), (404, "model_not_found"), (422, "bad_request")],
)
def test_ac8_200_with_error_object_is_classified_by_its_code(code, reason):
    transport = ScriptedTransport(ok_with_error_object(code))

    error, waits = run_with_waits(transport)

    assert error.reason == reason
    assert error.status_code == 200
    assert error.detail == f"HTTP 200 with error {code}: Provider returned error"
    assert waits == []
    assert len(transport.requests) == 1


@pytest.mark.parametrize("code", ["502", None, True, 502.5, {"nested": 1}])
def test_ac8_200_with_error_object_and_non_numeric_code_is_bad_response(code):
    transport = ScriptedTransport(ok_with_error_object(code))

    error, waits = run_with_waits(transport)

    assert error.reason == "bad_response"
    assert waits == []
    assert len(transport.requests) == 1


def test_ac8_finish_reason_length_is_truncated_and_not_retried():
    body = {"choices": [{"message": {"content": '{"title": "Hal'}, "finish_reason": "length"}]}
    transport = ScriptedTransport(reply(json_body=body))

    error, waits = run_with_waits(transport)

    assert error.reason == "truncated"
    assert '"Hal' not in error.detail
    assert waits == []
    assert len(transport.requests) == 1


def test_ac8_finish_reason_content_filter_is_refused_and_not_retried():
    body = {"choices": [{"message": {"content": "secret reply"}, "finish_reason": "content_filter"}]}
    transport = ScriptedTransport(reply(json_body=body))

    error, waits = run_with_waits(transport)

    assert error.reason == "refused"
    assert "secret reply" not in error.detail
    assert waits == []
    assert len(transport.requests) == 1


def test_ac8_null_content_with_stop_goes_on_as_an_empty_string():
    body = {"choices": [{"message": {"content": None}, "finish_reason": "stop"}]}

    completion, waits = run_with_waits(ScriptedTransport(reply(json_body=body)))

    assert completion.text == ""
    assert waits == []


def test_ac8_unavailable_detail_never_holds_the_key_and_stays_within_500_characters():
    long_message = f"{FAKE_KEY} " + "x" * 2000
    transport = ScriptedTransport(*[reply(503, {"error": {"code": 503, "message": long_message}})] * 3)

    error, _ = run_with_waits(transport)

    assert FAKE_KEY not in str(error)
    assert len(error.detail) == 500


def summary_reply(content: str) -> httpx.Response:
    return reply(json_body={"choices": [{"message": {"content": content}, "finish_reason": "stop"}]})


def summarize_general_meeting(provider: OpenRouterProvider):
    transcript = Transcript(
        transcription_model="mlx-community/whisper-large-v3-turbo",
        language="en",
        speaker_labels=False,
        segments=[Segment(start=0.0, end=4.0, text="Let's lock the budget at 40k.", speaker=None)],
    )
    meeting = MeetingDetails(meeting_type="general", client=None, meeting_date=date(2026, 11, 22))
    return summarize_transcript(transcript, meeting, provider, datetime(2026, 11, 22, 14, 30, tzinfo=UTC))


def test_ac8_corrective_turn_gets_its_own_full_retry_budget():
    valid = json.dumps({"title": "Budget sync", "summary": "We fixed the budget."})
    transport = ScriptedTransport(
        summary_reply("Sure! Here it is"), error_reply(503), error_reply(503), summary_reply(valid)
    )
    provider, waits = provider_with_waits(transport)

    summary = summarize_general_meeting(provider)

    assert summary.content["title"] == "Budget sync"
    assert waits == [2, 4]
    assert len(transport.requests) == 4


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


def test_ac10_raw_response_never_holds_the_key_after_an_invalid_json_run(tmp_path):
    transport = ScriptedTransport(summary_reply("Not JSON at all"), summary_reply("Still {not} JSON"))
    provider, _ = provider_with_waits(transport)

    with pytest.raises(SummarizationFailed) as raised:
        summarize_general_meeting(provider)
    write_raw_response(raised.value.raw_replies, tmp_path)

    raw_response = (tmp_path / "raw_response.txt").read_text(encoding="utf-8")
    assert raised.value.reason == "invalid_json"
    assert raw_response == "Not JSON at all\n--- reply 2 ---\nStill {not} JSON"
    assert FAKE_KEY not in raw_response
    assert all(request.headers["Authorization"] == f"Bearer {FAKE_KEY}" for request in transport.requests)


def test_ac8_null_content_goes_to_repair_and_the_corrective_turn():
    valid = json.dumps({"title": "Budget sync", "summary": "We fixed the budget."})
    null_content = reply(json_body={"choices": [{"message": {"content": None}, "finish_reason": "stop"}]})
    transport = ScriptedTransport(null_content, summary_reply(valid))
    provider, waits = provider_with_waits(transport)

    summary = summarize_general_meeting(provider)

    corrective_messages = json.loads(transport.requests[1].content)["messages"]
    assert summary.content["title"] == "Budget sync"
    assert [message["content"] for message in corrective_messages[1:2]] == [""]
    assert waits == []


def test_ac8_status_outside_4xx_and_5xx_fails_at_once_as_unavailable():
    transport = ScriptedTransport(reply(302, {"error": {"code": 302, "message": "Moved"}}), reply())

    error, waits = run_with_waits(transport)

    assert error.reason == "unavailable"
    assert error.status_code == 302
    assert len(transport.requests) == 1
    assert waits == []


def test_ac8_error_body_without_a_message_still_names_the_status():
    transport = RecordingTransport(401, content=b"<html>Unauthorized</html>")

    with pytest.raises(ProviderError) as raised:
        make_provider(transport).complete(MESSAGES, json_schema=SCHEMA, max_tokens=8000)

    assert raised.value.reason == "auth_failed"
    assert raised.value.detail == "HTTP 401: no error message"


def test_ac7_without_an_injected_client_each_call_opens_and_closes_its_own_client(monkeypatch):
    transport = RecordingTransport()
    opened: list[httpx.Client] = []
    real_client = httpx.Client

    def recording_client(**kwargs):
        client = real_client(transport=transport, **kwargs)
        opened.append(client)
        return client

    monkeypatch.setattr(httpx, "Client", recording_client)
    provider = OpenRouterProvider(
        api_key=FAKE_KEY,
        model="anthropic/claude-haiku-5.5",
        context_tokens=200_000,
        max_output_tokens=8000,
        timeout_s=45,
        max_attempts=3,
        base_delay_s=2,
    )

    provider.complete(MESSAGES, json_schema=SCHEMA, max_tokens=8000)
    provider.complete(MESSAGES, json_schema=SCHEMA, max_tokens=8000)

    assert len(opened) == 2
    assert all(client.is_closed for client in opened)
    assert opened[0].timeout == httpx.Timeout(45, connect=10)
    assert transport.requests[0].headers["Authorization"] == f"Bearer {FAKE_KEY}"
