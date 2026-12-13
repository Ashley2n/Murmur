"""Turn a transcript into a structured meeting summary through any `Provider` (spec 0002)."""

import importlib.resources
import json
import math
import os
import re
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

import jinja2
import yaml
from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    create_model,
    field_validator,
)

from murmur.providers.base import DETAIL_MAX_CHARACTERS, Completion, Message, Provider, ProviderError
from murmur.transcribe import Transcript, render_markdown

# Spec 0002 AC-2: checked before the name ever becomes a file path, so "../x" can't escape the package.
# fullmatch, because `$` alone would also accept a trailing newline.
MEETING_TYPE_PATTERN = r"[a-z][a-z0-9_]*"
SECTION_KEY_PATTERN = r"^[a-z][a-z0-9_]*$"
FRONTMATTER_PATTERN = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.DOTALL)
TITLE_MAX_WORDS = 8
CORRECTIVE_MESSAGE = "Your previous reply was not valid JSON for this schema; return only the JSON."
RAW_REPLY_SEPARATOR = "--- reply {number} ---"
CHARACTERS_PER_TOKEN = 4
CONTEXT_SAFETY_MARGIN_TOKENS = 1000

SummarizationFailureReason = Literal["unknown_meeting_type", "too_long", "invalid_json", "provider_error"]

# Templates are packaged files, not user input, so Jinja2 runs unsandboxed (spec 0002 Security model).
# StrictUndefined: a typo in a template variable fails loudly instead of rendering as blank (R5).
PROMPT_ENVIRONMENT = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)


class SummarizationFailed(Exception):
    """One error type with a reason code; feature 7 stores the reason in meeting.json (FR-JOB-03).

    `detail` never holds transcript or reply text (NFR-08). On `invalid_json`, the replies travel
    separately in `raw_replies` so the caller can save them with `write_raw_response`.
    """

    def __init__(
        self,
        reason: SummarizationFailureReason,
        detail: str,
        raw_replies: list[str] | None = None,
    ) -> None:
        self.reason = reason
        self.detail = detail[:DETAIL_MAX_CHARACTERS]
        self.raw_replies = raw_replies
        super().__init__(f"{reason}: {self.detail}")


class InvalidReply(Exception):
    def __init__(self, detail: str) -> None:
        self.detail = detail
        super().__init__(detail)


class TemplateSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(pattern=SECTION_KEY_PATTERN)
    heading: str
    kind: Literal["text", "bullets", "tasks"]

    @field_validator("key")
    @classmethod
    def key_is_not_title(cls, value: str) -> str:
        # Every content model already has a `title` field (FR-SUM-04).
        if value == "title":
            raise ValueError("`title` is reserved; every template already gets a title")
        return value


class PromptTemplate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    # strict: YAML reads `1.0` as a float and `"1"` as a string; both must fail, not be coerced.
    version: int = Field(ge=1, strict=True)
    sections: list[TemplateSection] = Field(min_length=1)
    body: str

    @field_validator("sections")
    @classmethod
    def section_keys_are_unique(cls, sections: list[TemplateSection]) -> list[TemplateSection]:
        keys = [section.key for section in sections]
        duplicates = sorted({key for key in keys if keys.count(key) > 1})
        if duplicates:
            raise ValueError(f"duplicate section keys: {', '.join(duplicates)}")
        return sections

    @property
    def prompt_version(self) -> str:
        return f"{self.id}@{self.version}"


class MeetingDetails(BaseModel):
    """What the job runner knows about the meeting; an input, never stored (spec 0002 data model)."""

    model_config = ConfigDict(extra="forbid")

    meeting_type: str = Field(pattern=f"^{MEETING_TYPE_PATTERN}$")
    client: str | None
    meeting_date: date


def stripped_and_not_blank(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("must not be blank")
    return value


def trimmed_to_title_length(value: str) -> str:
    """FR-SUM-04: a long title is cut to its first 8 words instead of costing a retry (AC-4)."""
    words = value.split()
    return " ".join(words[:TITLE_MAX_WORDS]) if len(words) > TITLE_MAX_WORDS else value


NonBlankText = Annotated[str, AfterValidator(stripped_and_not_blank)]
Title = Annotated[str, AfterValidator(stripped_and_not_blank), AfterValidator(trimmed_to_title_length)]


class Task(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task: NonBlankText
    # The deadline as spoken ("Thursday"), or null; turning it into a date is not this stage's job.
    due: str | None


class Summary(BaseModel):
    """The contract saved as summary.json; feature 5 renders it (R8)."""

    model_config = ConfigDict(extra="forbid")

    # The validated content model's plain JSON dump; feature 5 validates it again from prompt_version.
    content: dict[str, Any]
    provider: str
    model: str
    prompt_version: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cost_usd: float | None
    # Naive datetimes are rejected so summary.json always says which timezone it means.
    created_at: AwareDatetime


def load_prompt_template(meeting_type: str) -> PromptTemplate:
    """Read `prompts/<meeting_type>.md` from the installed package (spec 0002 AC-2, ADR-014)."""
    prompts = importlib.resources.files("murmur.prompts")
    template_file = prompts / f"{meeting_type}.md"
    if re.fullmatch(MEETING_TYPE_PATTERN, meeting_type) is None or not template_file.is_file():
        available = sorted(entry.name.removesuffix(".md") for entry in prompts.iterdir() if entry.name.endswith(".md"))
        raise SummarizationFailed(
            "unknown_meeting_type",
            f"no prompt template for {meeting_type!r}; available: {', '.join(available)}",
        )
    return parse_prompt_template(template_file.read_text(encoding="utf-8"), expected_id=meeting_type)


def parse_prompt_template(text: str, expected_id: str) -> PromptTemplate:
    """Split once on the opening and closing `---` lines; the YAML is the header, the rest is the body."""
    match = FRONTMATTER_PATTERN.match(text)
    if match is None:
        raise ValueError(f"prompt template {expected_id!r} has no `---` frontmatter block")
    # safe_load only builds plain values; yaml.load could construct arbitrary Python objects.
    frontmatter = yaml.safe_load(match.group(1))
    if not isinstance(frontmatter, dict) or "body" in frontmatter:
        raise ValueError(f"prompt template {expected_id!r} frontmatter must be a mapping without a `body` key")

    template = PromptTemplate.model_validate({**frontmatter, "body": match.group(2)})
    if template.id != expected_id:
        raise ValueError(f"prompt template id {template.id!r} does not match its file name {expected_id!r}")
    return template


def build_content_model(template: PromptTemplate) -> type[BaseModel]:
    """One pydantic model per template: `title` plus one field per declared section (SDD §7.5)."""
    fields: dict[str, Any] = {"title": (Title, ...)}
    for section in template.sections:
        if section.kind == "text":
            fields[section.key] = (NonBlankText, ...)
        elif section.kind == "bullets":
            # Spec 0002 AC-3: a missing list key means the model found nothing, so it becomes [].
            fields[section.key] = (list[str], Field(default_factory=list))
        else:
            fields[section.key] = (list[Task], Field(default_factory=list))
    return create_model(f"{template.id}_content", __config__=ConfigDict(extra="forbid"), **fields)


def inline_schema_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Replace every `$ref` with its `$defs` entry, since some providers reject `$ref` (spec 0002 AC-7)."""
    definitions = schema.get("$defs", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            resolved = {key: resolve(value) for key, value in node.items() if key not in ("$ref", "$defs")}
            if "$ref" in node:
                name = node["$ref"].removeprefix("#/$defs/")
                return {**resolve(definitions[name]), **resolved}
            return resolved
        if isinstance(node, list):
            return [resolve(item) for item in node]
        return node

    return resolve(schema)


def render_prompt(template: PromptTemplate, transcript: Transcript, meeting: MeetingDetails) -> str:
    """Fill the template body with exactly the six variables spec 0002 AC-2 names."""
    return PROMPT_ENVIRONMENT.from_string(template.body).render(
        name=template.name,
        date=meeting.meeting_date.isoformat(),
        client=meeting.client,
        section_keys=", ".join(section.key for section in template.sections),
        speaker_labels=transcript.speaker_labels,
        # The same lines as transcript.md, so the model sees what Ashley sees.
        transcript=render_markdown(transcript).rstrip("\n"),
    )


def summarize_transcript(
    transcript: Transcript,
    meeting: MeetingDetails,
    provider: Provider,
    created_at: datetime,
) -> Summary:
    """One provider call plus at most one corrective turn. Reads no config, clock or Keychain on its own (R1)."""
    template = load_prompt_template(meeting.meeting_type)
    content_model = build_content_model(template)
    json_schema = inline_schema_refs(content_model.model_json_schema())
    messages = [Message(role="user", content=render_prompt(template, transcript, meeting))]

    first = request_completion(provider, messages, json_schema)
    try:
        content = parse_content(first.text, content_model, template.prompt_version)
        completions = [first]
    except InvalidReply as first_problem:
        corrective_messages = [
            *messages,
            Message(role="assistant", content=first.text),
            Message(role="user", content=CORRECTIVE_MESSAGE),
        ]
        second = request_completion(provider, corrective_messages, json_schema)
        try:
            content = parse_content(second.text, content_model, template.prompt_version)
        except InvalidReply as second_problem:
            raise SummarizationFailed(
                "invalid_json",
                f"reply 1: {first_problem.detail} | reply 2: {second_problem.detail}",
                raw_replies=[first.text, second.text],
            ) from second_problem
        completions = [first, second]

    costs = [completion.cost_usd for completion in completions]
    return Summary(
        content=content,
        provider=provider.name,
        model=completions[-1].model,
        prompt_version=template.prompt_version,
        input_tokens=sum(completion.input_tokens for completion in completions),
        output_tokens=sum(completion.output_tokens for completion in completions),
        cost_usd=None if None in costs else sum(costs),
        created_at=created_at,
    )


def request_completion(provider: Provider, messages: list[Message], json_schema: dict[str, Any]) -> Completion:
    estimated_tokens = math.ceil(sum(len(message.content) for message in messages) / CHARACTERS_PER_TOKEN)
    budget_tokens = provider.context_tokens - provider.max_output_tokens - CONTEXT_SAFETY_MARGIN_TOKENS
    if estimated_tokens > budget_tokens:
        raise SummarizationFailed("too_long", f"estimated {estimated_tokens} tokens, budget {budget_tokens}")
    try:
        return provider.complete(messages, json_schema=json_schema, max_tokens=provider.max_output_tokens)
    except ProviderError as error:
        raise SummarizationFailed("provider_error", f"{error.reason}: {error.detail}") from error


def parse_content(reply: str, content_model: type[BaseModel], prompt_version: str) -> dict[str, Any]:
    try:
        parsed = json.loads(repair_reply(reply))
        return content_model.model_validate(parsed).model_dump(mode="json")
    except json.JSONDecodeError as error:
        raise InvalidReply(f"reply is not JSON ({error.msg} at character {error.pos})") from None
    except ValidationError as error:
        raise InvalidReply(
            f"reply does not match {prompt_version}: {describe_validation_errors(error, content_model)}"
        ) from None


def repair_reply(reply: str) -> str:
    start = reply.find("{")
    end = reply.rfind("}")
    if start == -1 or end < start:
        return reply
    return reply[start : end + 1]


def describe_validation_errors(error: ValidationError, content_model: type[BaseModel]) -> str:
    """Field names and error types only. Values and unknown keys come from the reply, so they stay out (NFR-08)."""
    known_fields = set(content_model.model_fields)
    problems = []
    for problem in error.errors(include_input=False, include_url=False):
        location = ".".join(
            str(part) if isinstance(part, int) or part in known_fields or part in Task.model_fields else "<unknown key>"
            for part in problem["loc"]
        )
        problems.append(f"{location or '<root>'}: {problem['type']}")
    return "; ".join(problems)


def write_summary_file(summary: Summary, output_folder: Path) -> None:
    """Write summary.json atomically: .tmp first, then rename, like write_transcript_files (R6, AC-12)."""
    path = output_folder / "summary.json"
    temp_path = path.with_name(f"{path.name}.tmp")
    try:
        temp_path.write_text(summary.model_dump_json(indent=2), encoding="utf-8")
        os.replace(temp_path, path)
    # BaseException so Ctrl+C also cleans up; the error is always re-raised.
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise


def write_raw_response(raw_replies: list[str], output_folder: Path) -> None:
    parts = raw_replies[:1]
    for number, reply in enumerate(raw_replies[1:], start=2):
        parts += [RAW_REPLY_SEPARATOR.format(number=number), reply]
    path = output_folder / "raw_response.txt"
    temp_path = path.with_name(f"{path.name}.tmp")
    try:
        temp_path.write_text("\n".join(parts), encoding="utf-8")
        os.replace(temp_path, path)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise
