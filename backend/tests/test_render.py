import dataclasses
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from murmur.providers.base import DETAIL_MAX_CHARACTERS
from murmur.render import NoteDetails, RenderedNote, RenderFailed, format_duration, slugify_title, transcript_duration_seconds
from murmur.transcribe import Segment, Transcript


@pytest.mark.parametrize(
    ("title", "slug"),
    [
        ("Acme Q4 Scope Review", "acme-q4-scope-review"),
        ("Réunion équipe", "reunion-equipe"),
        ("Straße Planung", "strae-planung"),
        ("会议记录", "meeting"),
    ],
)
def test_ac1_slug_matches_the_spec_examples(title, slug):
    assert slugify_title(title) == slug


@pytest.mark.parametrize(
    ("title", "slug"),
    [
        # 74 characters: cut at the last "-" within the first 61.
        ("word " * 15, "word-word-word-word-word-word-word-word-word-word-word-word"),
        # A word ending exactly at character 60 is kept whole.
        ("a" * 60 + " bcd", "a" * 60),
        # No "-" in the first 61 characters: a hard cut at 60.
        ("a" * 70, "a" * 60),
        # 60 characters exactly is not cut.
        ("b" * 60, "b" * 60),
    ],
)
def test_ac1_slug_longer_than_60_is_cut_at_a_word_boundary(title, slug):
    assert slugify_title(title) == slug
    assert len(slug) <= 60


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (0.0, "1m"),
        (30.0, "1m"),
        (119.9, "1m"),
        (120.0, "2m"),
        (2534.9, "42m"),
        (3599.9, "59m"),
        (3600.0, "1h 00m"),
        (3900.0, "1h 05m"),
        (2 * 3600 + 59 * 60 + 59.9, "2h 59m"),
    ],
)
def test_ac13_duration_is_whole_minutes_with_hours_from_one_hour(seconds, text):
    assert format_duration(seconds) == text


def make_transcript(*spans: tuple[float, float]) -> Transcript:
    return Transcript(
        transcription_model="mlx-community/whisper-large-v3-turbo",
        language="en",
        speaker_labels=False,
        segments=[Segment(start=start, end=end, text="words", speaker=None) for start, end in spans],
    )


def test_ac13_duration_uses_the_largest_end_not_the_last_segment():
    # Sorted by start, but the first segment ends last.
    transcript = make_transcript((0.0, 2534.9), (10.0, 20.0))
    assert transcript_duration_seconds(transcript) == 2534.9
    assert format_duration(transcript_duration_seconds(transcript)) == "42m"


def test_render_failed_carries_reason_and_a_capped_detail():
    error = RenderFailed("vault_missing", "x" * (DETAIL_MAX_CHARACTERS + 50))
    assert error.reason == "vault_missing"
    assert error.detail == "x" * DETAIL_MAX_CHARACTERS
    assert str(error) == f"vault_missing: {error.detail}"


def test_rendered_note_is_immutable():
    note = RenderedNote(title="Acme Q4 Scope Review", markdown="---\n")
    with pytest.raises(dataclasses.FrozenInstanceError):
        note.title = "Other"  # type: ignore[misc]


def details_fields(**overrides):
    fields = {
        "meeting_id": "2026-10-12_1430_a1b2",
        "meeting_date": date(2026, 10, 12),
        "meeting_type": "general",
        "client": "Acme",
        "confidential": False,
        "consent": None,
        "meeting_folder": Path("/tmp/vault-test/meetings/2026-10-12_1430_a1b2"),
    }
    return fields | overrides


def test_note_details_accepts_a_valid_meeting():
    details = NoteDetails(**details_fields(client=None, consent=True))
    assert details.meeting_folder == Path("/tmp/vault-test/meetings/2026-10-12_1430_a1b2")
    assert details.client is None
    assert details.consent is True


def test_note_details_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        NoteDetails(**details_fields(title="Acme"))


@pytest.mark.parametrize(
    "meeting_id",
    ["2026-10-12_1430_A1B2", "2026-10-12_1430_a1b", "2026-10-12-1430-a1b2", "2026-10-12_1430_a1b2\n"],
)
def test_note_details_rejects_a_malformed_meeting_id(meeting_id):
    with pytest.raises(ValidationError):
        NoteDetails(**details_fields(meeting_id=meeting_id))


@pytest.mark.parametrize("meeting_type", ["General", "1on1", "../x", "general\n", ""])
def test_note_details_rejects_a_meeting_type_outside_the_pattern(meeting_type):
    with pytest.raises(ValidationError):
        NoteDetails(**details_fields(meeting_type=meeting_type))


def test_note_details_rejects_a_date_that_differs_from_the_meeting_id():
    with pytest.raises(ValidationError, match="meeting_date"):
        NoteDetails(**details_fields(meeting_date=date(2026, 10, 13)))


def test_note_details_expands_a_home_relative_meeting_folder():
    details = NoteDetails(**details_fields(meeting_folder=Path("~/Murmur-Data/meetings/x")))
    assert details.meeting_folder == Path.home() / "Murmur-Data/meetings/x"


def test_note_details_rejects_a_relative_meeting_folder():
    with pytest.raises(ValidationError, match="absolute"):
        NoteDetails(**details_fields(meeting_folder=Path("meetings/x")))


def test_note_details_rejects_a_meeting_id_with_an_impossible_date():
    with pytest.raises(ValidationError):
        NoteDetails(**details_fields(meeting_id="2026-13-45_1430_a1b2"))
