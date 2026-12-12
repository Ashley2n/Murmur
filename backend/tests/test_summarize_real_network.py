"""Opt in: calls the real OpenRouter API with the Keychain key. Run with `uv run pytest -m real_network`.

The acceptance gate for the model slug (spec 0002 AC-13): a wrong slug fails as
`model_not_found` or `bad_request`. Costs a fraction of a cent.
"""

from datetime import UTC, date, datetime

import pytest

from murmur.config import load_settings
from murmur.providers.router import build_provider
from murmur.summarize import MeetingDetails, summarize_transcript
from murmur.transcribe import Segment, Transcript

pytestmark = pytest.mark.real_network

FIXTURE_LINES = [
    (0.0, "Thanks for joining. Today we need to agree the launch date and the budget."),
    (6.0, "I think the third of March works if the venue is free."),
    (11.0, "Sam said he would book the venue by Friday."),
    (15.0, "Then let's fix the budget at forty thousand and I'll send the revised plan on Thursday."),
    (22.0, "One open question is whether marketing needs a second round of design."),
]


def test_ac13_real_model_returns_a_valid_summary_with_cost():
    # Reads ~/Murmur-Data/config.toml (or MURMUR_CONFIG) and the real Keychain, like the job runner will.
    settings = load_settings()
    provider = build_provider(settings, confidential=False)
    transcript = Transcript(
        transcription_model="fixture",
        language="en",
        speaker_labels=False,
        segments=[Segment(start=start, end=start + 4, text=text, speaker=None) for start, text in FIXTURE_LINES],
    )
    meeting = MeetingDetails(meeting_type="general", client=None, meeting_date=date(2026, 11, 22))

    summary = summarize_transcript(transcript, meeting, provider, datetime.now(UTC))

    assert summary.provider == "openrouter"
    assert summary.prompt_version == "general@1"
    assert summary.content["title"].strip()
    assert summary.content["summary"].strip()
    assert summary.input_tokens > 0 and summary.output_tokens > 0
    assert summary.cost_usd is not None
