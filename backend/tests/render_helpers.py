"""Shared builders for the render tests (spec 0005); the `vault` and `paths` fixtures live in conftest.py."""

import logging
from datetime import UTC, date, datetime
from pathlib import Path

from murmur.render import NoteDetails
from murmur.summarize import Summary
from murmur.transcribe import Segment, Transcript

FIXTURES = Path(__file__).parent / "fixtures"
MEETING_ID = "2026-10-12_1430_a1b2"
MEETINGS_SUBDIR = "02-Areas/Meetings"


def fixed_today() -> date:
    return date(2026, 10, 13)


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


def make_transcript(*spans: tuple[float, float]) -> Transcript:
    """Segments with the given (start, end) spans; by default the first one ends last, at 42m."""
    spans = spans or ((0.0, 2534.9), (10.0, 20.0))
    return Transcript(
        transcription_model="mlx-community/whisper-large-v3-turbo",
        language="en",
        speaker_labels=False,
        segments=[Segment(start=start, end=end, text="secret words", speaker=None) for start, end in spans],
    )


def details_fields(**overrides):
    fields = {
        "meeting_id": MEETING_ID,
        "meeting_date": date(2026, 10, 12),
        "meeting_type": "general",
        "client": "Acme",
        "confidential": False,
        "consent": None,
        "meeting_folder": Path("/tmp/vault-test/meetings/2026-10-12_1430_a1b2"),
    }
    return fields | overrides


def make_details(**overrides) -> NoteDetails:
    return NoteDetails(**details_fields(**overrides))


def render_records(caplog, event: str) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.name == "murmur.render" and record.getMessage() == event]
