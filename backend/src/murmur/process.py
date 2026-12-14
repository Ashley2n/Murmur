"""`murmur process`: one recording to one vault note, in one go (spec 0006, FR-ING-07).

Feature 7 replaces this orchestration with the shared ingest and job runner (spec 0004 AC-17).
"""

import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Literal

from murmur.config import Settings
from murmur.meeting import new_meeting_id, new_meeting_token
from murmur.providers.router import build_provider
from murmur.render import NoteDetails, render_note
from murmur.summarize import MeetingDetails, summarize_transcript, write_summary_file
from murmur.transcribe import transcribe_audio_file, write_transcript_files

# spec 0004's stage names, reused so feature 7's job states read the same.
Stage = Literal["transcribing", "summarizing", "writing"]

# spec 0006 AC-3 (spec 0004 AC-2): token draws before giving up on a free meeting id.
MAX_MEETING_ID_TRIES = 10


class ProcessFailed(Exception):
    """A run that stopped. `meeting_folder` is set once the folder exists, so the CLI can point at it."""

    def __init__(self, stage: Stage | None, reason: str, detail: str, meeting_folder: Path | None = None) -> None:
        self.stage = stage
        self.reason = reason
        self.detail = detail
        self.meeting_folder = meeting_folder
        super().__init__(f"{stage}: {reason}: {detail}")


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


def print_to_stderr(line: str) -> None:
    print(line, file=sys.stderr)


def process_file(
    audio_path: Path,
    *,
    meeting_type: str,
    client: str | None,
    confidential: bool,
    settings: Settings,
    transcribe: Callable = transcribe_audio_file,
    make_provider: Callable = build_provider,
    now: Callable[[], datetime] = local_now,
    token: Callable[[], str] = new_meeting_token,
    progress: Callable[[str], None] = print_to_stderr,
) -> Path:
    """Transcribe, summarize and render one recording; return the note's path (spec 0006 AC-1)."""
    # spec 0006 AC-2: the file's modified time, local and aware, feeds the id and both models' date.
    recorded_at = datetime.fromtimestamp(audio_path.stat().st_mtime).astimezone()
    # spec 0006 AC-6: built before any folder or transcription, so a missing key fails in a second.
    # ADR-009: the flag is passed through, so the router refuses a confidential meeting before any work.
    provider = make_provider(settings, confidential=confidential)
    meeting_id, meeting_folder = create_meeting_folder(settings.paths.data_root / "meetings", recorded_at, token)

    progress("Transcribing\u2026")
    transcript = transcribe(audio_path, settings.transcription)
    write_transcript_files(transcript, meeting_folder)

    progress("Summarizing\u2026")
    meeting = MeetingDetails(meeting_type=meeting_type, client=client, meeting_date=recorded_at.date())
    summary = summarize_transcript(transcript, meeting, provider, created_at=now())
    write_summary_file(summary, meeting_folder)

    progress("Writing the note\u2026")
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
