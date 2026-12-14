# 0005. Rationale: render the vault note

Decision record for [index.md](index.md). `/develop` reads the index; this file holds the why.

## Context

Feature 4 leaves a validated `summary.json` in the meeting folder: a `content` dict (title plus one key per prompt section), the provider, model and `prompt_version`. Nothing yet turns it into something Ashley reads. The note is the product: PRD goal G2 is a note in the vault with zero manual steps, and SRS FR-OUT-01 to 05 say where it goes, what it holds and that no existing note is ever overwritten.

Several forces meet here. The vault has its own conventions (`MyVault/CLAUDE.md`: kebab-case file names, the basic note frontmatter, a `## Summary` in every note, `#tag` tasks the dashboard reads, a `README.md` with `type: folder-readme` in every folder). The note is a file both Murmur and Obsidian touch, and Ashley edits notes after they land, so a careless write can destroy her work (R6, FR-OUT-01). Meeting types grow in M4, each with its own sections (PRD §7, SDD §8). Text in the note comes from a language model, so it can hold anything: quotes and colons that break hand written YAML, `#words` that Obsidian turns into tags, newlines inside a bullet.

The build order is 5 → 6 → 7 (spec 0004), so `meeting.json` and the job runner do not exist yet. The renderer must get its meeting details some other way, and the writing stage in spec 0004 can run again after a crash (FR-JOB-02), which must not create a second note. Finally, the vault is a git repo with a GitHub remote, and client and confidential summaries will land in it.

## Options considered

### Option 1: One generic note template looping over the prompt's sections, frontmatter by PyYAML

`note.md.j2` receives the ready YAML frontmatter string and a list of `(heading, kind, value)` built from the prompt template's `sections`, and renders each by kind. PyYAML (`safe_dump`) writes the frontmatter.

**Pros**:
- One place lists a meeting type's sections: its prompt file. A new type needs no note template.
- YAML quoting is done by a real YAML writer, so any title round trips.
- Jinja2 and PyYAML are both already dependencies.

**Cons**:
- The note's look is the same for every type; a type that wants a special layout needs this design extended.
- Couples the note to the prompt file format (a section `kind` the renderer doesn't know is a bug to handle).

### Option 2: One full note template per meeting type, frontmatter in Jinja

`note-general.md.j2`, `note-client-call.md.j2` and so on, each writing its own frontmatter and headings.

**Pros**:
- Full control of each type's layout, easy to read as one file.

**Cons**:
- Two files per type to keep in step (prompt sections and note headings); a section added to the prompt and forgotten in the note silently disappears.
- Hand written YAML in Jinja breaks on titles with `:` or `"` unless every value is escaped by hand.

### Option 3: Build the Markdown in Python, no template

String building in `render.py`.

**Pros**:
- No template files; everything in one module, easy to step through in a debugger.

**Cons**:
- SDD §8.1 names `templates/note.md.j2`, and FR-OUT-02 asks for a Jinja2 template; changing the note's wording means editing code.
- Mixes layout with logic, which gets worse with each meeting type.

## Rationale

Option 1 fits the forces best. Meeting types grow in M4, and the prompt file already lists each type's sections with a heading and a kind (spec 0002), so letting the note follow that list removes a whole class of drift bug (basis: single source of truth). Writing the frontmatter with PyYAML instead of Jinja answers the model text problem directly: the YAML writer quotes whatever the model produced (basis: never build structured formats by string concatenation). Option 2 is what a designer who cares most about per type layout would pick, but nothing in the PRD asks for different layouts yet, and its cost (two files per type) is paid on every type. Option 3 contradicts SDD §8.1 and FR-OUT-02.

The write uses a hidden `.tmp` file plus `os.link` rather than the existing `atomic_write_text`, because `os.replace` overwrites. `os.link` creates the final name atomically and fails if it exists, which is exactly FR-OUT-01 plus R6 in one call (basis: POSIX `link` fails with `EEXIST`). The renderer takes a small `NoteDetails` input model so it does not depend on feature 7 (basis: coding standards R1, R13; spec 0004 already plans an adapter).

### Decision table

| Decision | Options considered | Why this one | Risk / tradeoff | Source |
|---|---|---|---|---|
| Renderer input | Summary + `NoteDetails` · meeting folder path · loose keyword args | No dependency on feature 7; one typed object; feature 6 and 7 each build it | One more model to keep in step with `Meeting` | Ashley, 2026-12-13 (Q1); R1, R13 |
| `consent` in M1 | `null` · always `true` · omit the field | Honest: nobody was asked until the M2 banner | Every M1 note shows an empty consent | Ashley, 2026-12-13 (Q2) |
| Duration source | last transcript segment end · audio file length · caller passes it | No new tool; `transcript.json` is always there | A few seconds short on trailing silence | Ashley, 2026-12-13 (Q3) |
| Action item format | checkbox + `#meeting` · plain checkbox · `#project/<client>` | Shows in task queries and can be filtered on the dashboard | Every meeting task carries a tag | Ashley, 2026-12-13 (Q4); vault `CLAUDE.md` task rule |
| Empty sections | heading + `None.` · leave out · empty heading | Same shape every time; a missing heading would look like a bug | Slightly longer notes | Ashley, 2026-12-13 (Q5) |
| Section layout | loop over prompt sections · one template per type · fixed General layout | One list of sections per type | Same look for all types | Ashley, 2026-12-13 (Q6) |
| How to check in Obsidian before feature 6 | `verify.md` python step · `murmur render` command · wait for feature 6 | No command to maintain; feature 6 is the real entry | Manual step only | Ashley, 2026-12-13 (Q7) |
| Meetings `README.md` body | short fixed text · empty sections · also edit `02-Areas/README.md` | Meets the vault rule; Murmur never edits a note Ashley wrote | Text is generic | Ashley, 2026-12-13 (Q8); vault `CLAUDE.md` |
| Notes in vault git and iCloud | ignore `Meetings/` in vault `.gitignore` (manual) · ignore confidential only · nothing | Client summaries stay off GitHub; Murmur stays out of the vault's git | Manual step can be forgotten | Ashley, 2026-12-13 (Q9) |
| Writing stage runs again after a crash | reuse note with same `meeting_id` · accept duplicate · overwrite own note | No duplicate and no overwrite | Reads same day frontmatter each run | Ashley, 2026-12-13 (Q10); spec 0004 AC-9 |
| Old `prompt_version` | fail clearly · best effort · keep old prompt versions | Nothing dropped silently (PRD success criterion 3) | Needs summarize to run again | Ashley, 2026-12-13 (Q11) |
| Non ASCII titles | ASCII fold, fall back to `meeting` · keep Unicode · fall back to meeting id | Safe on every filesystem, git and Drive | `会议记录` becomes `meeting` (title stays in frontmatter) | Ashley, 2026-12-13 (Q12) |
| Frontmatter writer | PyYAML `safe_dump` · hand written in Jinja | Correct quoting for any title | Key order must be set with `sort_keys=False` | Recommended by Claude; runner up: Jinja with a `tojson` filter |
| No overwrite write | hidden `.tmp` + `os.link` · `open(..., "x")` then write · `os.replace` | Atomic and never replaces | Needs hard links (APFS has them) | Recommended by Claude; runner up: `open("x")` (not atomic) |
| Code shape | pure `render_note_markdown` + edge `write_note` · one function | Pure part tested without a disk (R1) | Two public names | Recommended by Claude; R1 |
| Model text in the body | escape tags, HTML, backticks, wikilinks, embeds, comments and line start Markdown · escape `#` only · leave as is | Model text comes from what anyone said in the meeting; unescaped it can add tags, embeds or Dataview code (inline JavaScript if enabled) to the vault | Backslashes in source view; intended Markdown from the model shows literally | Cross check (Sonnet), applied by Ashley's pick 2026-12-13; vault `CLAUDE.md` asks that `#tags` not leak |
| Duration format | `42m` / `1h 05m` / `1m` minimum · `<1m` for short ones · minutes as a number | Matches SDD §8.1; one value type across notes | Very short recordings all read `1m` | Recommended by Claude, `1m` minimum from the cross check; SDD §8.1 |
| Duration value | largest segment end · last segment's end | Segments are sorted by start, not end | none | Cross check (Sonnet); `Transcript` validator in `transcribe.py` |
| Summary checks | translate errors to `RenderFailed`, render from `model_dump()` · use raw `content` | One trimmed title for file name and note; clear job failure reasons | More reasons to map in spec 0004 | Cross check (Sonnet); `summarize.describe_validation_errors` |
| Meetings folder location | must resolve inside the vault · trust config | A typo in `vault_meetings_subdir` can't write outside the vault | One more failure reason | Cross check (Sonnet); `PathsConfig` has no such check |
| Logging | ids and stage only · include file name | NFR-08; the file name holds model text | Harder to find a note from a log line (use `meeting.json`) | Recommended by Claude; NFR-08, spec 0004 AC-15 |
| Escape `\|` and bare-URL autolinks in model text (AC-16 steps 7 and 8) | leave them (tables and clickable links possible) · escape only `https?://` · escape every `\|`, the colon of any `scheme://` and the dot of a word-start `www.` | Model text comes from what anyone in the meeting said; a clickable link (including an `obsidian://` URI) or a table is structure the speaker controls. Escaping any scheme costs nothing and the escapes render as the original characters | A URL in the summary is no longer clickable; email autolinks are not covered; that Obsidian renders `https\://` and `www\.` as plain text is ⚠ unsourced until AC-15 checks it | Ashley, 2026-12-13, after the automated security review on the feature branch |

## References

**Project sources** (verifiable, in this repo or the vault):
- `docs/sdd.md` §8.1 Vault note (path, template, frontmatter example, atomic write)
- `docs/srs.md` FR-OUT-01 to FR-OUT-05, NFR-07, NFR-08
- `docs/prd.md` §7 Note content, §9 success criterion 3
- `docs/coding-standards.md` R1, R4, R6, R7, R8, R13
- Spec 0002 (`Summary`, prompt template sections and kinds, `load_prompt_template`, `build_content_model`)
- Spec 0004 (writing stage, AC-9 skip rule, AC-11 error mapping, AC-15 log keys, `default_stages` adapter)
- `backend/src/murmur/summarize.py` `Summary`, `MeetingDetails`, `atomic_write_text`; `backend/src/murmur/prompts/general.md`
- `MyVault/CLAUDE.md` (Writing notes rules), `MyVault/+/Templates/basic-note-template.md`, `MyVault/02-Areas/README.md` (folder-readme frontmatter)

**Practices & standards**:
- Single source of truth (section list lives in the prompt file only)
- Never build structured formats (YAML) by string concatenation
- Atomic create without overwrite: write a temporary file, then `link(2)`, which fails with `EEXIST`
- Functional core, imperative shell (pure render, I/O at the edge)
