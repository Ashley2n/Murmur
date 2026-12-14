"""Shared fakes for the `murmur process` tests (spec 0006): no Whisper, no network, no Keychain (R9)."""

import json
import os
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ValidationError
from render_helpers import general_content, make_transcript

from murmur.providers.base import Completion

EXAMPLE_CONFIG = Path(__file__).parent.parent / "config.example.toml"
# Words that only appear in the fake transcript and summary, so output can be searched for leaks (NFR-08).
TRANSCRIPT_WORDS = "secret words"
SUMMARY_WORDS = "We agreed the Q4 scope and moved the launch to November."
FIXED_NOW = datetime(2026, 10, 12, 15, 30, tzinfo=UTC)
# 2026-10-12 14:30 local time, whatever zone the test machine is in.
RECORDED_TIMESTAMP = datetime(2026, 10, 12, 14, 30).astimezone().timestamp()


def write_test_config(tmp_path: Path) -> Path:
    """The example config with the vault and data_root moved into tmp_path (R4)."""
    vault = tmp_path / "vault"
    vault.mkdir(exist_ok=True)
    text = EXAMPLE_CONFIG.read_text()
    text = text.replace('vault = "/Users/aa/Documents/03-Resources/MyVault"', f'vault = "{vault}"')
    text = text.replace('data_root = "~/Murmur-Data"', f'data_root = "{tmp_path / "data"}"')
    path = tmp_path / "config.toml"
    path.write_text(text)
    return path


def write_recording(tmp_path: Path) -> Path:
    recording = tmp_path / "inbox" / "test-recording.m4a"
    recording.parent.mkdir()
    recording.write_bytes(b"fake audio bytes")
    os.utime(recording, (RECORDED_TIMESTAMP, RECORDED_TIMESTAMP))
    return recording


class FakeTranscriber:
    """Stands in for `transcribe_audio_file` and records what it was given."""

    def __init__(self):
        self.calls = []

    def __call__(self, audio_path, transcription_settings):
        self.calls.append((audio_path, transcription_settings))
        return make_transcript()


class FakeProvider:
    """Satisfies the Provider protocol with one valid `general` reply (spec 0002 AC-5)."""

    name = "openrouter"
    is_local = False
    context_tokens = 200_000
    max_output_tokens = 8000

    def __init__(self, reply_text=None):
        self.reply_text = reply_text

    def complete(self, messages, *, json_schema, max_tokens):
        return Completion(
            text=self.reply_text or json.dumps(general_content()),
            model="openrouter/free",
            input_tokens=1200,
            output_tokens=300,
            cost_usd=0.0,
        )


class FakeProviderFactory:
    """Stands in for `build_provider` and records every call's arguments."""

    def __init__(self, reply_text=None):
        self.calls = []
        self.reply_text = reply_text

    def __call__(self, settings, *, confidential):
        self.calls.append({"settings": settings, "confidential": confidential})
        return FakeProvider(self.reply_text)


class RaisingTranscriber(FakeTranscriber):
    """A transcriber that records the call, then raises the given error."""

    def __init__(self, error):
        super().__init__()
        self.error = error

    def __call__(self, audio_path, transcription_settings):
        self.calls.append((audio_path, transcription_settings))
        raise self.error


class RaisingProviderFactory(FakeProviderFactory):
    """Stands in for `build_provider` when it fails (missing key, locked Keychain)."""

    def __init__(self, error):
        super().__init__()
        self.error = error

    def __call__(self, settings, *, confidential):
        self.calls.append({"settings": settings, "confidential": confidential})
        raise self.error


def validation_error_quoting(text):
    """A pydantic ValidationError whose message echoes `text`, as a stage's model check could (NFR-08)."""

    class Checked(BaseModel):
        number: int

    try:
        Checked(number=text)
    except ValidationError as error:
        return error
    raise AssertionError("expected a ValidationError")
