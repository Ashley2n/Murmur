"""Opt in checks against the real Whisper model (R9). Run with `uv run pytest -m real_model`.

The first run downloads the model (about 1.6 GB) into the Hugging Face cache, so do it on Wi-Fi.
Fixtures are generated with macOS `say` and `ffmpeg`, so nothing binary lives in the repo.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from murmur.config import TranscriptionConfig
from murmur.transcribe import TranscriptionFailed, transcribe_audio_file

pytestmark = [
    pytest.mark.real_model,
    pytest.mark.skipif(shutil.which("say") is None or shutil.which("ffmpeg") is None, reason="needs macOS say and ffmpeg"),
]

SPOKEN_SENTENCE = "The quarterly budget meeting starts at nine tomorrow morning."
# Model output varies, so check structure plus one keyword (spec 0001, critical test scenarios).
SPOKEN_KEYWORD = "budget"
# Pinned so a change of the macOS default voice cannot move the gate measurements (spec 0001).
VOICE = "Samantha"


def run_ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


@pytest.fixture(scope="module")
def media_folder(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("media")


def spoken_m4a(media_folder: Path, name: str, text: str, *ffmpeg_filters: str) -> Path:
    aiff = media_folder / f"{name}.aiff"
    subprocess.run(["say", "-v", VOICE, "-o", str(aiff), text], check=True)
    m4a = media_folder / f"{name}.m4a"
    run_ffmpeg("-i", str(aiff), *ffmpeg_filters, "-c:a", "aac", str(m4a))
    return m4a


@pytest.fixture(scope="module")
def speech_m4a(media_folder) -> Path:
    return spoken_m4a(media_folder, "speech", SPOKEN_SENTENCE)


@pytest.fixture(scope="module")
def settings() -> TranscriptionConfig:
    return TranscriptionConfig()


def assert_is_speech_transcript(transcript, settings: TranscriptionConfig) -> None:
    assert transcript.segments
    assert [s.start for s in transcript.segments] == sorted(s.start for s in transcript.segments)
    assert all(s.speaker is None for s in transcript.segments)
    assert transcript.speaker_labels is False
    assert transcript.transcription_model == settings.model
    assert SPOKEN_KEYWORD in " ".join(s.text for s in transcript.segments).lower()


def test_ac1_m4a_voice_recording(speech_m4a, settings):
    transcript = transcribe_audio_file(speech_m4a, settings)

    assert_is_speech_transcript(transcript, settings)
    assert transcript.language == "en"


def test_ac3_mp4_video_goes_through_the_same_call(speech_m4a, media_folder, settings):
    mp4 = media_folder / "speech.mp4"
    run_ffmpeg(
        "-f", "lavfi", "-i", "color=c=black:s=320x240:r=10",
        "-i", str(speech_m4a),
        "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
        str(mp4),
    )

    assert_is_speech_transcript(transcribe_audio_file(mp4, settings), settings)


@pytest.mark.parametrize(
    ("name", "source"),
    [
        ("silence", "anullsrc=r=16000:cl=mono"),
        # seed=1 so every run gets the same noise; room noise seed 1 measured 1.17 s loud,
        # 0.83 s under the cutoff (spec 0001, Silence rule).
        ("faint-noise", "anoisesrc=r=16000:c=pink:seed=1:a=0.002"),
        ("room-noise", "anoisesrc=r=16000:c=pink:seed=1:a=0.02"),
    ],
)
def test_ac4_thirty_seconds_without_speech_fails_no_speech(media_folder, settings, name, source):
    clip = media_folder / f"{name}.m4a"
    run_ffmpeg("-f", "lavfi", "-i", source, "-t", "30", "-c:a", "aac", str(clip))

    with pytest.raises(TranscriptionFailed) as failure:
        transcribe_audio_file(clip, settings)

    assert failure.value.reason == "no_speech"


def test_ac4_very_quiet_speech_still_transcribes(media_folder, settings):
    # Said twice (about 6.5 s, 3.66 s loud): once is too short to clear the gate when quiet,
    # and short quiet memos are not a use case (Ashley, 2026-11-22).
    quiet = spoken_m4a(
        media_folder, "quiet-speech", f"{SPOKEN_SENTENCE} {SPOKEN_SENTENCE}", "-af", "volume=-30dB"
    )

    assert_is_speech_transcript(transcribe_audio_file(quiet, settings), settings)


def test_ac9_cached_model_works_offline_in_a_fresh_process(speech_m4a, settings):
    # Makes sure the model is cached first (downloads it on the very first run).
    transcribe_audio_file(speech_m4a, settings)
    script = (
        "import sys; from pathlib import Path\n"
        "from murmur.config import TranscriptionConfig\n"
        "from murmur.transcribe import transcribe_audio_file\n"
        "transcript = transcribe_audio_file(Path(sys.argv[1]), TranscriptionConfig())\n"
        "print(len(transcript.segments))\n"
    )

    completed = subprocess.run(
        [sys.executable, "-c", script, str(speech_m4a)],
        env={**os.environ, "HF_HUB_OFFLINE": "1"},
        capture_output=True,
        text=True,
        timeout=600,
    )

    assert completed.returncode == 0, completed.stderr[-2000:]
    assert int(completed.stdout.strip().splitlines()[-1]) >= 1
