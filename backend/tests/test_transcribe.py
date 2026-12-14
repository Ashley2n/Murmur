import os
from pathlib import Path

import httpx2  # comes with huggingface_hub; its HTTP errors need a real response object
import mlx.core as mx
import numpy as np
import pytest
from huggingface_hub.errors import (
    HfHubHTTPError,
    LocalEntryNotFoundError,
    OfflineModeIsEnabled,
    RepositoryNotFoundError,
)
from pydantic import ValidationError

from murmur import transcribe as transcribe_module
from murmur.config import TranscriptionConfig
from murmur.transcribe import (
    Segment,
    Transcript,
    TranscriptionFailed,
    count_loud_seconds,
    transcribe_audio_file,
    write_transcript_files,
)

SAMPLE_RATE = 16000


def sine(seconds: float, rms_dbfs: float) -> np.ndarray:
    """A 440 Hz tone whose RMS is `rms_dbfs`, the same measure the gate uses (spec 0001)."""
    amplitude = 10 ** (rms_dbfs / 20) * np.sqrt(2)
    time = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (amplitude * np.sin(2 * np.pi * 440 * time)).astype(np.float32)


def silence(seconds: float) -> np.ndarray:
    return np.zeros(int(seconds * SAMPLE_RATE), dtype=np.float32)


class FakeDecoder:
    """Stands in for mlx_whisper.audio.load_audio: records the call, then returns samples or raises."""

    def __init__(self, samples=None, error=None):
        self.samples = sine(3.0, -20) if samples is None else samples
        self.error = error
        self.calls = []

    def __call__(self, file):
        self.calls.append(file)
        if self.error is not None:
            raise self.error
        return self.samples


class FakeWhisper:
    """Stands in for mlx_whisper.transcribe: records the call, then returns or raises (R9)."""

    def __init__(self, segments=None, language="en", error=None):
        self.segments = segments or []
        self.language = language
        self.error = error
        self.calls = []

    def __call__(self, audio, **kwargs):
        self.calls.append((audio, kwargs))
        if self.error is not None:
            raise self.error
        return {"text": "ignored", "segments": self.segments, "language": self.language}


def whisper_segment(start, end, text, no_speech_prob=0.1):
    return {"start": start, "end": end, "text": text, "no_speech_prob": no_speech_prob, "avg_logprob": -0.2}


@pytest.fixture
def audio_file(tmp_path) -> Path:
    path = tmp_path / "memo.m4a"
    path.write_bytes(b"not decoded by the fake")
    return path


@pytest.fixture(autouse=True)
def ffmpeg_on_path(tmp_path_factory, monkeypatch):
    """Put a stub `ffmpeg` on PATH so unit tests don't depend on the machine's install."""
    bin_dir = tmp_path_factory.mktemp("bin")
    stub = bin_dir / "ffmpeg"
    stub.write_text("#!/bin/sh\n")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))


def http_error(error_class, message):
    response = httpx2.Response(404, request=httpx2.Request("GET", "https://huggingface.co/api/models/x"))
    return error_class(message, response=response)


def make_transcript(segments=None, speaker_labels=False) -> Transcript:
    return Transcript(
        transcription_model="mlx-community/whisper-large-v3-turbo",
        language="en",
        speaker_labels=speaker_labels,
        segments=segments or [Segment(start=0.0, end=2.5, text="Hello there.", speaker=None)],
    )


# --- transcribe_audio_file -------------------------------------------------------------


def test_ac1_returns_ordered_single_track_transcript(audio_file):
    fake = FakeWhisper(
        [
            whisper_segment(0.0, 2.0, " Hello everyone. "),
            whisper_segment(2.0, 4.5, " Let's start with the budget."),
            whisper_segment(4.5, 7.0, " Sounds good."),
        ]
    )

    transcript = transcribe_audio_file(audio_file, TranscriptionConfig(), run_whisper=fake, decode_audio=FakeDecoder())

    assert [s.text for s in transcript.segments] == ["Hello everyone.", "Let's start with the budget.", "Sounds good."]
    assert [s.start for s in transcript.segments] == [0.0, 2.0, 4.5]
    assert all(s.speaker is None for s in transcript.segments)
    assert transcript.speaker_labels is False
    assert transcript.transcription_model == "mlx-community/whisper-large-v3-turbo"


def test_ac2_passes_configured_model_and_language(audio_file):
    fake = FakeWhisper([whisper_segment(0.0, 1.0, "Hi.")])
    settings = TranscriptionConfig(model="mlx-community/whisper-small", language="de")

    transcribe_audio_file(audio_file, settings, run_whisper=fake, decode_audio=FakeDecoder())

    assert fake.calls[0][1] == {"path_or_hf_repo": "mlx-community/whisper-small", "language": "de"}


def test_ac2_auto_language_passes_none_and_records_detected(audio_file):
    fake = FakeWhisper([whisper_segment(0.0, 1.0, "Hola.")], language="es")

    transcript = transcribe_audio_file(
        audio_file, TranscriptionConfig(language="auto"), run_whisper=fake, decode_audio=FakeDecoder()
    )

    assert fake.calls[0][1]["language"] is None
    assert transcript.language == "es"


def test_ac3_decodes_once_and_hands_the_samples_to_whisper(audio_file):
    decoder = FakeDecoder()
    fake = FakeWhisper([whisper_segment(0.0, 1.0, "Hi.")])

    transcribe_audio_file(audio_file, TranscriptionConfig(), run_whisper=fake, decode_audio=decoder)

    assert decoder.calls == [str(audio_file)]
    assert fake.calls[0][0] is decoder.samples


def test_ac4_silent_recording_fails_before_whisper_runs(audio_file):
    fake = FakeWhisper([whisper_segment(0.0, 30.0, " Thank you.")])

    with pytest.raises(TranscriptionFailed) as failure:
        transcribe_audio_file(
            audio_file, TranscriptionConfig(), run_whisper=fake, decode_audio=FakeDecoder(silence(30.0))
        )

    assert failure.value.reason == "no_speech"
    assert failure.value.detail == f"{audio_file}: only 0.00 s above -45 dBFS"
    assert fake.calls == []


def test_ac4_gate_detail_never_rounds_up_to_the_limit(audio_file):
    # 66 loud frames are 1.98 s; with one decimal it would print "2.0" and read like a pass.
    decoder = FakeDecoder(np.concatenate([sine(66 * 0.03, -20), silence(10.0)]))

    with pytest.raises(TranscriptionFailed) as failure:
        transcribe_audio_file(audio_file, TranscriptionConfig(), run_whisper=FakeWhisper(), decode_audio=decoder)

    assert failure.value.detail == f"{audio_file}: only 1.98 s above -45 dBFS"


def test_ac4_only_silence_hallucinations_raises_no_speech(audio_file):
    # Loud enough to pass the gate, but Whisper flags everything as silence (other models).
    fake = FakeWhisper([whisper_segment(0.0, 30.0, " Thank you.", no_speech_prob=0.9)])

    with pytest.raises(TranscriptionFailed) as failure:
        transcribe_audio_file(audio_file, TranscriptionConfig(), run_whisper=fake, decode_audio=FakeDecoder())

    assert failure.value.reason == "no_speech"
    assert failure.value.detail == f"{audio_file}: no speech left after filtering"


def test_ac4_whisper_returning_no_segments_raises_no_speech(audio_file):
    with pytest.raises(TranscriptionFailed) as failure:
        transcribe_audio_file(audio_file, TranscriptionConfig(), run_whisper=FakeWhisper([]), decode_audio=FakeDecoder())

    assert failure.value.reason == "no_speech"


@pytest.mark.parametrize(
    "decoder, fake",
    [
        (FakeDecoder(), FakeWhisper([whisper_segment(0.0, 1.0, "Hi.")])),
        (FakeDecoder(silence(30.0)), FakeWhisper()),
        (FakeDecoder(), FakeWhisper([whisper_segment(0.0, 1.0, " Thank you.", no_speech_prob=0.9)])),
    ],
    ids=["success", "gate-fails", "filter-fails"],
)
def test_ac4_transcribing_writes_no_file_next_to_the_recording(audio_file, decoder, fake):
    # R1: transcribe_audio_file only returns; writing is write_transcript_files' job.
    try:
        transcribe_audio_file(audio_file, TranscriptionConfig(), run_whisper=fake, decode_audio=decoder)
    except TranscriptionFailed:
        pass

    assert list(audio_file.parent.iterdir()) == [audio_file]


def test_ac4_drops_silence_and_blank_segments_keeps_the_rest(audio_file):
    fake = FakeWhisper(
        [
            whisper_segment(0.0, 2.0, "Real speech."),
            whisper_segment(2.0, 4.0, " Thank you.", no_speech_prob=0.61),
            whisper_segment(4.0, 5.0, "   "),
            whisper_segment(5.0, 6.0, "Right at the limit.", no_speech_prob=0.6),
        ]
    )

    transcript = transcribe_audio_file(audio_file, TranscriptionConfig(), run_whisper=fake, decode_audio=FakeDecoder())

    assert [s.text for s in transcript.segments] == ["Real speech.", "Right at the limit."]


def test_ac1_messy_whisper_output_is_clamped_kept_and_sorted(audio_file):
    no_probability = {"start": 1.0, "end": 2.0, "text": "No probability given."}
    fake = FakeWhisper(
        [
            whisper_segment(5.0, 4.0, "End before start."),
            no_probability,
            whisper_segment(3.0, 4.0, "In the middle."),
        ]
    )

    transcript = transcribe_audio_file(audio_file, TranscriptionConfig(), run_whisper=fake, decode_audio=FakeDecoder())

    assert [s.text for s in transcript.segments] == ["No probability given.", "In the middle.", "End before start."]
    assert transcript.segments[-1].end == 5.0


def test_ac5_missing_file_is_audio_unreadable(tmp_path):
    missing = tmp_path / "gone.m4a"
    decoder = FakeDecoder()

    with pytest.raises(TranscriptionFailed) as failure:
        transcribe_audio_file(missing, TranscriptionConfig(), run_whisper=FakeWhisper(), decode_audio=decoder)

    assert failure.value.reason == "audio_unreadable"
    assert str(missing) in failure.value.detail
    assert decoder.calls == []


def test_ac5_folder_instead_of_file_is_audio_unreadable(tmp_path):
    decoder = FakeDecoder()

    with pytest.raises(TranscriptionFailed) as failure:
        transcribe_audio_file(tmp_path, TranscriptionConfig(), run_whisper=FakeWhisper(), decode_audio=decoder)

    assert failure.value.reason == "audio_unreadable"
    assert decoder.calls == []


def test_ac5_ffmpeg_failure_is_audio_unreadable_with_last_error_line(audio_file):
    stderr = "ffmpeg version 8.0\n  configuration: ...\nmemo.m4a: Invalid data found when processing input\n"
    decoder = FakeDecoder(error=RuntimeError(f"Failed to load audio: {stderr}"))
    fake = FakeWhisper()

    with pytest.raises(TranscriptionFailed) as failure:
        transcribe_audio_file(audio_file, TranscriptionConfig(), run_whisper=fake, decode_audio=decoder)

    assert failure.value.reason == "audio_unreadable"
    assert failure.value.detail == f"{audio_file}: memo.m4a: Invalid data found when processing input"
    assert fake.calls == []


def test_ac5_ffmpeg_not_on_path(audio_file, tmp_path, monkeypatch):
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    decoder = FakeDecoder()

    with pytest.raises(TranscriptionFailed) as failure:
        transcribe_audio_file(audio_file, TranscriptionConfig(), run_whisper=FakeWhisper(), decode_audio=decoder)

    assert failure.value.reason == "ffmpeg_missing"
    assert decoder.calls == []


@pytest.mark.parametrize(
    "error",
    [
        # Subclasses FileNotFoundError, so it must be classified before anything file related.
        LocalEntryNotFoundError("Cannot find the requested files in the local cache"),
        OfflineModeIsEnabled("Cannot reach https://huggingface.co: offline mode is enabled"),
        http_error(RepositoryNotFoundError, "Repository Not Found for url"),
        http_error(HfHubHTTPError, "503 Service Unavailable"),
    ],
    ids=lambda error: type(error).__name__,
)
def test_ac5_model_download_errors_are_model_unavailable(audio_file, error):
    fake = FakeWhisper(error=error)

    with pytest.raises(TranscriptionFailed) as failure:
        transcribe_audio_file(audio_file, TranscriptionConfig(), run_whisper=fake, decode_audio=FakeDecoder())

    assert failure.value.reason == "model_unavailable"
    assert failure.value.__cause__ is error


def test_ac5_detail_is_capped_at_500_characters(audio_file):
    decoder = FakeDecoder(error=RuntimeError("Failed to load audio: " + "x" * 2000))

    with pytest.raises(TranscriptionFailed) as failure:
        transcribe_audio_file(audio_file, TranscriptionConfig(), run_whisper=FakeWhisper(), decode_audio=decoder)

    assert len(failure.value.detail) == 500


@pytest.mark.parametrize(
    "decode_error, whisper_error",
    [
        (RuntimeError("[metal] out of memory"), None),
        (None, RuntimeError("[metal] out of memory")),
        # Whisper gets decoded samples, so this text from it is not a file problem; never remap it.
        (None, RuntimeError("Failed to load audio: from inside Whisper")),
    ],
    ids=["decoder", "whisper", "whisper-with-decode-wording"],
)
def test_ac5_other_runtime_errors_are_reraised_unchanged(audio_file, decode_error, whisper_error):
    error = decode_error or whisper_error
    decoder = FakeDecoder(error=decode_error)
    fake = FakeWhisper([whisper_segment(0.0, 1.0, "Hi.")], error=whisper_error)

    with pytest.raises(RuntimeError) as raised:
        transcribe_audio_file(audio_file, TranscriptionConfig(), run_whisper=fake, decode_audio=decoder)

    assert raised.value is error


def test_ac5_file_not_found_from_whisper_is_not_mistaken_for_a_download_error(audio_file):
    # LocalEntryNotFoundError subclasses FileNotFoundError; the parent class must not be caught.
    error = FileNotFoundError("weights.npz")
    fake = FakeWhisper(error=error)

    with pytest.raises(FileNotFoundError) as raised:
        transcribe_audio_file(audio_file, TranscriptionConfig(), run_whisper=fake, decode_audio=FakeDecoder())

    assert raised.value is error


# --- count_loud_seconds (the loudness gate)------------------------------------------


@pytest.mark.parametrize(
    "samples",
    [silence(30.0), sine(30.0, -60), sine(30.0, -46), sine(0.029, -20), silence(0.0)],
    ids=["digital-silence", "faint-noise-level", "just-under-the-floor", "shorter-than-one-frame", "empty"],
)
def test_ac4_quiet_or_tiny_audio_has_no_loud_seconds(samples):
    assert count_loud_seconds(samples) == 0.0


@pytest.mark.parametrize(
    "samples, expected_seconds",
    [
        (sine(1.9, -20), 1.89),  # 63 whole frames; the partial frame at the end is dropped
        (sine(2.1, -20), 2.1),
        (sine(2.1, -44), 2.1),  # one dB above the floor still counts
        # 19.8 s is exactly 660 frames, so the second tone starts on a frame edge.
        (np.concatenate([sine(0.9, -20), silence(19.8), sine(1.2, -20)]), 2.1),
    ],
    ids=["1.9s-loud", "2.1s-loud", "just-over-the-floor", "loud-parts-add-up"],
)
def test_ac4_counts_loud_frames_in_seconds(samples, expected_seconds):
    assert count_loud_seconds(samples) == pytest.approx(expected_seconds, abs=0.03)


def test_ac3_accepts_the_mlx_array_the_real_decoder_returns():
    assert count_loud_seconds(mx.array(sine(2.1, -20))) == pytest.approx(2.1)


def test_failure_message_carries_reason_and_detail():
    failure = TranscriptionFailed("no_speech", "/tmp/a.m4a: nothing left after filtering")

    assert str(failure) == "no_speech: /tmp/a.m4a: nothing left after filtering"


# --- Transcript model --------------------------------------------------------------


def test_ac7_json_round_trips(tmp_path):
    transcript = make_transcript(
        [
            Segment(start=0.0, end=2.0, text="First.", speaker=None),
            Segment(start=2.0, end=3.0, text="Second.", speaker=None),
        ]
    )
    write_transcript_files(transcript, tmp_path)

    assert Transcript.model_validate_json((tmp_path / "transcript.json").read_text(encoding="utf-8")) == transcript


def test_ac7_non_ascii_text_round_trips_as_utf8(tmp_path):
    transcript = make_transcript([Segment(start=0.0, end=2.0, text="Zoë says 你好 👋", speaker=None)])

    write_transcript_files(transcript, tmp_path)

    assert Transcript.model_validate_json((tmp_path / "transcript.json").read_bytes()) == transcript
    assert (tmp_path / "transcript.md").read_bytes().decode("utf-8") == "**[00:00:00]** Zoë says 你好 👋\n"


def test_ac7_rejects_unknown_key():
    data = make_transcript().model_dump()
    data["no_speech_prob"] = 0.1

    with pytest.raises(ValidationError, match="no_speech_prob"):
        Transcript.model_validate(data)


@pytest.mark.parametrize(
    "bad_segments, message",
    [
        ([], "at least 1"),
        ([{"start": 2.0, "end": 3.0, "text": "B", "speaker": None},
          {"start": 1.0, "end": 2.0, "text": "A", "speaker": None}], "sorted"),
        ([{"start": 2.0, "end": 1.0, "text": "A", "speaker": None}], "end"),
        ([{"start": -1.0, "end": 1.0, "text": "A", "speaker": None}], "greater than or equal"),
        ([{"start": 0.0, "end": 1.0, "text": "  ", "speaker": None}], "stripped and non-empty"),
        ([{"start": 0.0, "end": 1.0, "text": "A", "speaker": "Me"}], "speaker"),
        ([{"start": 0.0, "end": 1.0, "text": "A", "speaker": "Bob"}], "speaker"),
    ],
    ids=[
        "empty",
        "unsorted",
        "end-before-start",
        "negative-start",
        "blank-text",
        "speaker-without-labels",
        "unknown-speaker",
    ],
)
def test_ac7_hand_edited_bad_file_fails_on_read(bad_segments, message):
    data = make_transcript().model_dump()
    data["segments"] = bad_segments

    with pytest.raises(ValidationError, match=message):
        Transcript.model_validate(data)


# --- write_transcript_files -------------------------------------------------------


def test_ac6_writes_json_and_markdown_and_no_tmp(tmp_path):
    transcript = make_transcript(
        [
            Segment(start=0.0, end=2.0, text="Hello there.", speaker=None),
            Segment(start=3725.9, end=3727.0, text="Two\nlines.", speaker=None),
        ]
    )

    write_transcript_files(transcript, tmp_path)

    assert (tmp_path / "transcript.md").read_text(encoding="utf-8") == (
        "**[00:00:00]** Hello there.\n**[01:02:05]** Two lines.\n"
    )
    assert sorted(p.name for p in tmp_path.iterdir()) == ["transcript.json", "transcript.md"]


@pytest.mark.parametrize(
    "start, text, expected_line",
    [
        (59.99, "Almost a minute.", "**[00:00:59]** Almost a minute."),
        (35999.9, "Late.", "**[09:59:59]** Late."),
        (1.0, "Windows\r\nline end.", "**[00:00:01]** Windows line end."),
    ],
    ids=["rounds-down-not-up", "ten-hours-minus-a-bit", "crlf-flattened"],
)
def test_ac6_markdown_line_format(tmp_path, start, text, expected_line):
    write_transcript_files(make_transcript([Segment(start=start, end=start + 1, text=text, speaker=None)]), tmp_path)

    assert (tmp_path / "transcript.md").read_text(encoding="utf-8") == expected_line + "\n"


def test_ac6_markdown_shows_speaker_when_labelled(tmp_path):
    transcript = make_transcript(
        [
            Segment(start=1.0, end=2.0, text="I'll take that.", speaker="Me"),
            Segment(start=2.0, end=3.0, text="Thanks.", speaker="Them"),
        ],
        speaker_labels=True,
    )

    write_transcript_files(transcript, tmp_path)

    assert (tmp_path / "transcript.md").read_text(encoding="utf-8") == (
        "**[00:00:01] Me:** I'll take that.\n**[00:00:02] Them:** Thanks.\n"
    )


def test_ac6_overwrites_existing_files(tmp_path):
    (tmp_path / "transcript.md").write_text("old")

    write_transcript_files(make_transcript(), tmp_path)

    assert (tmp_path / "transcript.md").read_text(encoding="utf-8") == "**[00:00:00]** Hello there.\n"


def test_ac6_failed_write_removes_both_tmp_files_and_reraises(tmp_path, monkeypatch):
    real_replace = os.replace

    def fail_on_markdown(source, target):
        if str(target).endswith(".md"):
            raise OSError("disk full")
        real_replace(source, target)

    monkeypatch.setattr(transcribe_module.os, "replace", fail_on_markdown)

    with pytest.raises(OSError, match="disk full"):
        write_transcript_files(make_transcript(), tmp_path)

    assert not list(tmp_path.glob("*.tmp"))


def test_ac6_failure_before_any_rename_keeps_the_previous_transcript(tmp_path, monkeypatch):
    (tmp_path / "transcript.json").write_text("previous run")
    real_write_text = Path.write_text

    def fail_on_markdown_tmp(self, *args, **kwargs):
        if self.name == "transcript.md.tmp":
            raise OSError("disk full")
        return real_write_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fail_on_markdown_tmp)

    with pytest.raises(OSError, match="disk full"):
        write_transcript_files(make_transcript(), tmp_path)

    assert (tmp_path / "transcript.json").read_text() == "previous run"
    assert not list(tmp_path.glob("*.tmp"))


def test_ac6_ctrl_c_during_write_removes_tmp_files_and_reraises(tmp_path, monkeypatch):
    def interrupted(source, target):
        raise KeyboardInterrupt

    monkeypatch.setattr(transcribe_module.os, "replace", interrupted)

    with pytest.raises(KeyboardInterrupt):
        write_transcript_files(make_transcript(), tmp_path)

    assert list(tmp_path.iterdir()) == []


def test_ac6_missing_output_folder_raises(tmp_path):
    with pytest.raises(OSError):
        write_transcript_files(make_transcript(), tmp_path / "does-not-exist")


# --- AC-8 guard ---------------------------------------------------------------------


def test_ac8_unit_tests_cannot_open_a_network_connection():
    import socket

    with pytest.raises(RuntimeError, match="R9"):
        socket.create_connection(("127.0.0.1", 9), timeout=1)
