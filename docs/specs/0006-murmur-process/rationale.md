# 0006. `murmur process` end to end: rationale

## Context

M1 needs one way to turn a recording into a vault note before the background service exists (scope feature 6, FR-ING-07). The three stages are built and have public functions: `transcribe.transcribe_audio_file` (spec 0001), `summarize.summarize_transcript` (spec 0002) and `render.render_note` (spec 0005). None of them writes files on its own except `render_note`; each has a separate writer (`write_transcript_files`, `write_summary_file`).

`render_note` needs a `NoteDetails` with a `meeting_id` in the form `YYYY-MM-DD_HHMM_xxxx` and an absolute `meeting_folder`, and the note links to `<meeting_folder>/transcript.md`. So the command must decide where a meeting's files live and how its id is made. Spec 0004 (feature 7, built later) already defines both (AC-1, AC-2), plus `meeting.json`, a sha256 index, locks and a job runner, and its AC-17 later moves `murmur process` onto that shared pipeline so the CLI and the inbox make identical notes.

The forces: keep feature 6 thin so feature 7 doesn't throw work away; make notes written now still valid after feature 7; never let a confidential meeting reach a cloud provider (ADR-009); keep transcript text out of output and logs (NFR-08); and don't waste a long on device transcription when a later stage fails.

## Options considered

### Option 1: Thin orchestrator on spec 0004's layout and id rule

Add `meeting.new_meeting_id` exactly as spec 0004 AC-2 specifies, make `data_root/meetings/<meeting_id>/`, write the stage outputs there, render the note. No `meeting.json`, audio copy, index, lock or jobs.

**Pros**:
- Notes link to the folder feature 7 keeps; nothing to migrate.
- `new_meeting_id` is reused unchanged by feature 7.
- Small: one new module plus one function.

**Cons**:
- Folders without `meeting.json` cause a recovery warning in feature 7 (spec 0004 AC-7).
- No resume or dedupe until feature 7.

### Option 2: Output next to the input file

Write `<file>.murmur/` beside the recording.

**Pros**:
- Simplest; no `data_root` involvement.

**Cons**:
- Feature 7 never uses that folder, so every note made now points at a path outside Murmur's data; links break if you move or delete the recording.
- Writes into wherever you ran it from, perhaps a synced folder (the reason `data_root` rejects synced paths).

### Option 3: Temporary folder

Work in a temp directory and keep only the note.

**Pros**:
- No leftovers.

**Cons**:
- The transcript link breaks as soon as the temp folder is cleaned, which breaks FR-OUT-04.

### Option 4: Build spec 0004's `ingest_file` and `run_job` now

**Pros**:
- FR-ING-07's "identical note" holds by construction straight away.

**Cons**:
- That is feature 7; the scope orders features 5 and 6 before it (Ashley, spec 0004 Q2), and feature 6's Done when only needs the chain.

## Rationale

Option 1 is the only one where a note written today keeps a working transcript link after feature 7 and nothing is thrown away except the small orchestrator that spec 0004 AC-17 replaces on purpose. Options 2 and 3 break FR-OUT-04's link in ordinary use. Option 4 merges two features and skips the Skateboard step the scope chose.

Within Option 1 the smaller calls follow the same forces. The provider is built before transcription because `build_provider` is cheap and its common failures (no key, disabled provider) are configuration mistakes; finding one after ten minutes of Whisper wastes the run. Files already written stay on failure because the transcript is the expensive part. Exit 2 is kept for "nothing was done" (argparse's own code for usage errors), 1 for "a stage failed", so a script can tell them apart.

### Decision table

| Decision | Options considered | Why this one | Risk / tradeoff | Source |
|---|---|---|---|---|
| Where files go and how the id is made | spec 0004 layout and id now · next to input · temp folder · full ingest now | Links stay valid after feature 7; id function reused | Folders without `meeting.json` warn in feature 7 recovery | Ashley, 2026-12-13 (Q1, option A); spec 0004 AC-1, AC-2 |
| Folder without `meeting.json` in feature 7 | checked spec 0004 AC-7 | Recovery leaves it alone and logs `meeting_folder_unreadable`; no crash, no deletion | One warning per folder per start | spec 0004 AC-7 |
| Copy the audio | no · yes as `audio.<ext>` | Thin; feature 7's ingest copies | Folders can't be reprocessed | Ashley, 2026-12-13 (Q2) |
| Same file twice | allow and document · refuse | No early index | Two notes until feature 7 | Ashley, 2026-12-13 (Q3); spec 0004 AC-5 later |
| Stage failure | keep folder, print, exit 1 · delete folder · traceback | Transcript survives a summary failure; wording matches spec 0004 AC-17 | Leftover folders to clean by hand | Ashley, 2026-12-13 (Q4) |
| Progress output | one line per stage on stderr · path only · progress bar | Long Whisper runs don't look hung; stdout stays scriptable | Slightly more than spec 0004 AC-17 says | Ashley, 2026-12-13 (Q5) |
| Logging | `basicConfig(WARNING)` · none · log file now | One line, swapped for `configure_logging` in feature 7 | No log file for CLI runs in M1 | Ashley, 2026-12-13 (Q6) |
| `--confidential` | exit 2 before any work · hide the flag | Says why; FR-ING-07 names the flag; ADR-009 test | none | Ashley, 2026-12-13 (Q7); ADR-009 |
| References | sources only · none | Every decision has a source | none | Ashley, 2026-12-13 (Q8) |
| Build the provider first | before transcription · at the summarize stage | Missing key fails in a second | A provider is built even if transcription would fail | Recommended by Claude; runner up: at the summarize stage |
| Order of checks | confidential, file, type, config | Confidential first so no config or key is read; cheap checks first | none | Recommended by Claude; ADR-009, `build_provider` comment (R3) |
| Code shape | `process_file` in `process.py`, CLI maps errors · all in `cli.py` | The orchestrator is testable without argparse and is the piece feature 7 replaces | One more module | Recommended by Claude; runner up: all in `cli.py` |
| Failure text | reason line, detail line, folder line · reason only | Detail names the real cause (HTTP status, ffmpeg); details are already free of meeting text | Two extra lines | Recommended by Claude; `ProviderError`, `SummarizationFailed`, `RenderFailed` docstrings (NFR-08) |
| Blank `--client` | treat as none · reject | A stray `--client ""` shouldn't put an empty client in the note | none | Recommended by Claude |
| Errors outside the known types | catch all per stage, class name only · let them crash · print `str(error)` | No traceback, and no pydantic message that could echo transcript text | Less detail for rare errors (rerun with a debugger) | Cross check (Sonnet), applied by Ashley 2026-12-13; NFR-08 |
| Which stage owns each writer | writer belongs to the stage that made its data | An `OSError` always has a stage name | none | Cross check (Sonnet), applied by Ashley 2026-12-13 |
| Test seam and mlx import | `main(..., process=None)` with lazy import · monkeypatch · top level import | Tests inject a fake; `set-key` never loads mlx | One more `main` parameter | Cross check (Sonnet), applied by Ashley 2026-12-13 |
| `--client` rules | accept any one line name, note if not in `clients` · reject unknown · no check | Matches FR-ING-05 free text; catches a typo without blocking | A typo still reaches the note | Cross check (Sonnet), applied by Ashley 2026-12-13; `Settings.clients` |
| Confidential guard depth | CLI and `process_file` · CLI only | Two layers on a privacy rule (ADR-009) | One more parameter | Cross check (Sonnet), applied by Ashley 2026-12-13; ADR-009 |
| Ctrl+C | catch, print folder, exit 130 · traceback | Clean message; 130 is the shell's code for SIGINT | none | Cross check (Sonnet), applied by Ashley 2026-12-13 |
| Meeting date for copied files | `st_mtime`, accepted · `--date` option | Same rule as feature 7; no new flag | Wrong date on copied files | Cross check (Sonnet), applied by Ashley 2026-12-13; spec 0004 AC-2 |
| `created_at` clock | `now()` injectable in `process_file` | Spec 0002: the stage never reads the clock, the caller passes it | none | spec 0002 AC-12 and value sourcing table |

## References

**Project sources** (verifiable, in this repo):
- `docs/srs.md` FR-ING-07, FR-ING-05, FR-OUT-04, NFR-05, NFR-08
- `docs/adr.md` ADR-009 (confidential never to cloud), ADR-015 (Skateboard), ADR-018 (test recordings only)
- spec 0001 (`transcribe_audio_file`, `write_transcript_files`), spec 0002 (`summarize_transcript`, `write_summary_file`, `write_raw_response`, `build_provider`), spec 0004 AC-1, AC-2, AC-5, AC-7, AC-17, spec 0005 (`NoteDetails`, `render_note`, Follow-up)
- `docs/scope/scope.md` feature 6

**Practices & standards**:
- Fail fast: validate inputs and cheap preconditions before expensive work
- Exit code 2 for usage errors (argparse convention)
- Keep stdout for the result and stderr for progress, so the command composes in scripts
