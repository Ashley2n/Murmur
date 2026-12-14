"""Turn a validated summary into a Markdown note in the Obsidian vault (spec 0005)."""

import importlib.resources
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal

import jinja2
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from murmur.providers.base import DETAIL_MAX_CHARACTERS
from murmur.summarize import (
    MEETING_TYPE_PATTERN,
    PromptTemplate,
    SummarizationFailed,
    Summary,
    TemplateSection,
    build_content_model,
    describe_validation_errors,
    load_prompt_template,
)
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


# --- Pure render step: summary checks, frontmatter, body (spec 0005 build plan steps 2 and 5) ---

PROMPT_VERSION_PATTERN = re.compile(rf"(?P<id>{MEETING_TYPE_PATTERN})@(?P<version>[1-9]\d*)")
EMPTY_SECTION = "None."
# AC-16 step 3: inline code (and Dataview `= / `$=), links, embeds, footnotes, tags and math.
INLINE_MARKERS = re.compile(r"[`\[#$]")
# AC-16 step 5: every colon followed by a colon, so `:::` also loses every `::`.
DATAVIEW_FIELD_COLON = re.compile(r":(?=:)")
# AC-16 step 6: quotes, callouts, lists, rules, setext headings and code fences only count at a line start.
LINE_START_MARKER = re.compile(r"^(?P<indent>[ \t]*)(?P<marker>[>\-+*=_~])", re.MULTILINE)
LINE_START_NUMBERED = re.compile(r"^(?P<number>[ \t]*\d+)(?P<delimiter>[.)])", re.MULTILINE)
# Templates are packaged files, not user input; the strings they receive are already escaped (AC-16),
# so Jinja's HTML autoescape stays off. StrictUndefined: a typo fails loudly (R5).
NOTE_ENVIRONMENT = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True, autoescape=False)


def render_note_markdown(summary: Summary, transcript: Transcript, details: NoteDetails) -> RenderedNote:
    """The whole note text, after every summary check of AC-11; touches no file outside the package."""
    template = checked_prompt_template(summary, details)
    content = validated_content(summary, template)
    title = content["title"]
    frontmatter = {
        "title": title,
        "type": "meeting",
        "status": "done",
        "tags": ["meeting", f"meeting/{details.meeting_type}"],
        "aliases": [],
        "created": details.meeting_date,
        "source": "murmur",
        "related": [],
        "meeting_id": details.meeting_id,
        "meeting_type": details.meeting_type,
        "duration": format_duration(transcript_duration_seconds(transcript)),
        "client": details.client,
        "confidential": details.confidential,
        "consent": details.consent,
        "provider": summary.provider,
        "model": summary.model,
        "prompt_version": summary.prompt_version,
    }
    markdown = load_note_template().render(
        # AC-3: frontmatter values are not escaped; YAML quoting covers them.
        frontmatter=yaml.safe_dump(
            frontmatter, sort_keys=False, allow_unicode=True, default_flow_style=None, width=10_000
        ),
        confidential=details.confidential,
        sections=[
            {"heading": section.heading, "body": render_section_body(section, content[section.key])}
            for section in template.sections
        ],
        transcript_uri=(details.meeting_folder / "transcript.md").as_uri(),
    )
    return RenderedNote(title=title, markdown=markdown)


def checked_prompt_template(summary: Summary, details: NoteDetails) -> PromptTemplate:
    """AC-11 steps 1 to 4, in order; the prompt file is only read once the summary names this type."""
    match = PROMPT_VERSION_PATTERN.fullmatch(summary.prompt_version)
    if match is None or match["id"] != details.meeting_type:
        raise RenderFailed(
            "prompt_version_mismatch",
            f"summary is {summary.prompt_version}, meeting type is {details.meeting_type}; run summarize again",
        )
    try:
        template = load_prompt_template(details.meeting_type)
    except SummarizationFailed as error:
        raise RenderFailed("unknown_meeting_type", error.detail) from error
    except ValueError as error:
        # pydantic's ValidationError is a ValueError; the class name says which without echoing the file.
        raise RenderFailed("invalid_prompt_template", type(error).__name__) from error
    if template.prompt_version != summary.prompt_version:
        raise RenderFailed(
            "prompt_version_mismatch",
            f"summary is {summary.prompt_version}, current prompt is {template.prompt_version}; run summarize again",
        )
    return template


def validated_content(summary: Summary, template: PromptTemplate) -> dict[str, Any]:
    """AC-11 step 5: render from the validated model's dump, so the title is trimmed like the file name."""
    content_model = build_content_model(template)
    try:
        return content_model.model_validate(summary.content).model_dump()
    except ValidationError as error:
        raise RenderFailed("invalid_summary", describe_validation_errors(error, content_model)) from None


def load_note_template() -> jinja2.Template:
    text = importlib.resources.files("murmur.templates").joinpath("note.md.j2").read_text(encoding="utf-8")
    return NOTE_ENVIRONMENT.from_string(text)


def render_section_body(section: TemplateSection, value: Any) -> str:
    """AC-4 and AC-5: one section's body, every model string escaped (AC-16); `None.` when nothing is left."""
    if section.kind == "text":
        lines = text_lines(value)
    elif section.kind == "bullets":
        lines = [f"- {escape_model_text(item)}" for item in map(collapse_whitespace, value) if item]
    else:
        lines = [task_line(task["task"], task["due"]) for task in value if collapse_whitespace(task["task"])]
    return "\n".join(lines) if lines else EMPTY_SECTION


def text_lines(value: str) -> list[str]:
    """AC-4: split on newlines only, trim each line, one empty line at most between paragraphs."""
    lines: list[str] = []
    for line in normalize_model_text(value).split("\n"):
        line = line.strip()
        if line or (lines and lines[-1]):
            lines.append(escape_model_text(line) if line else "")
    while lines and not lines[-1]:
        lines.pop()
    return lines


def task_line(task: str, due: str | None) -> str:
    """AC-5: `- [ ] <task> (due: <due>) #meeting`, the due part left out when it is null or blank."""
    task_text = escape_model_text(collapse_whitespace(task))
    due_text = collapse_whitespace(due) if due is not None else ""
    if due_text:
        return f"- [ ] {task_text} (due: {escape_model_text(due_text)}) #meeting"
    return f"- [ ] {task_text} #meeting"


def normalize_model_text(text: str) -> str:
    """AC-4: CRLF and CR become LF; control characters other than newline and tab are removed."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(
        character
        for character in text
        if character in "\n\t"
        or (unicodedata.category(character) != "Cc" and character not in "\u2028\u2029")
    )


def collapse_whitespace(text: str) -> str:
    """AC-4: bullets and task fields are one line: every whitespace run becomes one space, then trimmed."""
    return " ".join(normalize_model_text(text).split())


def escape_model_text(text: str) -> str:
    """AC-16: model text stays plain text in Obsidian: no Markdown structure, tag, link, embed, HTML or Dataview code.

    The order matters: backslashes are doubled first, so one from the model can never cancel a later escape.
    """
    text = text.replace("\\", "\\\\")
    text = text.replace("&", "&amp;").replace("<", "&lt;")
    text = INLINE_MARKERS.sub(r"\\\g<0>", text)
    text = text.replace("%%", "\\%\\%")
    text = DATAVIEW_FIELD_COLON.sub(":\\\\", text)
    text = LINE_START_MARKER.sub(r"\g<indent>\\\g<marker>", text)
    return LINE_START_NUMBERED.sub(r"\g<number>\\\g<delimiter>", text)
