# 0005. Render the vault note

**Date**: 2026-12-13
**Status**: In Progress

## Summary

This feature turns a finished `summary.json` into a Markdown note in your Obsidian vault at `02-Areas/Meetings/YYYY-MM-DD-<title>.md`, with the vault's frontmatter (the YAML block at the top that Dataview reads). One Jinja2 template walks the sections listed in the meeting type's prompt file, so a new meeting type later needs no new note template. The note is written in one step (a hidden temporary file, then a hard link to the final name), so it is never half written and never replaces a note that already exists. Text from the model is escaped so it can never create tags, links, embeds or Dataview code in your vault, and the renderer takes its meeting details as a small input model (`NoteDetails`), so it can be built now, before `meeting.json` exists (feature 7).

## Requirements

**User stories**:
- As Ashley, I want each processed meeting to appear as a note in `02-Areas/Meetings/` with frontmatter Dataview can read, so that I can find and query my meetings like any other note.
- As Ashley, I want my action items as checkboxes tagged `#meeting`, so that they show up in Obsidian task queries and on my dashboard.
- As Ashley, I want Murmur to never overwrite a note, so that edits I make to a note are never lost.
- As Ashley, I want whatever was said in a meeting to stay plain text in my vault, so that a sentence can never become a tag, a link or code that runs in Obsidian.

**Acceptance criteria** (the contract):
- **AC-1** (FR-OUT-01): `render_note` writes to `<meetings folder> / f"{details.meeting_date:%Y-%m-%d}-{slug}.md"`, where the meetings folder is `paths.vault / paths.vault_meetings_subdir` (AC-12). The slug comes from the validated summary title: NFKD normalization, then non ASCII characters dropped, lowercased, every run of characters other than `a-z` and `0-9` becomes one `-`, leading and trailing `-` removed. A slug longer than 60 characters becomes `slug[:61].rpartition("-")[0]` (cut at the last `-` within the first 61 characters, so a word ending exactly at 60 is kept), or `slug[:60]` when that is empty; a trailing `-` left by the cut is removed. An empty result becomes `meeting`. Examples: `Acme Q4 Scope Review` → `acme-q4-scope-review`; `Réunion équipe` → `reunion-equipe`; `Straße Planung` → `strae-planung`; `会议记录` → `meeting`.
- **AC-2** (FR-OUT-01): The first name tried has no suffix. When a name is taken (by anything: AC-10 has already returned if this meeting's note exists), the next name is `<stem>-2.md`, then `-3` … up to `-99` (`-1` is never used; the suffix is added after the 60 character cut). Past `-99`: `RenderFailed("name_collision")`. The final name is created with `os.link`, so a file that appears between the check and the write is never replaced: `FileExistsError` moves on to the next suffix. No existing file in the folder is ever changed.
- **AC-3** (FR-OUT-02): The note starts with `---\n`, then `data` dumped by PyYAML's safe dumper with block style for the mapping and flow style for every list, `sort_keys=False, allow_unicode=True, width=10_000` (one helper, `dump_frontmatter`, also used for the README in AC-8), then `---\n`. `data` has exactly these keys in this order: `title` (validated summary title), `type: meeting`, `status: done`, `tags` (`[meeting, meeting/<meeting_type>]`, flow style), `aliases: []`, `created` (`details.meeting_date`, a YAML date), `source: murmur`, `related: []`, `meeting_id`, `meeting_type`, `duration` (AC-13), `client` (string or `null`), `confidential` (bool), `consent` (`true`, `false` or `null`; `null` means nobody was asked, which is every M1 meeting), `provider`, `model`, `prompt_version` (all three from `summary`). Frontmatter values are not escaped (YAML quoting covers them). `yaml.safe_load` of the block returns the same values, including a title holding `:`, `"`, `#`, a leading `-`, or a word such as `yes` or `null`.
- **AC-4** (FR-OUT-02): The body matches the golden example under *Feature design* line for line: one empty line after the frontmatter, then one `## <heading>` per section in the prompt template's `sections` list, in that order (General: Summary, Key points, Decisions, My action items, Their action items / waiting on, Open questions, People mentioned), each heading followed by an empty line, its body, and an empty line. There is no `# <title>` heading (Obsidian shows the file name). Every model string is first normalized: `\r\n` and `\r` become `\n`, and control characters other than `\n` and `\t` (Unicode category `Cc`, plus U+2028 and U+2029) are removed. Kind `text` then splits on `\n` only, trims each line, reduces runs of empty lines to one, and renders the result as paragraphs: inside one paragraph a single newline stays single (a soft line break), and only an empty line separates paragraphs. Kind `bullets` renders one `- <item>` per string, with every run of whitespace (newlines included) collapsed to one space and the item trimmed. Kind `tasks` renders per AC-5. Blank items are dropped first; a section with nothing left renders `None.`. The file ends with exactly one newline.
- **AC-5** (FR-OUT-03): Each task renders as `- [ ] <task> (due: <due>) #meeting`, or `- [ ] <task> #meeting` when `due` is `null` or blank after trimming. `task` and `due` are whitespace collapsed and trimmed like bullets, and escaped (AC-16) before ` #meeting` is added. A Dataview task query `TASK FROM "02-Areas/Meetings"` lists them.
- **AC-6** (FR-OUT-04): The note never contains transcript segment text. After the last section it has an empty line, a `---` line, an empty line, then `Transcript: [transcript.md](<uri>)`, where `<uri>` is `(details.meeting_folder / "transcript.md").as_uri()` (absolute, percent encoded). The renderer does not check that the file exists (feature 3 writes it before this stage runs).
- **AC-7**: When `details.confidential` is true, the body's first lines (after the empty line that follows the frontmatter, before the first section) are `> [!warning] Confidential` and an empty line. When false, there is no callout.
- **AC-8** (FR-OUT-05): If nothing named `README.md` exists in the meetings folder, it is created (with any missing parent folders inside the vault) before the note is written, from the packaged template `templates/meetings_readme.md.j2`: frontmatter `type: folder-readme`, `folder: <vault_meetings_subdir>`, `created: <today>` (an ISO date, unquoted, like `created` in AC-3), then `## Purpose` ("Meeting notes written by Murmur, one per recording.") and `## Context` ("Files are named YYYY-MM-DD-<title>.md. Murmur never overwrites a note, so edit them freely. Transcripts stay in the meeting folder under Murmur's data folder."). It is written to `.README.md.tmp` and linked like AC-9; a `FileExistsError` on the link means someone made it meanwhile and is not an error. Anything already named `README.md` (even a folder) is left alone. Creating it logs `meetings_readme_created`.
- **AC-9** (R6): The note text is first written to `.<meeting_id>.md.tmp` (a hidden file Obsidian ignores) in the meetings folder, opened with mode `"w"` (so a leftover `.tmp` from an earlier crash is simply overwritten), `encoding="utf-8"` and `newline="\n"`, then linked to its final name (AC-2), then the `.tmp` is deleted. If writing or linking fails (including Ctrl+C), the `.tmp` is deleted and the error is raised again; no final name ever holds a partial note. If the link succeeded but deleting the `.tmp` fails, the note is complete: `note_tmp_not_removed` is logged at WARNING and the note path is returned (a later run removes it, AC-10).
- **AC-10** (FR-JOB-02 support): Before naming, `render_note` reads every `<meeting_date>-*.md` in the meetings folder and parses its frontmatter with `summarize.FRONTMATTER_PATTERN` and `yaml.safe_load`. A file that raises `OSError`, `UnicodeDecodeError` or `yaml.YAMLError`, has no frontmatter, or whose frontmatter is not a mapping, is skipped (it is not ours). If one or more have `meeting_id` equal to `details.meeting_id`, `render_note` returns the first in sorted name order, writes nothing, deletes a leftover `.<meeting_id>.md.tmp` if present, and logs `note_reused`. So a crash after the link but before `meeting.json` records `note_path` never leaves a second note.
- **AC-11**: The summary is checked before any file or folder is touched, in this order. (1) `summary.prompt_version` must match `^(?P<id>[a-z][a-z0-9_]*)@(?P<version>[1-9]\d*)$` (the id part built from `summarize.MEETING_TYPE_PATTERN`); (2) `id` must equal `details.meeting_type`. A failure of (1) or (2) raises `RenderFailed("prompt_version_mismatch", "summary is <x>, meeting type is <details.meeting_type>; run summarize again")`. (3) Only then `load_prompt_template(details.meeting_type)` runs: a `SummarizationFailed` from it becomes `RenderFailed("unknown_meeting_type", <its detail>)`, and a `ValueError` or `ValidationError` from a broken prompt file becomes `RenderFailed("invalid_prompt_template", <class name>)`. (4) The template's `prompt_version` must equal `summary.prompt_version`; otherwise `RenderFailed("prompt_version_mismatch", "summary is <x>, current prompt is <y>; run summarize again")`. (5) `summary.content` must validate against `build_content_model(template)`; otherwise `RenderFailed("invalid_summary", summarize.describe_validation_errors(...))` (field names, never values). The note is rendered from the validated model's `model_dump()`, never from the raw `content`, so the title is trimmed the same way for the file name and the note.
- **AC-12**: When `paths.vault` does not exist or is not a folder, `render_note` raises `RenderFailed("vault_missing", <the vault path>)` and creates nothing. When `(paths.vault / paths.vault_meetings_subdir).resolve()` is not strictly inside `paths.vault.resolve()` (an absolute subdir, one with `..`, or an empty or `.` subdir that points at the vault itself), it raises `RenderFailed("meetings_outside_vault", <the subdir>)` and creates nothing. Murmur never creates the vault itself, only folders inside it.
- **AC-13**: `duration` comes from `max(0.0, max(segment.end for segment in transcript.segments))` (segments are sorted by start, not end), formatted as `1m` under 120 seconds, `<m>m` under 60 minutes (whole minutes, rounded down, so 2534.9 s → `42m`), and `<h>h <mm>m` from 60 minutes (3900 s → `1h 05m`).
- **AC-14** (NFR-08, R7): `render_note` logs only through `logging.getLogger("murmur.render")`, with events `note_written`, `note_reused`, `meetings_readme_created` and `note_tmp_not_removed`, each with `extra={"meeting_id": ..., "stage": "writing"}`. No log record holds the title, a file name, or any summary or transcript text.
- **AC-15** (Done when, manual): Rendering the fixture summary (`verify.md` step, `uv run python -c ...` with a temp `MURMUR_CONFIG`) first into a scratch vault, then once into the real vault: the note opens cleanly in Obsidian, frontmatter shows as properties, Dataview `TABLE meeting_type, duration, client FROM "02-Areas/Meetings" WHERE meeting_id` reads the fields (without the `WHERE`, the README shows as an empty row) (duration shows as a duration), the `#meeting` tasks appear in a task query, the transcript link opens `transcript.md`, the confidential callout renders as a warning box, a bare URL (`https://…` or `www.…`) in the summary shows as plain text that is not clickable, a `|` table attempt shows as text and not as a table, the escapes show as the original characters (⚠ unsourced until checked in the real app), and the hard link worked in the real vault folder. The Dataview setting "Enable inline JavaScript queries" is checked and noted.
- **AC-16** (security): Every string from the model that goes into the body (section text, bullets, `task`, `due`) passes through `escape_model_text` after line and whitespace handling (AC-4), in this order: (1) every `\` → `\\`, first, so a backslash from the model can never cancel a later escape; (2) `&` → `&amp;`, then `<` → `&lt;` (no HTML, which blocks `<iframe>` and similar); (3) every backtick, `[`, `#` and `$` gets a `\` before it (no inline code, so no Dataview `` `= …` `` or `` `$= …` ``; no wikilinks, embeds, links or footnotes; no tags, so `#budget`, `#é`, `#1` and `C#` all stay text; no math); (4) `%%` → `\%\%` (no hidden comments); (5) every `:` followed by another `:` gets a `\` before that second `:`, so `::` → `:\:` and `:::` → `:\:\:` (no Dataview inline fields); (6) at the start of each line, after leading spaces, one of `>`, `-`, `+`, `*`, `=`, `_`, `~` gets a `\` before it, and digits followed by `.` or `)` get the `\` before that delimiter (`1\.`, `2\)`), so there are no quotes, callouts, lists, rules, setext headings or code fences (`#` is already covered by step 3); (7) every `|` → `\|` (no tables); (8) bare-URL autolinks are broken: the `:` of any `scheme://` (a letter, then letters, digits, `+`, `.` or `-`, case ignored) gets a `\` before it (`https\://`, `http\://`, `obsidian\://`), and the `.` of a `www.` with no letter or digit right before it gets one (`www\.`) (Ashley, 2026-12-13). Steps 2 to 8 only add a `\` (or, in step 2, the entity text `amp;` and `lt;`) and no later step matches a `\`, `&` or the entity text, so nothing is escaped twice; step 5 looks ahead one character and step 8 looks behind one, and no earlier escape can hide a match from either: steps 1 to 7 never add a `:` or `/`, and the only letters they add (step 2's entities) end in `;`, so a `www` right after one still counts as a word start. Email addresses and `mailto:` links are not escaped. The escaped text renders in Obsidian's reading view as the original characters.

## Decision

**Chosen option**: Option 1: one generic Jinja2 note template that loops over the prompt's sections, with the frontmatter written by PyYAML.

`murmur/render.py` exposes `render_note(summary, transcript, details, paths) -> Path`, built from a pure function that makes the note text and an edge function that writes it into the vault without ever overwriting.

**Implementation skills**: `pydantic` (`pydantic/skills`, `.agents/skills/pydantic/`) for `NoteDetails` and validating `summary.content` · `pytest-coverage` (`github/awesome-copilot`, `.agents/skills/pytest-coverage/`)

## Rationale

Reasoning, options and the per question decision table: see [rationale.md](rationale.md).

## Feature design

**Data model sketch**:

| Model | Where | Fields | Notes |
|---|---|---|---|
| `NoteDetails` (new, pydantic, `extra="forbid"`) | `render.py` | `meeting_id: str` (pattern `^\d{4}-\d{2}-\d{2}_\d{4}_[0-9a-f]{4}$`, same as spec 0004), `meeting_date: date`, `meeting_type: str` (pattern `MEETING_TYPE_PATTERN` from `summarize.py`), `client: str \| None`, `confidential: bool`, `consent: bool \| None`, `meeting_folder: Path` | an input, never stored. Validators: `meeting_folder` is expanded (`expanduser`) and must be absolute; `meeting_date` must equal the date at the start of `meeting_id`. Feature 6 builds it from its flags, feature 7's `default_stages` adapter from `Meeting` |
| `RenderedNote` (new, frozen dataclass) | `render.py` | `title: str`, `markdown: str` | output of the pure step, input of the write step |
| `RenderFailed` (new exception) | `render.py` | `reason: str`, `detail: str` | same shape as `SummarizationFailed`; reasons `vault_missing`, `meetings_outside_vault`, `unknown_meeting_type`, `invalid_prompt_template`, `prompt_version_mismatch`, `invalid_summary`, `name_collision` |
| `Summary`, `Transcript` | unchanged (features 3, 4) | | read only |

No relationships; no stored state. The note file itself is the output.

**State transitions**: none. The note is written once; after that it belongs to you.

**API surface** (Python functions in `murmur/render.py`):

| Function | Kind | Key inputs | Key outputs | Auth | Key errors |
|---|---|---|---|---|---|
| `render_note(summary, transcript, details, paths, today=date.today)` | public entry | `Summary`, `Transcript`, `NoteDetails`, `PathsConfig`, injectable clock passed through to `write_note` | `Path` of the note (new or reused) | local process | `RenderFailed` (all reasons), `OSError` from the disk |
| `render_note_markdown(summary, transcript, details)` | pure | as above, no paths | `RenderedNote` | none | `RenderFailed` (`unknown_meeting_type`, `invalid_prompt_template`, `prompt_version_mismatch`, `invalid_summary`) |
| `write_note(note, details, paths, today=date.today)` | edge (I/O) | `RenderedNote`, `NoteDetails`, `PathsConfig`, injectable clock for the README date | `Path` | local process | `RenderFailed` (`vault_missing`, `meetings_outside_vault`, `name_collision`), `OSError` |
| `escape_model_text(text)` | pure helper | `str` | `str` (AC-16) | none | none |
| `slugify_title(title)` | pure helper | `str` | `str` (AC-1) | none | none |
| `format_duration(seconds)` | pure helper | `float` | `str` (AC-13) | none | none |

`render_note` calls `render_note_markdown` first, so every summary check (AC-11) runs before `write_note` touches the disk. Templates live in the package as `murmur/templates/note.md.j2` and `murmur/templates/meetings_readme.md.j2` (with an `__init__.py`, like `murmur/prompts/`), loaded with `importlib.resources` through one module-level Jinja environment, `jinja2.Environment(loader=FunctionLoader(...), undefined=StrictUndefined, keep_trailing_newline=True, autoescape=False)`, like `summarize.PROMPT_ENVIRONMENT`; the template receives already escaped strings and the frontmatter as one ready YAML string.

**Golden example** (General, not confidential; `tests/fixtures/` holds this as the expected file, and a test compares it byte for byte):

```markdown
---
title: Acme Q4 Scope Review
type: meeting
status: done
tags: [meeting, meeting/general]
aliases: []
created: 2026-10-12
source: murmur
related: []
meeting_id: 2026-10-12_1430_a1b2
meeting_type: general
duration: 42m
client: Acme
confidential: false
consent: null
provider: openrouter
model: openrouter/free
prompt_version: general@1
---

## Summary

We agreed the Q4 scope and moved the launch to November.

## Key points

- Scope cut to three features

## Decisions

None.

## My action items

- [ ] Send revised scope (due: Thursday) #meeting

## Their action items / waiting on

None.

## Open questions

None.

## People mentioned

- Dana

---

Transcript: [transcript.md](file:///tmp/vault-test/meetings/2026-10-12_1430_a1b2/transcript.md)
```

**Value sourcing**:

| Action | Value produced / displayed | Source |
|---|---|---|
| render | `title` | validated content model's `title` (trimmed to 8 words by `summarize.Title`) |
| render | `created`, file name date | `details.meeting_date` |
| render | `meeting_id`, `meeting_type`, `client`, `confidential`, `consent` | `NoteDetails` fields |
| render | `duration` | derived: `max(segment.end)` over `transcript.segments`, at least 0 (AC-13) |
| render | `provider`, `model`, `prompt_version` | `summary` fields |
| render | `tags` | derived: `["meeting", f"meeting/{details.meeting_type}"]` |
| render | `type`, `status`, `source`, `aliases`, `related` | constants `meeting`, `done`, `murmur`, `[]`, `[]` (SDD §8.1, vault basic note template) |
| render | section headings, order, kinds | `load_prompt_template(details.meeting_type)` (spec 0002) |
| render | section values | validated content model's `model_dump()` (AC-11), escaped (AC-16) |
| render | `invalid_summary` detail | `summarize.describe_validation_errors` |
| render | transcript link | derived: `(details.meeting_folder / "transcript.md").as_uri()` |
| write | meetings folder | `paths.vault / paths.vault_meetings_subdir` (config, R4), checked inside the vault (AC-12) |
| write | file name | `meeting_date` + `slugify_title(title)` + collision suffix |
| write | existing note's `meeting_id` | frontmatter parsed with `summarize.FRONTMATTER_PATTERN` + `yaml.safe_load` |
| write | README `created` | `today()` (injected, defaults to `date.today`) |
| write | README `folder` | `paths.vault_meetings_subdir` |

**Key invariants**:
- No existing file in the meetings folder is ever modified or replaced (final names only appear through `os.link`).
- A final note name never holds a partial note.
- At most one note per `meeting_id` among a date's files (while you keep its name and `meeting_id`).
- The summary is fully checked before the vault is touched; nothing is written outside the vault.
- Frontmatter always round trips through `yaml.safe_load` to the values written.
- Model text never becomes Markdown structure, a tag, a link, an embed, HTML or Dataview code.
- The note holds no transcript text; logs hold no title, file name or meeting text.
- There is always an empty line before the `---` above the transcript link (a `---` right under a text line would turn that line into a heading).

**Security model**: Local process only. Model text is untrusted input: it comes from what anyone in the meeting said, so it is escaped (AC-16) before it reaches the vault, where Obsidian and Dataview would otherwise interpret it (tags, embeds, inline queries, and inline JavaScript if that Dataview setting is on). The note holds meeting summaries, client names and confidential flags, so where the vault syncs matters: the vault is a git repo with a GitHub remote, and iCloud Desktop & Documents may sync `~/Documents`. Murmur never touches the vault's git files. A manual `verify.md` step has you add `02-Areas/Meetings/*` with `!02-Areas/Meetings/README.md` to the vault's `.gitignore`, and confirm whether iCloud syncs `~/Documents`. ADR-009 (confidential meetings never reach a cloud model) is unaffected: rendering makes no network calls.

**Configuration required**: none new. Uses the existing `paths.vault` and `paths.vault_meetings_subdir`.

**Critical test scenarios**:
- Happy path: the General fixture renders byte for byte to the golden example as `2026-10-12-acme-q4-scope-review.md` in a temp vault, with README created, verifies **AC-1**, **AC-3**, **AC-4**, **AC-5**, **AC-6**, **AC-8**
- Collision: an existing `2026-10-12-acme-q4-scope-review.md` from another meeting is left byte for byte unchanged and the note goes to `-2`; a patched `os.link` raising `FileExistsError` once also moves to the next suffix, verifies **AC-2**
- Crash and rerun: a note with this `meeting_id` and a leftover `.tmp` already exist; `render_note` returns the existing path, writes nothing new, deletes the `.tmp`; an unreadable or broken frontmatter file beside it is skipped, verifies **AC-10**, **AC-9**
- Write failure: a patched `os.link` raising `OSError` leaves no `.tmp` and no final file; a patched `unlink` failing after the link returns the path and logs `note_tmp_not_removed`, verifies **AC-9**
- Bad input: `general@0`, `general1`, a type mismatch, an unknown type, and content missing `my_actions` each raise the right `RenderFailed` reason with an empty temp vault afterwards, verifies **AC-11**; a missing vault and a `../outside` subdir raise `vault_missing` and `meetings_outside_vault`, verifies **AC-12**
- Injection: a summary whose text holds `#budget`, `` `$= dv.el("b","x")` ``, `` \`$= x` ``, `\#tag`, `![[secret]]`, `[click](https://x)`, `[^1]`, `owner:: me`, `$$x$$`, `<iframe src=x>`, `%%hide%%`, and lines `## Fake`, `- [ ] fake task #meeting`, `1. item`, `___`, `~~~`, `> [!warning]`, `| a | b |` and `| --- | --- |`, `https://x.y/z` and `www.example.com` renders all of them as plain text (no extra heading, task, tag, link, embed, field, code span, callout, table or autolink when the note is parsed), verifies **AC-16**, **AC-4**
- Line handling: a text value with `\r\n`, a U+2028 and a `\x0b` splits only on the normalized newlines and holds no control characters, verifies **AC-4**
- Frontmatter: a title `Q4: "Scope" #review - draft` and a title `yes` round trip through `yaml.safe_load`, verifies **AC-3**
- Duration: segments whose last start is not the largest end give the largest end; 30 s → `1m`, 3900 s → `1h 05m`, verifies **AC-13**
- Logs: a captured log shows `note_written` with `meeting_id` and no title text, verifies **AC-14**
- Auth/permission: not applicable (single user, local files).

## Build plan

Skateboard: milestone 1 gives you a real note you can open in Obsidian; milestone 2 makes it safe on hostile text, reruns and bad input.

**Milestone 1: a note in the vault**
1. `NoteDetails` (with its validators), `RenderedNote`, `RenderFailed`, `slugify_title`, `format_duration` with unit tests, satisfies **AC-1**, **AC-13**
2. `murmur/templates/` package with `note.md.j2`; `render_note_markdown`: summary checks in order and rendering from `model_dump()`, frontmatter via PyYAML, section loop with text, bullets, tasks and `None.`, transcript link, confidential callout; golden file test, satisfies **AC-3**, **AC-4**, **AC-5**, **AC-6**, **AC-7**, **AC-11**
3. `meetings_readme.md.j2`; `write_note` happy path: vault and inside vault checks, folder and README creation, hidden `.tmp` then `os.link` then unlink; `render_note` wires both; logs, satisfies **AC-8**, **AC-9**, **AC-12**, **AC-14**
4. `verify.md` manual steps: scratch vault then real vault in Obsidian (Dataview table and duration, task query, link, callout, hard link in the real folder, inline JavaScript setting); vault `.gitignore` and iCloud check (these last two are your vault housekeeping, not a code tick), satisfies **AC-15**

**Milestone 2: safe on hostile text, reruns and collisions**
5. `escape_model_text` and its use for every body string, with the injection test, satisfies **AC-16**, **AC-4**, **AC-5**
6. Collision suffixes `-2` … `-99` and `FileExistsError` retry, satisfies **AC-2**
7. Same `meeting_id` reuse with the skip rules and leftover `.tmp` cleanup, `note_reused` log, satisfies **AC-10**, **AC-14**
8. Docs: SDD §8.1 (flow style tags, `consent: null` in M1, `#meeting` tasks, `None.` sections, escaping, blank line before `---`, README text, `os.link` write), satisfies **AC-3**, **AC-5**, **AC-8**, **AC-16**

## Consequences

**Positive**:
- A new meeting type in M4 is one prompt file; the note follows it with no template change.
- Notes you edit are safe: Murmur never writes over an existing file, even in a race.
- Whatever is said in a meeting stays text: it can't add tags, links, embeds or Dataview code to your vault.
- Features 6 and 7 can call `render_note` without waiting on each other; spec 0004's adapter only maps `Meeting` to `NoteDetails`.

**Negative / tradeoffs**:
- `os.link` needs a filesystem with hard links. APFS has them; if the vault ever moves to a folder without them (some network or FAT drives), writing fails loudly with `OSError` instead of falling back.
- Changing a prompt's version makes older summaries fail to render (`prompt_version_mismatch`) until summarize runs again. Rare, since the two stages run minutes apart.
- `duration` reads a few seconds short when a recording ends in silence, and very short recordings all show `1m`.
- The duplicate check finds a note only by its date prefix and `meeting_id`: if you rename the note to another date or remove its `meeting_id` before the job records `note_path`, a rerun writes a second note. Spec 0004's `note_path` check covers every case after that.
- If summarize runs again after the note exists (a new title or content), the existing note is returned unchanged: "never overwrite" wins on purpose. To get the new version, delete or rename the old note first.
- A `)` inside `due` reads a little oddly (`(due: Thu (if possible))`); accepted.
- The reuse check reads the frontmatter of each same day note: cheap at a few meetings a day, slower if one day ever has hundreds.
- Escaped text shows backslashes in source view (`\#budget`, `\[`, `` \` ``), and a model that writes Markdown on purpose (for example bold) shows it literally.
- `consent: null` on every M1 note is honest but may look like a gap until M2.

**Neutral**:
- The renderer reads `transcript` only for its largest end time; it never copies text from it.
- Non Latin letters vanish from file names (`Straße` → `strae`, `会议记录` → `meeting`); the real title stays in the frontmatter.

## Follow-up

- [ ] Spec 0004 AC-11: add `RenderFailed` to the exceptions that give their own `reason` and `detail` (today it would be recorded as `unexpected`).
- [ ] Spec 0004 Follow-up "Feature 5 names its public render function": it is `render_note(summary, transcript, details, paths) -> Path`; the adapter loads `summary.json` and `transcript.json` from the folder and builds `NoteDetails` from `Meeting` (`meeting_date = recorded_at.date()`, `consent = None` until M2).
- [ ] Feature 6 (`murmur process`): build `NoteDetails` from its flags, with `consent=None`.
- [ ] M2: pass the stop dialog's consent answer as `consent`.
- [x] Vault: add `02-Areas/Meetings/*` and `!02-Areas/Meetings/README.md` to the vault `.gitignore` (manual, [verify.md](verify.md)). Done 2026-12-13 (vault `.gitignore:11`; the change is still uncommitted in the vault repo).
- [x] ⚠ unsourced: whether iCloud Desktop & Documents sync is on for this Mac (the folder `~/Library/Mobile Documents/com~apple~CloudDocs/Documents` exists, which suggests it). Confirm in [verify.md](verify.md). Resolved: off (Ashley, 2026-12-13; verify.md).
- [x] ⚠ unsourced: that Dataview reads `42m` and `1h 05m` as durations (from the cross check, not checked against Dataview's docs). AC-15 checks it in the real app. Resolved: Dataview 0.5.68 shows `42 minutes` (verify.md, `evidence/08-dataview-table-and-task.jpg`, 2026-12-13).
