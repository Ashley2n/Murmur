import ast
import json
import os
import re
from datetime import UTC, date, datetime
from pathlib import Path

import jinja2
import pytest
from pydantic import ValidationError

import murmur.summarize as summarize_module
from murmur.providers.base import Completion, Message, ProviderError
from murmur.summarize import (
    MeetingDetails,
    Summary,
    SummarizationFailed,
    build_content_model,
    inline_schema_refs,
    load_prompt_template,
    parse_prompt_template,
    render_prompt,
    request_completion,
    summarize_transcript,
    write_raw_response,
    write_summary_file,
)
from murmur.transcribe import Segment, Transcript

CREATED_AT = datetime(2026, 11, 22, 14, 30, tzinfo=UTC)
GENERAL_KEYS = ["summary", "key_points", "decisions", "my_actions", "their_actions", "open_questions", "people_mentioned"]

VALID_CONTENT = {
    "title": "Budget review with the design team",
    "summary": "We agreed the Q1 budget and the launch date.",
    "key_points": ["Budget is fixed at 40k"],
    "decisions": ["Launch on 3 March"],
    "my_actions": [{"task": "Send the revised plan", "due": "Thursday"}],
    "their_actions": ["Sam books the venue"],
    "open_questions": [],
    "people_mentioned": ["Sam"],
}

TEMPLATE_HEADER = """---
id: sample
name: Sample
version: 1
sections:
  - {key: summary, heading: Summary, kind: text}
---
"""


class FakeProvider:
    """Satisfies the Provider protocol with no network (R9, spec 0002 AC-5)."""

    name = "fake"
    is_local = True
    context_tokens = 200_000
    max_output_tokens = 8000

    def __init__(self, replies=None, error=None, model="fake/model-1", cost_usd=0.0012):
        self.replies = list(replies or [json.dumps(VALID_CONTENT)])
        self.error = error
        self.error_after_replies = None
        self.models = None
        self.costs = None
        self.model = model
        self.cost_usd = cost_usd
        self.calls = []

    def complete(self, messages, *, json_schema, max_tokens):
        call_index = len(self.calls)
        self.calls.append({"messages": list(messages), "json_schema": json_schema, "max_tokens": max_tokens})
        if self.error is not None:
            raise self.error
        if not self.replies and self.error_after_replies is not None:
            raise self.error_after_replies
        return Completion(
            text=self.replies.pop(0),
            model=self.models[call_index] if self.models else self.model,
            input_tokens=1200,
            output_tokens=300,
            cost_usd=self.costs[call_index] if self.costs else self.cost_usd,
        )


def make_transcript(speaker_labels=False) -> Transcript:
    speaker = "Me" if speaker_labels else None
    return Transcript(
        transcription_model="mlx-community/whisper-large-v3-turbo",
        language="en",
        speaker_labels=speaker_labels,
        segments=[
            Segment(start=0.0, end=4.0, text="Let's lock the budget at 40k.", speaker=speaker),
            Segment(start=3725.0, end=3729.0, text="I'll send the plan Thursday.", speaker=speaker),
        ],
    )


def general_meeting(client: str | None = "Acme") -> MeetingDetails:
    return MeetingDetails(meeting_type="general", client=client, meeting_date=date(2026, 11, 22))


def make_summary(**overrides) -> Summary:
    fields = {
        "content": dict(VALID_CONTENT),
        "provider": "openrouter",
        "model": "anthropic/claude-haiku-5.5",
        "prompt_version": "general@1",
        "input_tokens": 1200,
        "output_tokens": 300,
        "cost_usd": 0.0012,
        "created_at": CREATED_AT,
    }
    return Summary(**(fields | overrides))


# --- AC-1: happy path ---------------------------------------------------------------------------


def test_ac1_returns_summary_with_every_run_fact():
    provider = FakeProvider()

    summary = summarize_transcript(make_transcript(), general_meeting(), provider, CREATED_AT)

    assert summary.content == VALID_CONTENT
    assert summary.provider == "fake"
    assert summary.model == "fake/model-1"
    assert summary.prompt_version == "general@1"
    assert (summary.input_tokens, summary.output_tokens, summary.cost_usd) == (1200, 300, 0.0012)
    assert summary.created_at == CREATED_AT


def test_ac1_content_validates_against_the_general_template():
    summary = summarize_transcript(make_transcript(), general_meeting(), FakeProvider(), CREATED_AT)

    content_model = build_content_model(load_prompt_template("general"))
    assert content_model.model_validate(summary.content).model_dump(mode="json") == summary.content


def test_ac1_sends_one_user_message_with_schema_and_output_cap():
    provider = FakeProvider()

    summarize_transcript(make_transcript(), general_meeting(), provider, CREATED_AT)

    [call] = provider.calls
    assert [message.role for message in call["messages"]] == ["user"]
    assert call["max_tokens"] == provider.max_output_tokens
    assert set(call["json_schema"]["properties"]) == {"title", *GENERAL_KEYS}


def test_ac1_keeps_a_null_cost():
    summary = summarize_transcript(make_transcript(), general_meeting(), FakeProvider(cost_usd=None), CREATED_AT)

    assert summary.cost_usd is None


# --- AC-2: template loading, validation and rendering -------------------------------------------


def test_ac2_general_loads_from_the_installed_package():
    template = load_prompt_template("general")

    assert (template.id, template.name, template.version) == ("general", "General meeting", 1)
    assert [section.key for section in template.sections] == GENERAL_KEYS
    assert [section.kind for section in template.sections] == [
        "text", "bullets", "bullets", "tasks", "bullets", "bullets", "bullets"
    ]
    assert template.body.startswith("You are a precise meeting note-taker.")


@pytest.mark.parametrize("meeting_type", ["nope", "General", "../general", "general\n", "client-call", ""])
def test_ac2_bad_or_missing_type_fails_and_names_the_available_types(meeting_type):
    with pytest.raises(SummarizationFailed) as raised:
        load_prompt_template(meeting_type)

    assert raised.value.reason == "unknown_meeting_type"
    assert "available: general" in raised.value.detail


def test_ac2_unknown_type_makes_no_provider_call(monkeypatch):
    provider = FakeProvider()
    # MeetingDetails already rejects bad names, so a well formed name with no file is the path left.
    meeting = MeetingDetails(meeting_type="lecture", client=None, meeting_date=date(2026, 11, 22))

    with pytest.raises(SummarizationFailed, match="unknown_meeting_type"):
        summarize_transcript(make_transcript(), meeting, provider, CREATED_AT)

    assert provider.calls == []


@pytest.mark.parametrize(
    ("header_line", "replacement"),
    [
        ("version: 1", "version: 1.0"),
        ("version: 1", 'version: "1"'),
        ("version: 1", "version: true"),
        ("version: 1", "version: 0"),
        ("kind: text", "kind: paragraph"),
        ("key: summary", "key: title"),
        ("key: summary", "key: Summary"),
        ("name: Sample", "name: Sample\nauthor: me"),
    ],
)
def test_ac2_rejects_invalid_frontmatter(header_line, replacement):
    text = TEMPLATE_HEADER.replace(header_line, replacement, 1) + "Body\n"

    with pytest.raises(ValidationError):
        parse_prompt_template(text, expected_id="sample")


def test_ac2_rejects_duplicate_section_keys():
    duplicate = "  - {key: summary, heading: Again, kind: text}\n---\n"
    text = TEMPLATE_HEADER.removesuffix("---\n") + duplicate + "Body\n"

    with pytest.raises(ValidationError, match="duplicate section keys: summary"):
        parse_prompt_template(text, expected_id="sample")


def test_ac2_rejects_a_template_with_no_sections():
    text = "---\nid: sample\nname: Sample\nversion: 1\nsections: []\n---\nBody\n"

    with pytest.raises(ValidationError, match="sections"):
        parse_prompt_template(text, expected_id="sample")


def test_ac2_rejects_an_id_that_differs_from_the_file_name():
    with pytest.raises(ValueError, match="does not match its file name"):
        parse_prompt_template(TEMPLATE_HEADER + "Body\n", expected_id="other")


def test_ac2_rejects_a_file_without_frontmatter():
    with pytest.raises(ValueError, match="frontmatter"):
        parse_prompt_template("Just a body\n", expected_id="sample")


def test_ac2_body_keeps_later_dashes():
    template = parse_prompt_template(TEMPLATE_HEADER + "Before\n---\nAfter\n", expected_id="sample")

    assert template.body == "Before\n---\nAfter\n"


def test_ac2_rendered_prompt_holds_every_variable():
    template = load_prompt_template("general")

    prompt = render_prompt(template, make_transcript(), general_meeting(client="Acme"))

    assert "Meeting type: General meeting." in prompt
    assert "Date: 2026-11-22." in prompt
    assert "Client: Acme." in prompt
    assert "title, " + ", ".join(GENERAL_KEYS) in prompt
    # transcript.md line format, including an hour past the start.
    assert "**[00:00:00]** Let's lock the budget at 40k." in prompt
    assert "**[01:02:05]** I'll send the plan Thursday." in prompt


def test_ac2_missing_client_shows_as_na():
    prompt = render_prompt(load_prompt_template("general"), make_transcript(), general_meeting(client=None))

    assert "Client: n/a." in prompt


def test_ac2_speaker_note_only_when_labels_are_missing():
    template = load_prompt_template("general")

    without_labels = render_prompt(template, make_transcript(speaker_labels=False), general_meeting())
    with_labels = render_prompt(template, make_transcript(speaker_labels=True), general_meeting())

    assert "no speaker labels" in without_labels
    assert "no speaker labels" not in with_labels
    assert 'labels lines "Me"' in with_labels


def test_ac2_unknown_template_variable_fails_loudly():
    template = parse_prompt_template(TEMPLATE_HEADER + "Hello {{ attendee }}\n", expected_id="sample")

    with pytest.raises(jinja2.UndefinedError):
        render_prompt(template, make_transcript(), general_meeting())


def test_ac2_transcript_text_is_never_run_as_a_template():
    transcript = Transcript(
        transcription_model="m",
        language="en",
        speaker_labels=False,
        segments=[Segment(start=0.0, end=1.0, text="Say {{ name }} now.", speaker=None)],
    )

    prompt = render_prompt(load_prompt_template("general"), transcript, general_meeting())

    assert "Say {{ name }} now." in prompt


# --- AC-3: repair, content validation, the corrective turn and raw_response.txt -----------------

CORRECTIVE_MESSAGE = "Your previous reply was not valid JSON for this schema; return only the JSON."


@pytest.mark.parametrize(
    "wrapped",
    [
        "```json\n{body}\n```",
        "Sure! Here is the summary:\n{body}\nHope that helps.",
        "  {body}  ",
    ],
)
def test_ac3_fenced_or_surrounded_reply_is_repaired_in_one_call(wrapped):
    provider = FakeProvider([wrapped.format(body=json.dumps(VALID_CONTENT))])

    summary = summarize_transcript(make_transcript(), general_meeting(), provider, CREATED_AT)

    assert summary.content == VALID_CONTENT
    assert len(provider.calls) == 1


def test_ac3_missing_list_keys_become_empty_lists():
    reply = {"title": "Quick sync", "summary": "Nothing much."}

    summary = summarize_transcript(make_transcript(), general_meeting(), FakeProvider([json.dumps(reply)]), CREATED_AT)

    for key in ["key_points", "decisions", "my_actions", "their_actions", "open_questions", "people_mentioned"]:
        assert summary.content[key] == []


def test_ac3_bad_reply_then_good_reply_succeeds_after_exactly_two_calls():
    bad = "Sure! Here it is"
    provider = FakeProvider([bad, json.dumps(VALID_CONTENT)])

    summary = summarize_transcript(make_transcript(), general_meeting(), provider, CREATED_AT)

    assert summary.content == VALID_CONTENT
    assert len(provider.calls) == 2


def test_ac3_corrective_turn_sends_the_prompt_the_bad_reply_and_the_correction():
    bad = '{"title": "No summary"}'
    provider = FakeProvider([bad, json.dumps(VALID_CONTENT)])

    summarize_transcript(make_transcript(), general_meeting(), provider, CREATED_AT)

    first, second = provider.calls
    [prompt] = first["messages"]
    assert second["messages"] == [
        prompt,
        Message(role="assistant", content=bad),
        Message(role="user", content=CORRECTIVE_MESSAGE),
    ]
    assert second["json_schema"] == first["json_schema"]
    assert second["max_tokens"] == provider.max_output_tokens


def test_ac3_stray_brace_in_trailing_text_fails_repair_and_goes_to_the_corrective_turn():
    stray = json.dumps(VALID_CONTENT) + "\nNote: the empty list was {} on purpose}"
    provider = FakeProvider([stray, json.dumps(VALID_CONTENT)])

    summary = summarize_transcript(make_transcript(), general_meeting(), provider, CREATED_AT)

    assert summary.content == VALID_CONTENT
    assert len(provider.calls) == 2


def test_ac3_corrective_turn_sums_tokens_and_cost_over_both_calls():
    provider = FakeProvider(["not json", json.dumps(VALID_CONTENT)], cost_usd=0.0012)

    summary = summarize_transcript(make_transcript(), general_meeting(), provider, CREATED_AT)

    assert (summary.input_tokens, summary.output_tokens) == (2400, 600)
    assert summary.cost_usd == pytest.approx(0.0024)


@pytest.mark.parametrize(("first_cost", "second_cost"), [(None, 0.001), (0.001, None)])
def test_ac3_summed_cost_is_none_when_either_call_has_no_cost(first_cost, second_cost):
    provider = FakeProvider(["not json", json.dumps(VALID_CONTENT)])
    provider.costs = [first_cost, second_cost]

    summary = summarize_transcript(make_transcript(), general_meeting(), provider, CREATED_AT)

    assert summary.cost_usd is None


def test_ac3_summary_names_the_model_of_the_reply_that_passed():
    provider = FakeProvider(["not json", json.dumps(VALID_CONTENT)])
    provider.models = ["fake/first", "fake/second"]

    summary = summarize_transcript(make_transcript(), general_meeting(), provider, CREATED_AT)

    assert summary.model == "fake/second"


def test_ac3_provider_error_on_the_corrective_turn_is_provider_error():
    provider = FakeProvider(["not json"])
    provider.error_after_replies = ProviderError("unavailable", "HTTP 503 after 3 attempts", status_code=503)

    with pytest.raises(SummarizationFailed) as raised:
        summarize_transcript(make_transcript(), general_meeting(), provider, CREATED_AT)

    assert raised.value.reason == "provider_error"
    assert raised.value.detail == "unavailable: HTTP 503 after 3 attempts"
    assert len(provider.calls) == 2


@pytest.mark.parametrize(
    "broken",
    [
        {"summary": "No title."},
        {"title": "   ", "summary": "Blank title."},
        {"title": "No summary"},
        {"title": "Blank summary", "summary": " "},
        {"title": "Wrong type", "summary": "x", "key_points": "not a list"},
        {"title": "Extra key", "summary": "x", "mood": "great"},
        {"title": "Bad task", "summary": "x", "my_actions": [{"task": "Do it"}]},
    ],
)
def test_ac3_invalid_content_twice_raises_invalid_json_with_both_replies(broken):
    first = json.dumps(broken)
    second = "```json\n" + json.dumps(broken) + "\n```"
    provider = FakeProvider([first, second])

    with pytest.raises(SummarizationFailed) as raised:
        summarize_transcript(make_transcript(), general_meeting(), provider, CREATED_AT)

    assert raised.value.reason == "invalid_json"
    assert raised.value.raw_replies == [first, second]
    assert len(provider.calls) == 2


def test_ac3_failure_detail_never_holds_reply_text():
    secret_words = "Project Nightingale salary figures"
    reply = json.dumps({"title": secret_words, "summary": 42, secret_words: "x"})

    with pytest.raises(SummarizationFailed) as raised:
        summarize_transcript(make_transcript(), general_meeting(), FakeProvider([reply, reply]), CREATED_AT)

    assert "Nightingale" not in raised.value.detail
    assert "salary" not in str(raised.value)
    assert "summary: string_type" in raised.value.detail
    assert "<unknown key>: extra_forbidden" in raised.value.detail


def test_ac3_non_json_reply_twice_raises_invalid_json_without_reply_text():
    replies = ["Sure! Here it is", "Sorry, {not json} again"]

    with pytest.raises(SummarizationFailed) as raised:
        summarize_transcript(make_transcript(), general_meeting(), FakeProvider(replies), CREATED_AT)

    assert raised.value.reason == "invalid_json"
    assert raised.value.raw_replies == replies
    assert "Sure" not in raised.value.detail
    assert "Sorry" not in raised.value.detail


def test_ac3_write_raw_response_joins_both_replies_with_the_reply_2_line(tmp_path):
    write_raw_response(["first reply", "second reply"], tmp_path)

    assert (tmp_path / "raw_response.txt").read_text(encoding="utf-8") == "first reply\n--- reply 2 ---\nsecond reply"
    assert list(tmp_path.iterdir()) == [tmp_path / "raw_response.txt"]


def test_ac3_write_raw_response_replaces_an_existing_file(tmp_path):
    (tmp_path / "raw_response.txt").write_text("old")

    write_raw_response(["a", "b"], tmp_path)

    assert (tmp_path / "raw_response.txt").read_text(encoding="utf-8") == "a\n--- reply 2 ---\nb"


def test_ac3_write_raw_response_leaves_no_tmp_file_when_the_rename_fails(tmp_path, monkeypatch):
    def failing_replace(source, destination):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", failing_replace)

    with pytest.raises(OSError, match="disk full"):
        write_raw_response(["a", "b"], tmp_path)

    assert list(tmp_path.iterdir()) == []


def test_ac3_raw_replies_from_a_failure_round_trip_through_write_raw_response(tmp_path):
    replies = ["Not JSON at all", "Still {not} JSON"]

    with pytest.raises(SummarizationFailed) as raised:
        summarize_transcript(make_transcript(), general_meeting(), FakeProvider(replies), CREATED_AT)
    write_raw_response(raised.value.raw_replies, tmp_path)

    assert (tmp_path / "raw_response.txt").read_text(encoding="utf-8") == (
        "Not JSON at all\n--- reply 2 ---\nStill {not} JSON"
    )


# --- AC-4: title rules ---------------------------------------------------------------------------


def test_ac4_long_title_keeps_its_first_eight_words_without_a_retry():
    reply = dict(VALID_CONTENT, title="  One two  three four five six\tseven eight nine ten ")
    provider = FakeProvider([json.dumps(reply)])

    summary = summarize_transcript(make_transcript(), general_meeting(), provider, CREATED_AT)

    assert summary.content["title"] == "One two three four five six seven eight"
    assert len(provider.calls) == 1


def test_ac4_short_title_is_only_stripped():
    reply = dict(VALID_CONTENT, title="  Budget review  ")

    summary = summarize_transcript(make_transcript(), general_meeting(), FakeProvider([json.dumps(reply)]), CREATED_AT)

    assert summary.content["title"] == "Budget review"


# --- AC-5: summarize depends only on the protocol ------------------------------------------------


def test_ac5_summarize_never_imports_a_concrete_provider():
    tree = ast.parse(Path(summarize_module.__file__).read_text())
    imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    imported |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}

    assert "murmur.providers.base" in imported
    assert not {name for name in imported if name.startswith("murmur.providers.") and name != "murmur.providers.base"}


def test_ac5_schema_sent_to_the_provider_has_no_refs():
    schema = inline_schema_refs(build_content_model(load_prompt_template("general")).model_json_schema())

    assert "$ref" not in json.dumps(schema)
    assert "$defs" not in schema
    assert schema["properties"]["my_actions"]["items"]["required"] == ["task", "due"]


def test_ac8_provider_error_becomes_summarization_failed_with_the_reason():
    provider = FakeProvider(error=ProviderError("no_credits", "HTTP 402: Insufficient credits", status_code=402))

    with pytest.raises(SummarizationFailed) as raised:
        summarize_transcript(make_transcript(), general_meeting(), provider, CREATED_AT)

    assert raised.value.reason == "provider_error"
    assert raised.value.detail == "no_credits: HTTP 402: Insufficient credits"


# --- AC-11: too long --------------------------------------------------------------------------


def test_ac11_tiny_context_raises_too_long_and_never_calls_the_provider():
    provider = FakeProvider()
    provider.context_tokens = provider.max_output_tokens + 1000 + 10

    with pytest.raises(SummarizationFailed) as raised:
        summarize_transcript(make_transcript(), general_meeting(), provider, CREATED_AT)

    assert raised.value.reason == "too_long"
    assert provider.calls == []


def test_ac11_detail_holds_only_the_estimate_and_the_budget():
    provider = FakeProvider()
    provider.context_tokens = provider.max_output_tokens + 1000 + 10

    with pytest.raises(SummarizationFailed) as raised:
        summarize_transcript(make_transcript(), general_meeting(), provider, CREATED_AT)

    assert re.fullmatch(r"estimated \d+ tokens, budget 10", raised.value.detail)


def budget_of_50_tokens() -> FakeProvider:
    provider = FakeProvider()
    provider.context_tokens = provider.max_output_tokens + 1000 + 50
    return provider


def test_ac11_estimate_equal_to_the_budget_is_allowed():
    provider = budget_of_50_tokens()
    messages = [Message(role="user", content="a" * 100), Message(role="assistant", content="b" * 100)]

    request_completion(provider, messages, json_schema={})

    assert len(provider.calls) == 1


def test_ac11_one_character_over_the_budget_counts_every_message_and_is_too_long():
    provider = budget_of_50_tokens()
    messages = [Message(role="user", content="a" * 100), Message(role="assistant", content="b" * 101)]

    with pytest.raises(SummarizationFailed) as raised:
        request_completion(provider, messages, json_schema={})

    assert raised.value.reason == "too_long"
    assert raised.value.detail == "estimated 51 tokens, budget 50"
    assert provider.calls == []


def test_ac11_corrective_turn_that_no_longer_fits_is_too_long_after_exactly_one_call():
    prompt = render_prompt(load_prompt_template("general"), make_transcript(), general_meeting())
    provider = FakeProvider(["not json " * 40, json.dumps(VALID_CONTENT)])
    provider.context_tokens = provider.max_output_tokens + 1000 + len(prompt) // 4 + 20

    with pytest.raises(SummarizationFailed) as raised:
        summarize_transcript(make_transcript(), general_meeting(), provider, CREATED_AT)

    assert raised.value.reason == "too_long"
    assert len(provider.calls) == 1


# --- AC-12: summary.json -------------------------------------------------------------------------


def test_ac12_summary_with_tasks_round_trips(tmp_path):
    summary = make_summary()

    write_summary_file(summary, tmp_path)

    loaded = Summary.model_validate_json((tmp_path / "summary.json").read_text())
    assert loaded == summary
    assert loaded.content["my_actions"] == [{"task": "Send the revised plan", "due": "Thursday"}]
    assert list(tmp_path.iterdir()) == [tmp_path / "summary.json"]


def test_ac12_replaces_an_existing_file(tmp_path):
    (tmp_path / "summary.json").write_text("old")

    write_summary_file(make_summary(), tmp_path)

    assert json.loads((tmp_path / "summary.json").read_text())["prompt_version"] == "general@1"


def test_ac12_leaves_no_tmp_file_when_the_rename_fails(tmp_path, monkeypatch):
    def failing_replace(source, destination):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", failing_replace)

    with pytest.raises(OSError, match="disk full"):
        write_summary_file(make_summary(), tmp_path)

    assert list(tmp_path.iterdir()) == []


def test_ac12_rejects_a_naive_created_at():
    with pytest.raises(ValidationError, match="timezone"):
        make_summary(created_at=datetime(2026, 11, 22, 14, 30))


def test_ac12_reading_a_file_with_an_unknown_key_fails(tmp_path):
    data = json.loads(make_summary().model_dump_json()) | {"mood": "great"}

    with pytest.raises(ValidationError, match="mood"):
        Summary.model_validate_json(json.dumps(data))


def test_ac12_meeting_details_rejects_a_bad_type_name():
    with pytest.raises(ValidationError):
        MeetingDetails(meeting_type="../general", client=None, meeting_date=date(2026, 11, 22))


def test_message_rejects_a_system_role():
    with pytest.raises(ValidationError):
        Message(role="system", content="x")
