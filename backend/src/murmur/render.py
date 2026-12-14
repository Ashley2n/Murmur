"""Turn a validated summary into a Markdown note in the Obsidian vault (spec 0005)."""

import importlib.resources
import logging
import os
import re
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal

import jinja2
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from murmur.config import PathsConfig
from murmur.providers.base import DETAIL_MAX_CHARACTERS
from murmur.summarize import (
    FRONTMATTER_PATTERN,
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
PROMPT_VERSION_PATTERN = re.compile(rf"(?P<id>{MEETING_TYPE_PATTERN})@(?P<version>[1-9]\d*)")
EMPTY_SECTION = "None."
# AC-16 step 3: inline code (and Dataview `= / `$=), links, embeds, footnotes, tags and math.
INLINE_MARKERS = re.compile(r"[`\[#$]")
# AC-16 step 5: every colon followed by a colon, so `:::` also loses every `::`.
DATAVIEW_FIELD_COLON = re.compile(r":(?=:)")
# AC-16 step 6: quotes, callouts, lists, rules, setext headings and code fences only count at a line start.
LINE_START_MARKER = re.compile(r"^(?P<indent>[ \t]*)(?P<marker>[>\-+*=_~])", re.MULTILINE)
LINE_START_NUMBERED = re.compile(r"^(?P<number>[ \t]*\d+)(?P<delimiter>[.)])", re.MULTILINE)
# AC-16 step 7 is every `|` (no tables). Step 8 breaks bare-URL autolinks: the colon of any `scheme://`,
# and the dot of a `www.` with no letter or digit before it.
AUTOLINK_SCHEME = re.compile(r"(?P<scheme>[a-z][a-z0-9+.-]*):(?=//)", re.IGNORECASE)
AUTOLINK_WWW = re.compile(r"(?<![a-z0-9])(?P<www>www)\.", re.IGNORECASE)
README_NAME = "README.md"
MAX_NAME_SUFFIX = 99
WRITING_STAGE = "writing"
# AC-3 and AC-8: a wide line so PyYAML never folds a long title onto a second line.
YAML_LINE_WIDTH = 10_000

logger = logging.getLogger("murmur.render")

# One environment for the note and README templates, like summarize.PROMPT_ENVIRONMENT; the strings it
# receives are already escaped (AC-16), so autoescape stays off.
TEMPLATE_ENVIRONMENT = jinja2.Environment(
    loader=jinja2.FunctionLoader(
        lambda name: importlib.resources.files("murmur.templates").joinpath(name).read_text(encoding="utf-8")
    ),
    undefined=jinja2.StrictUndefined,
    keep_trailing_newline=True,
    autoescape=False,
)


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
    markdown = TEMPLATE_ENVIRONMENT.get_template("note.md.j2").render(
        # AC-3: frontmatter values are not escaped; YAML quoting covers them.
        frontmatter=dump_frontmatter(frontmatter),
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
    text = LINE_START_NUMBERED.sub(r"\g<number>\\\g<delimiter>", text)
    text = text.replace("|", "\\|")
    text = AUTOLINK_SCHEME.sub(r"\g<scheme>\\:", text)
    return AUTOLINK_WWW.sub(r"\g<www>\\.", text)


# --- Writing the note into the vault (spec 0005 AC-8, AC-9, AC-12, AC-14) ---




def render_note(
    summary: Summary,
    transcript: Transcript,
    details: NoteDetails,
    paths: PathsConfig,
    today: Callable[[], date] = date.today,
) -> Path:
    """Public entry: the note's path in the vault, new or reused (spec 0005 interface)."""
    # Rendering first runs every AC-11 check before the disk is touched.
    note = render_note_markdown(summary, transcript, details)
    return write_note(note, details, paths, today)


def write_note(
    note: RenderedNote,
    details: NoteDetails,
    paths: PathsConfig,
    today: Callable[[], date] = date.today,
) -> Path:
    """Write the note into the vault's meetings folder and return its path (AC-9)."""
    folder = meetings_folder_inside_vault(paths)
    tmp_path = folder / f".{details.meeting_id}.md.tmp"
    existing = existing_note(folder, details)
    if existing is not None:
        # AC-10: a crash after the link but before meeting.json recorded the path must not leave a second note.
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            logger.warning("note_tmp_not_removed", extra=log_fields(details.meeting_id))
        logger.info("note_reused", extra=log_fields(details.meeting_id))
        return existing
    folder.mkdir(parents=True, exist_ok=True)
    readme_path = folder / README_NAME
    if not readme_path.exists():
        created = link_new_file(
            folder / f".{README_NAME}.tmp", [readme_path], render_meetings_readme(paths, today()), details.meeting_id
        )
        # AC-8: None means someone made it between the check and the link; theirs stays.
        if created is not None:
            logger.info("meetings_readme_created", extra=log_fields(details.meeting_id))
    stem = f"{details.meeting_date:%Y-%m-%d}-{slugify_title(note.title)}"
    final_path = link_new_file(tmp_path, candidate_note_paths(folder, stem), note.markdown, details.meeting_id)
    if final_path is None:
        raise RenderFailed("name_collision", f"the name and suffixes -2 to -{MAX_NAME_SUFFIX} are all taken")
    logger.info("note_written", extra=log_fields(details.meeting_id))
    return final_path


def existing_note(folder: Path, details: NoteDetails) -> Path | None:
    """AC-10: the first note, in sorted name order, of this meeting's date whose frontmatter has its meeting_id."""
    if not folder.is_dir():
        return None
    for candidate in sorted(folder.glob(f"{details.meeting_date:%Y-%m-%d}-*.md")):
        if frontmatter_meeting_id(candidate) == details.meeting_id:
            return candidate
    return None


def frontmatter_meeting_id(path: Path) -> str | None:
    """AC-10: the file's frontmatter `meeting_id`, or None for any file that is not one of ours."""
    try:
        match = FRONTMATTER_PATTERN.match(path.read_text(encoding="utf-8"))
        frontmatter = yaml.safe_load(match.group(1)) if match else None
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    meeting_id = frontmatter.get("meeting_id") if isinstance(frontmatter, dict) else None
    return meeting_id if isinstance(meeting_id, str) else None


def candidate_note_paths(folder: Path, stem: str) -> Iterator[Path]:
    """AC-2: `<stem>.md`, then `<stem>-2.md` up to `<stem>-99.md`; `-1` is never used."""
    yield folder / f"{stem}.md"
    for suffix in range(2, MAX_NAME_SUFFIX + 1):
        yield folder / f"{stem}-{suffix}.md"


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
    frontmatter = dump_frontmatter(
        {"type": "folder-readme", "folder": paths.vault_meetings_subdir, "created": created}
    )
    return TEMPLATE_ENVIRONMENT.get_template("meetings_readme.md.j2").render(frontmatter=frontmatter)


class FrontmatterDumper(yaml.SafeDumper):
    """Block style for the frontmatter itself, flow style (`[a, b]`) for every list in it."""


FrontmatterDumper.add_representer(
    list, lambda dumper, data: dumper.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=True)
)


def dump_frontmatter(fields: dict[str, Any]) -> str:
    """AC-3 and AC-8: one YAML style for every frontmatter Murmur writes, keys in the given order.

    `default_flow_style=None` alone would write a mapping of only scalars, like the README's, as one `{...}` line.
    Test: test_ac8_missing_meetings_folder_and_readme_are_created_from_the_template
    """
    return yaml.dump(
        fields,
        Dumper=FrontmatterDumper,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=YAML_LINE_WIDTH,
    )


def link_new_file(tmp_path: Path, candidates: Iterable[Path], text: str, meeting_id: str) -> Path | None:
    """AC-9 and AC-2: write a hidden .tmp, hard link it to the first candidate name that does not exist, delete the .tmp.

    Returns None when every candidate is taken. `os.link` never replaces an existing file, so a name taken
    between any check and the link is skipped, never overwritten.
    """
    final_path = None
    try:
        with tmp_path.open("w", encoding="utf-8", newline="\n") as tmp_file:
            tmp_file.write(text)
        for candidate in candidates:
            try:
                os.link(tmp_path, candidate)
            except FileExistsError:
                continue
            final_path = candidate
            break
    except BaseException:
        # BaseException so Ctrl+C also cleans up. Test: test_ac9_failed_link_leaves_no_tmp_and_no_final_file
        tmp_path.unlink(missing_ok=True)
        raise
    try:
        tmp_path.unlink()
    except OSError:
        # The final file is complete; a later run removes the .tmp (AC-10).
        logger.warning("note_tmp_not_removed", extra=log_fields(meeting_id))
    return final_path


def log_fields(meeting_id: str) -> dict[str, str]:
    """AC-14: every render log carries only the meeting id and the stage, never a title or file name."""
    return {"meeting_id": meeting_id, "stage": WRITING_STAGE}
