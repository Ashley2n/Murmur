"""Turn a validated summary into a Markdown note in the Obsidian vault (spec 0005)."""

import importlib.resources
import logging
import os
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal

import jinja2
import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from murmur.config import PathsConfig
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


# --- Writing the note into the vault (spec 0005 AC-8, AC-9, AC-12, AC-14) ---


README_NAME = "README.md"
WRITING_STAGE = "writing"

logger = logging.getLogger("murmur.render")


def write_note(
    note: RenderedNote,
    details: NoteDetails,
    paths: PathsConfig,
    today: Callable[[], date] = date.today,
) -> Path:
    """Write the note into the vault's meetings folder and return its path (AC-9)."""
    folder = meetings_folder_inside_vault(paths)
    folder.mkdir(parents=True, exist_ok=True)
    readme_path = folder / README_NAME
    if not readme_path.exists():
        try:
            link_new_file(
                folder / f".{README_NAME}.tmp", readme_path, render_meetings_readme(paths, today()), details.meeting_id
            )
        except FileExistsError:
            pass  # AC-8: someone made it between the check and the link; theirs stays.
        else:
            logger.info("meetings_readme_created", extra=log_fields(details.meeting_id))
    final_path = folder / f"{details.meeting_date:%Y-%m-%d}-{slugify_title(note.title)}.md"
    link_new_file(folder / f".{details.meeting_id}.md.tmp", final_path, note.markdown, details.meeting_id)
    logger.info("note_written", extra=log_fields(details.meeting_id))
    return final_path


def meetings_folder_inside_vault(paths: PathsConfig) -> Path:
    """AC-12: the vault must exist, and the meetings folder must resolve strictly inside it."""
    if not paths.vault.is_dir():
        raise RenderFailed("vault_missing", str(paths.vault))
    folder = paths.vault / paths.vault_meetings_subdir
    if paths.vault.resolve() not in folder.resolve().parents:
        raise RenderFailed("meetings_outside_vault", paths.vault_meetings_subdir)
    return folder


def render_meetings_readme(paths: PathsConfig, created: date) -> str:
    """AC-8: the meetings folder README, frontmatter by PyYAML so any subdir name stays valid YAML."""
    frontmatter = yaml.safe_dump(
        {"type": "folder-readme", "folder": paths.vault_meetings_subdir, "created": created},
        sort_keys=False,
        allow_unicode=True,
    )
    return load_template("meetings_readme.md.j2").render(frontmatter=frontmatter)


def load_template(name: str) -> jinja2.Template:
    source = importlib.resources.files("murmur.templates").joinpath(name).read_text(encoding="utf-8")
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True, autoescape=False)
    return environment.from_string(source)


def link_new_file(tmp_path: Path, final_path: Path, text: str, meeting_id: str) -> None:
    """AC-9: write a hidden .tmp, hard link it to a name that must not exist yet, then delete the .tmp."""
    try:
        with tmp_path.open("w", encoding="utf-8", newline="\n") as tmp_file:
            tmp_file.write(text)
        os.link(tmp_path, final_path)
    except BaseException:
        # BaseException so Ctrl+C also cleans up. Test: test_ac9_failed_link_leaves_no_tmp_and_no_final_file
        tmp_path.unlink(missing_ok=True)
        raise
    try:
        tmp_path.unlink()
    except OSError:
        # The final file is complete; a later run removes the .tmp (AC-10).
        logger.warning("note_tmp_not_removed", extra=log_fields(meeting_id))


def log_fields(meeting_id: str) -> dict[str, str]:
    """AC-14: every render log carries only the meeting id and the stage, never a title or file name."""
    return {"meeting_id": meeting_id, "stage": WRITING_STAGE}
