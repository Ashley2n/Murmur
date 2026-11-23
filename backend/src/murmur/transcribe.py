"""Turn one audio or video file into a timestamped transcript on device with mlx-whisper (spec 0001)."""

import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import mlx_whisper
import numpy as np
from huggingface_hub.errors import (
    HfHubHTTPError,
    LocalEntryNotFoundError,
    OfflineModeIsEnabled,
    RepositoryNotFoundError,
)
from mlx_whisper.audio import SAMPLE_RATE, load_audio
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from murmur.config import TranscriptionConfig

# FR-TRN-06: large-v3-turbo reports no_speech_prob 0.0 even on silence, so loudness decides
# before Whisper runs. Measured on generated clips, 2026-11-22 (spec 0001, Silence rule).
FRAME_SAMPLES = 480  # 30 ms at 16 kHz
LOUD_FRAME_DBFS = -45.0
MIN_LOUD_SECONDS = 2.0
# Whisper's own default `no_speech_threshold`; a backstop for other configurable models only.
NO_SPEECH_PROBABILITY_LIMIT = 0.6
DETAIL_MAX_CHARACTERS = 500

FailureReason = Literal["no_speech", "audio_unreadable", "ffmpeg_missing", "model_unavailable"]
WhisperCall = Callable[..., dict[str, Any]]
AudioDecoder = Callable[[str], Any]

# Download and cache errors from the first model fetch (huggingface_hub 2.4.0).
MODEL_DOWNLOAD_ERRORS = (LocalEntryNotFoundError, OfflineModeIsEnabled, RepositoryNotFoundError, HfHubHTTPError)


class TranscriptionFailed(Exception):
    """One error type with a reason code; the job runner stores the reason as the stage error (FR-JOB-03)."""

    def __init__(self, reason: FailureReason, detail: str) -> None:
        self.reason = reason
        self.detail = detail
        super().__init__(f"{reason}: {detail}")


class Segment(BaseModel):
    # Reject unknown keys so a hand edited transcript.json fails loudly (R5, R8).
    model_config = ConfigDict(extra="forbid")

    start: float = Field(ge=0)
    end: float
    text: str
    # Null for single track; feature 13 fills it without changing the format.
    speaker: Literal["Me", "Them"] | None

    @field_validator("text")
    @classmethod
    def text_is_stripped_and_not_empty(cls, value: str) -> str:
        if not value or value != value.strip():
            raise ValueError("segment text must be stripped and non-empty")
        return value

    @model_validator(mode="after")
    def end_not_before_start(self) -> "Segment":
        if self.end < self.start:
            raise ValueError(f"segment end {self.end} is before start {self.start}")
        return self


class Transcript(BaseModel):
    """The contract saved as transcript.json; features 4, 5, 7 and 13 read it (FR-TRN-04)."""

    model_config = ConfigDict(extra="forbid")

    transcription_model: str
    language: str
    speaker_labels: bool
    segments: list[Segment] = Field(min_length=1)

    @model_validator(mode="after")
    def segments_sorted_and_speakers_match_labels(self) -> "Transcript":
        starts = [segment.start for segment in self.segments]
        if starts != sorted(starts):
            raise ValueError("segments must be sorted by start")
        if not self.speaker_labels and any(segment.speaker is not None for segment in self.segments):
            raise ValueError("every speaker must be null when speaker_labels is false")
        return self


def transcribe_audio_file(
    audio_path: Path,
    transcription_settings: TranscriptionConfig,
    run_whisper: WhisperCall = mlx_whisper.transcribe,
    decode_audio: AudioDecoder = load_audio,
) -> Transcript:
    """Transcribe one audio or video file. Writes nothing except the model cache on first use (R1)."""
    if not audio_path.is_file():
        raise TranscriptionFailed("audio_unreadable", failure_detail(audio_path, "file not found"))
    if shutil.which("ffmpeg") is None:
        raise TranscriptionFailed("ffmpeg_missing", failure_detail(audio_path, "ffmpeg is not on PATH"))

    try:
        # FR-ING-02: mlx-whisper's ffmpeg decode reads every format, video included.
        samples = decode_audio(str(audio_path))
    except RuntimeError as error:
        if not str(error).startswith("Failed to load audio"):
            raise
        raise TranscriptionFailed("audio_unreadable", failure_detail(audio_path, str(error))) from error

    loud_seconds = count_loud_seconds(samples)
    if loud_seconds < MIN_LOUD_SECONDS:
        # FR-TRN-06: two decimals, so 1.98 s never prints as a passing "2.0".
        detail = f"{audio_path}: only {loud_seconds:.2f} s above {LOUD_FRAME_DBFS:.0f} dBFS"
        raise TranscriptionFailed("no_speech", detail)

    try:
        # Passing the samples, not the path, so the file is decoded once.
        # NFR-07: always pass the configured model, never the library's whisper-tiny default.
        result = run_whisper(
            samples,
            path_or_hf_repo=transcription_settings.model,
            language=transcription_settings.language,
        )
    # Only download errors are ours to classify; LocalEntryNotFoundError subclasses FileNotFoundError.
    except MODEL_DOWNLOAD_ERRORS as error:
        raise TranscriptionFailed("model_unavailable", failure_detail(audio_path, str(error))) from error

    segments = [
        Segment(start=raw["start"], end=max(raw["end"], raw["start"]), text=text, speaker=None)
        for raw in result["segments"]
        if raw.get("no_speech_prob", 0.0) <= NO_SPEECH_PROBABILITY_LIMIT and (text := raw["text"].strip())
    ]
    if not segments:
        # FR-TRN-06: stop before a paid LLM call summarizes nothing.
        raise TranscriptionFailed("no_speech", failure_detail(audio_path, "no speech left after filtering"))

    return Transcript(
        transcription_model=transcription_settings.model,
        language=result["language"],
        speaker_labels=False,
        segments=sorted(segments, key=lambda segment: segment.start),
    )


def count_loud_seconds(samples: Any) -> float:
    """Seconds of 30 ms frames whose RMS is above LOUD_FRAME_DBFS. Takes 16 kHz mono floats, NumPy or MLX."""
    audio = np.asarray(samples, dtype=np.float32)
    whole_frames = len(audio) // FRAME_SAMPLES
    frames = audio[: whole_frames * FRAME_SAMPLES].reshape(whole_frames, FRAME_SAMPLES)
    # einsum sums each frame's squares in one pass, without a squared copy of the whole file.
    frame_rms = np.sqrt(np.einsum("ij,ij->i", frames, frames) / FRAME_SAMPLES)
    loud_frames = np.count_nonzero(frame_rms > 10 ** (LOUD_FRAME_DBFS / 20))
    return loud_frames * FRAME_SAMPLES / SAMPLE_RATE


def failure_detail(audio_path: Path, error_text: str) -> str:
    """The path plus the last non-empty line of the cause. Never transcript text (NFR-08, R7)."""
    lines = [line.strip() for line in error_text.splitlines() if line.strip()]
    last_line = lines[-1] if lines else ""
    return f"{audio_path}: {last_line}"[:DETAIL_MAX_CHARACTERS]


def write_transcript_files(transcript: Transcript, output_folder: Path) -> None:
    """Write transcript.json and transcript.md atomically: .tmp files first, then rename (R6, FR-TRN-05)."""
    contents = {
        output_folder / "transcript.json": transcript.model_dump_json(indent=2),
        output_folder / "transcript.md": render_markdown(transcript),
    }
    temp_paths = {path: path.with_name(f"{path.name}.tmp") for path in contents}
    try:
        for path, text in contents.items():
            temp_paths[path].write_text(text, encoding="utf-8")
        for path, temp_path in temp_paths.items():
            os.replace(temp_path, path)
    # BaseException so Ctrl+C also cleans up; the error is always re-raised.
    except BaseException:
        for temp_path in temp_paths.values():
            temp_path.unlink(missing_ok=True)
        raise


def render_markdown(transcript: Transcript) -> str:
    """One `**[HH:MM:SS]** text` line per segment, with the speaker label when there is one."""
    lines = []
    for segment in transcript.segments:
        hours, remainder = divmod(int(segment.start), 3600)
        minutes, seconds = divmod(remainder, 60)
        timestamp = f"[{hours:02d}:{minutes:02d}:{seconds:02d}]"
        label = f"**{timestamp} {segment.speaker}:**" if segment.speaker else f"**{timestamp}**"
        text = segment.text.replace("\r\n", " ").replace("\n", " ")
        lines.append(f"{label} {text}")
    return "\n".join(lines) + "\n"
