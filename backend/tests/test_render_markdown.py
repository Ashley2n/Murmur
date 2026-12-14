"""The pure render step: summary checks, frontmatter, body and escaping (spec 0005 T2)."""

from datetime import UTC, date, datetime
from pathlib import Path

import re

import pytest
import yaml
from pydantic import ValidationError

from murmur import render as render_module
from murmur.render import NoteDetails, RenderFailed, escape_model_text, render_note_markdown
from murmur.summarize import FRONTMATTER_PATTERN, Summary
from murmur.transcribe import Segment, Transcript

FIXTURES = Path(__file__).parent / "fixtures"


def general_content(**overrides):
    content = {
        "title": "Acme Q4 Scope Review",
        "summary": "We agreed the Q4 scope and moved the launch to November.",
        "key_points": ["Scope cut to three features"],
        "decisions": [],
        "my_actions": [{"task": "Send revised scope", "due": "Thursday"}],
        "their_actions": [],
        "open_questions": [],
        "people_mentioned": ["Dana"],
    }
    return content | overrides


def make_summary(content=None, **overrides) -> Summary:
    fields = {
        "content": general_content() if content is None else content,
        "provider": "openrouter",
        "model": "openrouter/free",
        "prompt_version": "general@1",
        "input_tokens": 1200,
        "output_tokens": 300,
        "cost_usd": 0.0,
        "created_at": datetime(2026, 10, 12, 15, 30, tzinfo=UTC),
    }
    return Summary(**(fields | overrides))


def make_transcript() -> Transcript:
    return Transcript(
        transcription_model="mlx-community/whisper-large-v3-turbo",
        language="en",
        speaker_labels=False,
        segments=[
            Segment(start=0.0, end=2534.9, text="secret words", speaker=None),
            Segment(start=10.0, end=20.0, text="more secret words", speaker=None),
        ],
    )


def make_details(**overrides) -> NoteDetails:
    fields = {
        "meeting_id": "2026-10-12_1430_a1b2",
        "meeting_date": date(2026, 10, 12),
        "meeting_type": "general",
        "client": "Acme",
        "confidential": False,
        "consent": None,
        "meeting_folder": Path("/tmp/vault-test/meetings/2026-10-12_1430_a1b2"),
    }
    return NoteDetails(**(fields | overrides))


def render(content=None, summary_overrides=None, **detail_overrides):
    summary = make_summary(content, **(summary_overrides or {}))
    return render_note_markdown(summary, make_transcript(), make_details(**detail_overrides))


def test_ac4_general_fixture_renders_byte_for_byte_to_the_golden_example():
    note = render()
    expected = (FIXTURES / "general-note.md").read_bytes()
    assert note.markdown.encode("utf-8") == expected
    assert note.title == "Acme Q4 Scope Review"


@pytest.mark.parametrize(
    ("text", "escaped"),
    [
        ("plain words", "plain words"),
        # Backslash first, so a model backslash can never cancel a later escape.
        ("\\#tag", "\\\\\\#tag"),
        ("a & b < c", "a &amp; b &lt; c"),
        ("<iframe src=x>", "&lt;iframe src=x>"),
        ("#budget C# #1 #é", "\\#budget C\\# \\#1 \\#é"),
        ('`$= dv.el("b","x")`', '\\`\\$= dv.el("b","x")\\`'),
        ("![[secret]]", "!\\[\\[secret]]"),
        ("[click](https://x)", "\\[click](https\\://x)"),
        ("[^1]", "\\[^1]"),
        ("$$x$$", "\\$\\$x\\$\\$"),
        ("%%hide%%", "\\%\\%hide\\%\\%"),
        ("owner:: me", "owner:\\: me"),
        ("a:::b", "a:\\:\\:b"),
        ("## Fake", "\\#\\# Fake"),
        ("- [ ] fake task #meeting", "\\- \\[ ] fake task \\#meeting"),
        ("1. item", "1\\. item"),
        ("12) item", "12\\) item"),
        ("___", "\\___"),
        ("~~~", "\\~~~"),
        ("> [!warning]", "\\> \\[!warning]"),
        ("+ x", "\\+ x"),
        ("* x", "\\* x"),
        ("===", "\\==="),
        ("  - indented", "  \\- indented"),
        ("first\n> quote\n2. item", "first\n\\> quote\n2\\. item"),
        # Tables: every pipe, anywhere in the line.
        ("| a | b |", "\\| a \\| b \\|"),
        ("| --- | --- |", "\\| --- \\| --- \\|"),
        ("\\|", "\\\\\\|"),
        # Bare-URL autolinks: the colon of any scheme, and the dot after a word-start `www`.
        ("https://x.y/z", "https\\://x.y/z"),
        ("see HTTP://x.y", "see HTTP\\://x.y"),
        ("obsidian://open?vault=x", "obsidian\\://open?vault=x"),
        ("git+ssh://host", "git+ssh\\://host"),
        ("www.example.com", "www\\.example.com"),
        ("(WWW.example.com) _www.x", "(WWW\\.example.com) _www\\.x"),
        ("awww.x wwwx.y", "awww.x wwwx.y"),
        # Only at the start of a line: mid-line markers stay as they are.
        ("a - b > c 1. d", "a - b > c 1. d"),
    ],
)
def test_ac16_escape_model_text_neutralizes_markdown_obsidian_and_dataview_syntax(text, escaped):
    assert escape_model_text(text) == escaped


GENERAL_HEADINGS = [
    "Summary",
    "Key points",
    "Decisions",
    "My action items",
    "Their action items / waiting on",
    "Open questions",
    "People mentioned",
]

INJECTION_LINES = [
    "#budget",
    '`$= dv.el("b","x")`',
    "\\`$= x`",
    "\\#tag",
    "![[secret]]",
    "[click](https://x)",
    "[^1]",
    "owner:: me",
    "$$x$$",
    "<iframe src=x>",
    "%%hide%%",
    "## Fake",
    "- [ ] fake task #meeting",
    "1. item",
    "___",
    "~~~",
    "> [!warning]",
    "| a | b |",
    "| --- | --- |",
    "https://x.y/z",
    "www.example.com",
]


def split_note(markdown):
    match = FRONTMATTER_PATTERN.match(markdown)
    assert match is not None
    return yaml.safe_load(match.group(1)), match.group(2)


def section_bodies(body):
    """Heading -> body lines, cut at the `---` line above the transcript link."""
    main, _, _ = body.rpartition("\n---\n")
    bodies = {}
    for chunk in main.split("\n## ")[1:]:
        heading, _, rest = chunk.partition("\n")
        bodies[heading] = rest.strip("\n").split("\n")
    return bodies


def unescaped(characters, text):
    """Each listed character preceded by an even number of backslashes, so Markdown still reads it."""
    return re.findall(rf"(?<!\\)(?:\\\\)*[{re.escape(characters)}]", text)


def test_ac16_injection_text_in_every_body_string_renders_as_plain_text():
    content = general_content(
        summary="\n".join(INJECTION_LINES),
        key_points=INJECTION_LINES,
        my_actions=[{"task": "#budget `$= x` [[secret]]", "due": "owner:: me"}],
        people_mentioned=["<b>Dana</b> & co"],
    )
    note = render(content)
    _, body = split_note(note.markdown)
    lines = body.split("\n")

    assert [line[3:] for line in lines if line.startswith("#")] == GENERAL_HEADINGS
    assert [line for line in lines if line.startswith("- [ ]")] == [
        "- [ ] \\#budget \\`\\$= x\\` \\[\\[secret]] (due: owner:\\: me) #meeting"
    ]
    assert not any(line.startswith((">", "1.", "___", "~~~")) for line in lines)
    model_lines = [line.removeprefix("- ") for line in lines if line and not line.startswith(("## ", "- [ ]", "Transcript: ", "---"))]
    model_text = "\n".join(model_lines)
    assert unescaped("`[#$|", model_text) == []
    assert re.findall(r"[a-z]://|(?<![a-z0-9])www\.", model_text, re.IGNORECASE) == []
    assert "%%" not in body and "::" not in body and "<" not in body
    assert "&lt;b>Dana&lt;/b> &amp; co" in model_text
    bodies = section_bodies(body)
    assert bodies["Summary"] == [escape_model_text(line) for line in INJECTION_LINES]
    assert bodies["Key points"] == [f"- {escape_model_text(line)}" for line in INJECTION_LINES]


def test_ac4_text_splits_only_on_normalized_newlines_and_drops_control_characters():
    note = render(general_content(summary="  one\r\ntwo\u2028three\x0bfour \r\r\n\n\n  five  \x85"))
    bodies = section_bodies(split_note(note.markdown)[1])
    assert bodies["Summary"] == ["one", "twothreefour", "", "five"]


def test_ac4_bullets_collapse_whitespace_and_drop_blank_items():
    note = render(general_content(key_points=["a\nb \t c ", "   ", "\x0b"], decisions=["\u2028"]))
    bodies = section_bodies(split_note(note.markdown)[1])
    assert bodies["Key points"] == ["- a b c"]
    assert bodies["Decisions"] == ["None."]


def test_ac4_a_text_section_left_blank_by_control_characters_renders_none():
    bodies = section_bodies(split_note(render(general_content(summary="\x01\x7f")).markdown)[1])
    assert bodies["Summary"] == ["None."]


def test_ac5_a_task_without_a_due_or_with_a_blank_due_has_no_due_part():
    content = general_content(
        my_actions=[
            {"task": "Book  the\nroom", "due": None},
            {"task": "Call Dana", "due": "  \n "},
            {"task": "Send notes", "due": " next\nweek "},
        ]
    )
    bodies = section_bodies(split_note(render(content).markdown)[1])
    assert bodies["My action items"] == [
        "- [ ] Book the room #meeting",
        "- [ ] Call Dana #meeting",
        "- [ ] Send notes (due: next week) #meeting",
    ]


def test_ac4_note_ends_with_exactly_one_newline():
    assert render().markdown.endswith(")\n")


def test_ac6_note_never_contains_transcript_text_and_links_an_encoded_absolute_uri():
    note = render(meeting_folder=Path("/tmp/vault test/meetings/2026-10-12_1430_a1b2"))
    assert "secret words" not in note.markdown
    assert note.markdown.endswith(
        "\n\n---\n\nTranscript: [transcript.md](file:///tmp/vault%20test/meetings/2026-10-12_1430_a1b2/transcript.md)\n"
    )


def test_ac7_a_confidential_note_starts_its_body_with_a_warning_callout():
    note = render(confidential=True)
    frontmatter, body = split_note(note.markdown)
    assert frontmatter["confidential"] is True
    assert body.startswith("\n> [!warning] Confidential\n\n## Summary\n")


def test_ac7_a_normal_note_has_no_callout():
    assert "[!warning]" not in render().markdown


@pytest.mark.parametrize("title", ['Q4: "Scope" #review - draft', "yes", "null", "- leading dash", "Réunion: 50% #1"])
def test_ac3_frontmatter_round_trips_through_safe_load(title):
    note = render(general_content(title=title), client=None, consent=True)
    frontmatter, _ = split_note(note.markdown)
    assert frontmatter == {
        "title": title,
        "type": "meeting",
        "status": "done",
        "tags": ["meeting", "meeting/general"],
        "aliases": [],
        "created": date(2026, 10, 12),
        "source": "murmur",
        "related": [],
        "meeting_id": "2026-10-12_1430_a1b2",
        "meeting_type": "general",
        "duration": "42m",
        "client": None,
        "confidential": False,
        "consent": True,
        "provider": "openrouter",
        "model": "openrouter/free",
        "prompt_version": "general@1",
    }
    assert note.title == title


def test_ac11_note_uses_the_validated_title_trimmed_to_eight_words():
    note = render(general_content(title="  one two three four five six seven eight nine ten  "))
    assert note.title == "one two three four five six seven eight"
    assert split_note(note.markdown)[0]["title"] == note.title


@pytest.mark.parametrize("prompt_version", ["general@0", "general1", "general@1\n", "General@1", "general@01"])
def test_ac11_a_malformed_prompt_version_is_a_mismatch(prompt_version):
    with pytest.raises(RenderFailed) as raised:
        render(summary_overrides={"prompt_version": prompt_version})
    assert raised.value.reason == "prompt_version_mismatch"
    assert "meeting type is general" in raised.value.detail


def test_ac11_a_summary_for_another_meeting_type_is_a_mismatch_before_any_prompt_is_read(monkeypatch):
    monkeypatch.setattr(render_module, "load_prompt_template", lambda meeting_type: pytest.fail("prompt read"))
    with pytest.raises(RenderFailed) as raised:
        render(summary_overrides={"prompt_version": "standup@1"})
    assert raised.value.reason == "prompt_version_mismatch"
    assert raised.value.detail == "summary is standup@1, meeting type is general; run summarize again"


def test_ac11_an_unknown_meeting_type_names_the_available_ones():
    with pytest.raises(RenderFailed) as raised:
        render(summary_overrides={"prompt_version": "standup@1"}, meeting_type="standup")
    assert raised.value.reason == "unknown_meeting_type"
    assert "available: general" in raised.value.detail


def broken_template_error(kind):
    if kind == "ValueError":
        return ValueError("prompt template 'general' has no `---` frontmatter block")
    try:
        NoteDetails.model_validate({})
    except ValidationError as error:
        return error


@pytest.mark.parametrize("kind", ["ValueError", "ValidationError"])
def test_ac11_a_broken_prompt_file_is_an_invalid_prompt_template(monkeypatch, kind):
    def broken(meeting_type):
        raise broken_template_error(kind)

    monkeypatch.setattr(render_module, "load_prompt_template", broken)
    with pytest.raises(RenderFailed) as raised:
        render()
    assert (raised.value.reason, raised.value.detail) == ("invalid_prompt_template", kind)


def test_ac11_a_summary_from_an_older_prompt_version_must_be_summarized_again():
    with pytest.raises(RenderFailed) as raised:
        render(summary_overrides={"prompt_version": "general@2"})
    assert raised.value.reason == "prompt_version_mismatch"
    assert raised.value.detail == "summary is general@2, current prompt is general@1; run summarize again"


def test_ac11_content_that_fails_validation_names_fields_never_values():
    content = general_content(secret_key="confidential words")
    del content["summary"]
    with pytest.raises(RenderFailed) as raised:
        render(content)
    assert raised.value.reason == "invalid_summary"
    assert "summary: missing" in raised.value.detail
    assert "<unknown key>" in raised.value.detail
    assert "confidential words" not in raised.value.detail and "secret_key" not in raised.value.detail
