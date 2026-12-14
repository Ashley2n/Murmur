"""`murmur process`: one recording to one vault note, in one go (spec 0006, FR-ING-07).

Feature 7 replaces this orchestration with the shared ingest and job runner (spec 0004 AC-17).
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal, Protocol

from murmur.config import Settings, TranscriptionConfig
from murmur.console import CONFIDENTIAL_REFUSED, print_to_stderr
from murmur.meeting import new_meeting_id, new_meeting_token
from murmur.providers.base import Provider, ProviderError
from murmur.providers.router import build_provider
from murmur.render import NoteDetails, RenderFailed, render_note
from murmur.summarize import (
    MeetingDetails,
    SummarizationFailed,
    summarize_transcript,
    write_raw_response,
    write_summary_file,
)
from murmur.transcribe import Transcript, TranscriptionFailed, transcribe_audio_file, write_transcript_files

# spec 0004's stage names, reused so feature 7's job states read the same.
Stage = Literal["transcribing", "summarizing", "writing"]
# Work before the first stage that can still fail; the CLI words each one.
SetupStep = Literal["reading_recording", "creating_meeting_folder"]

# spec 0006 AC-3 (spec 0004 AC-2): token draws before giving up on a free meeting id.
MAX_MEETING_ID_TRIES = 10

Transcribe = Callable[[Path, TranscriptionConfig], Transcript]


class MakeProvider(Protocol):
    """The shape of `build_provider` that process_file uses (tests pass a fake)."""

    def __call__(self, settings: Settings, *, confidential: bool) -> Provider: ...


class ProcessFile(Protocol):
    """The shape of `process_file` the CLI calls (tests pass a fake or a partial)."""

    def __call__(
        self, audio_path: Path, *, meeting_type: str, client: str | None, confidential: bool, settings: Settings
    ) -> Path: ...


class ProcessFailed(Exception):
    """A run that stopped. `meeting_folder` is set once the folder exists, so the CLI can point at it.

    `raw_response_error` is the class name of an OSError that kept `raw_response.txt` from being saved.
    """

    def __init__(
        self,
        stage: Stage | None,
        reason: str,
        detail: str,
        meeting_folder: Path | None = None,
        raw_response_error: str | None = None,
    ) -> None:
        self.stage = stage
        self.reason = reason
        self.detail = detail
        self.meeting_folder = meeting_folder
        self.raw_response_error = raw_response_error
        super().__init__(f"{stage}: {reason}: {detail}")


class ConfidentialRefused(ProcessFailed):
    """ADR-009, spec 0006 AC-8: process_file's own refusal of a confidential meeting."""

    REASON = "confidential_refused"

    def __init__(self) -> None:
        super().__init__(None, self.REASON, CONFIDENTIAL_REFUSED)


class SetupFailed(ProcessFailed):
    """A failure before the first stage, with nothing made on disk; reason is the error's class name."""

    def __init__(self, step: SetupStep, error: OSError) -> None:
        self.step = step
        super().__init__(None, type(error).__name__, "")


class ProcessInterrupted(KeyboardInterrupt):
    """Ctrl+C after the meeting folder exists; still a KeyboardInterrupt, plus the folder to point at."""

    def __init__(self, meeting_folder: Path) -> None:
        self.meeting_folder = meeting_folder
        super().__init__()


def failure_from(stage: Stage, error: Exception, meeting_folder: Path) -> ProcessFailed:
    """spec 0006 AC-7: murmur errors keep reason and detail; OSError keeps its message; others no detail."""
    if isinstance(error, (TranscriptionFailed, SummarizationFailed, RenderFailed)):
        return ProcessFailed(stage, error.reason, error.detail, meeting_folder)
    if isinstance(error, OSError):
        return ProcessFailed(stage, type(error).__name__, str(error), meeting_folder)
    # NFR-08: a pydantic message can echo transcript text, so an unknown error keeps only its class name.
    return ProcessFailed(stage, type(error).__name__, "", meeting_folder)


@contextmanager
def running_stage(stage: Stage, meeting_folder: Path) -> Iterator[None]:
    """Turn anything a stage raises into ProcessFailed with the stage name and the folder (spec 0006 AC-7)."""
    try:
        yield
    except KeyboardInterrupt:
        raise ProcessInterrupted(meeting_folder) from None
    except Exception as error:
        failure = failure_from(stage, error, meeting_folder)
        if isinstance(error, SummarizationFailed) and error.reason == "invalid_json" and error.raw_replies:
            # spec 0002: the bad replies are saved next to the transcript so they can be inspected.
            try:
                write_raw_response(error.raw_replies, meeting_folder)
            except OSError as write_error:
                failure.raw_response_error = type(write_error).__name__
        raise failure from error


def create_meeting_folder(
    meetings_root: Path, recorded_at: datetime, token: Callable[[], str]
) -> tuple[str, Path]:
    """Make `meetings_root/<meeting_id>/` with a fresh id; never reuse an existing folder (spec 0006 AC-3)."""
    meetings_root.mkdir(parents=True, exist_ok=True)
    for _ in range(MAX_MEETING_ID_TRIES):
        meeting_id = new_meeting_id(recorded_at, token)
        folder = meetings_root / meeting_id
        try:
            folder.mkdir(exist_ok=False)
        except FileExistsError:
            continue
        return meeting_id, folder
    raise FileExistsError(f"no free meeting id in {meetings_root} after {MAX_MEETING_ID_TRIES} tries")


def local_now() -> datetime:
    return datetime.now().astimezone()


def process_file(
    audio_path: Path,
    *,
    meeting_type: str,
    client: str | None,
    confidential: bool,
    settings: Settings,
    transcribe: Transcribe = transcribe_audio_file,
    make_provider: MakeProvider = build_provider,
    now: Callable[[], datetime] = local_now,
    token: Callable[[], str] = new_meeting_token,
    progress: Callable[[str], None] = print_to_stderr,
) -> Path:
    """Transcribe, summarize and render one recording; return the note's path (spec 0006 AC-1)."""
    # ADR-009, spec 0006 AC-8: a second guard behind the CLI check, before anything is read or built.
    if confidential:
        raise ConfidentialRefused()
    # spec 0006 AC-2: the file's modified time, local and aware, feeds the id and both models' date.
    try:
        modified_at = audio_path.stat().st_mtime
    except OSError as error:
        # The CLI checked the file, but it can vanish or lose permission before this line.
        raise SetupFailed("reading_recording", error) from error
    recorded_at = datetime.fromtimestamp(modified_at).astimezone()
    # spec 0006 AC-6: built before any folder or transcription, so a missing key fails in a second.
    # ADR-009: the flag is passed through as well, so the router's refusal stays a further layer.
    try:
        provider = make_provider(settings, confidential=confidential)
    except ProviderError as error:
        raise ProcessFailed("summarizing", error.reason, error.detail) from error
    except Exception as error:
        # spec 0006 AC-6: anything else, OSError included, gives its class name and no detail.
        raise ProcessFailed("summarizing", type(error).__name__, "") from error
    try:
        meeting_id, meeting_folder = create_meeting_folder(settings.paths.data_root / "meetings", recorded_at, token)
    except OSError as error:
        raise SetupFailed("creating_meeting_folder", error) from error

    progress("Transcribing\u2026")
    with running_stage("transcribing", meeting_folder):
        transcript = transcribe(audio_path, settings.transcription)
        write_transcript_files(transcript, meeting_folder)

    progress("Summarizing\u2026")
    with running_stage("summarizing", meeting_folder):
        meeting = MeetingDetails(meeting_type=meeting_type, client=client, meeting_date=recorded_at.date())
        summary = summarize_transcript(transcript, meeting, provider, created_at=now())
        write_summary_file(summary, meeting_folder)

    progress("Writing the note\u2026")
    with running_stage("writing", meeting_folder):
        details = NoteDetails(
            meeting_id=meeting_id,
            meeting_date=recorded_at.date(),
            meeting_type=meeting_type,
            client=client,
            # spec 0006 AC-4 (spec 0005 Follow-up): constants until confidential mode and consent exist.
            confidential=False,
            consent=None,
            meeting_folder=meeting_folder,
        )
        return render_note(summary, transcript, details, settings.paths)
