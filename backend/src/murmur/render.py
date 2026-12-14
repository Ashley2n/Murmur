"""Turn a validated summary into a Markdown note in the Obsidian vault (spec 0005)."""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from murmur.providers.base import DETAIL_MAX_CHARACTERS
from murmur.summarize import MEETING_TYPE_PATTERN
from murmur.transcribe import Transcript

RenderFailureReason = Literal[
    "vault_missing",
    "meetings_outside_vault",
    "unknown_meeting_type",
    "invalid_prompt_template",
    "prompt_version_mismatch",
    "invalid_summary",
    "name_collision",
]

MEETING_ID_PATTERN = r"^\d{4}-\d{2}-\d{2}_\d{4}_[0-9a-f]{4}$"
EMPTY_SLUG = "meeting"
SLUG_MAX_CHARACTERS = 60
NON_SLUG_CHARACTERS = re.compile(r"[^a-z0-9]+")


class NoteDetails(BaseModel):
    """The meeting facts the note needs; an input only, never stored (spec 0005 data model)."""

    model_config = ConfigDict(extra="forbid")

    meeting_id: str = Field(pattern=MEETING_ID_PATTERN)
    meeting_date: date
    meeting_type: str = Field(pattern=f"^{MEETING_TYPE_PATTERN}$")
    client: str | None
    confidential: bool
    consent: bool | None
    meeting_folder: Path

    @field_validator("meeting_folder")
    @classmethod
    def meeting_folder_is_absolute(cls, value: Path) -> Path:
        value = value.expanduser()
        if not value.is_absolute():
            raise ValueError("meeting_folder must be an absolute path")
        return value

    @model_validator(mode="after")
    def meeting_date_matches_meeting_id(self) -> "NoteDetails":
        if date.fromisoformat(self.meeting_id[:10]) != self.meeting_date:
            raise ValueError("meeting_date must equal the date at the start of meeting_id")
        return self


@dataclass(frozen=True)
class RenderedNote:
    """Output of the pure render step and input of the write step."""

    title: str
    markdown: str


class RenderFailed(Exception):
    """One error type with a reason code, shaped like `SummarizationFailed` (FR-JOB-03).

    `detail` never holds the title or meeting text (NFR-08); `vault_missing` names the vault path.
    """

    def __init__(self, reason: RenderFailureReason, detail: str) -> None:
        self.reason = reason
        self.detail = detail[:DETAIL_MAX_CHARACTERS]
        super().__init__(f"{reason}: {self.detail}")


def slugify_title(title: str) -> str:
    """AC-1: an ASCII file name stem from the title, `meeting` when nothing is left."""
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii")
    slug = NON_SLUG_CHARACTERS.sub("-", ascii_title.lower()).strip("-")
    if len(slug) > SLUG_MAX_CHARACTERS:
        # Reads one character past 60 so a word ending at 60 survives. Test: test_ac1_slug_longer_than_60_is_cut_at_a_word_boundary
        slug = slug[: SLUG_MAX_CHARACTERS + 1].rpartition("-")[0] or slug[:SLUG_MAX_CHARACTERS]
        slug = slug.rstrip("-")
    return slug or EMPTY_SLUG


def format_duration(seconds: float) -> str:
    """AC-13: `1m` under two minutes, whole minutes rounded down under an hour, then `<h>h <mm>m`."""
    minutes = max(1, int(seconds // 60))
    if minutes < 60:
        return f"{minutes}m"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


def transcript_duration_seconds(transcript: Transcript) -> float:
    """AC-13: the largest segment end, since segments are sorted by start and not by end."""
    return max(0.0, max(segment.end for segment in transcript.segments))
