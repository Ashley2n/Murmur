# 0006. `murmur process` end to end

**Date**: 2026-12-13
**Status**: Proposed

## Summary

This feature adds one command, `murmur process <file>`, that turns a recording into a vault note in one go: it transcribes on the Mac, summarizes with the configured provider, and writes the note. It reuses spec 0004's meeting id rule and folder layout (`data_root/meetings/<meeting_id>/`), so the note's transcript link points where feature 7 will keep transcripts. It stays thin on purpose: no `meeting.json`, no duplicate check, no lock and no jobs, because feature 7 moves this command onto the shared ingest and job runner (spec 0004 AC-17). `--confidential` refuses to run until feature 16 exists.

## Requirements

**User stories**:
- As Ashley, I want to run one command on a test recording and get a note in `02-Areas/Meetings/`, so that M1 works end to end before the background service exists.
- As Ashley, I want a failure to tell me which stage broke and keep what was already made, so that the transcript is kept for me to look at when only the summary fails (rerunning transcribes again; resume is feature 7).

**Acceptance criteria** (the contract):
- **AC-1** (FR-ING-07, happy path): `murmur process <path> [--type TYPE] [--client NAME]` with a valid config transcribes the file, summarizes it and renders the note. It prints `Transcribing…`, `Summarizing…` and `Writing the note…` (each ending in the single character `…`, U+2026) to stderr as each stage starts, prints only the note's absolute path to stdout, and returns 0. `--type` defaults to `general`; `--client` defaults to none.
- **AC-2** (spec 0004 AC-2): `meeting.new_meeting_id(recorded_at, token=...)` returns `f"{recorded_at:%Y-%m-%d_%H%M}_{token()}"`. The default `token` is `lambda: secrets.token_hex(2)` (4 lowercase hex characters). A naive `recorded_at` (no timezone) raises `ValueError`. `process` uses `recorded_at = datetime.fromtimestamp(path.stat().st_mtime).astimezone()` (the file's modified time, local and timezone aware).
- **AC-3** (meeting folder): The folder is `settings.paths.data_root / "meetings" / meeting_id`. `meetings/` is created if missing (`parents=True, exist_ok=True`); the meeting folder itself is created with `exist_ok=False`. If it already exists, a new token is drawn, at most 10 tries in all, then `FileExistsError` (spec 0004 AC-2). After a successful run the folder holds exactly `transcript.json`, `transcript.md` and `summary.json`. There is no `meeting.json` and no copy of the audio. The input file is never moved, changed or deleted.
- **AC-4** (inputs to the stages): Summarize gets `MeetingDetails(meeting_type, client, meeting_date=recorded_at.date())`, a provider from `build_provider(settings, confidential=False)`, and `created_at = now()` (timezone aware, injectable). Render gets `NoteDetails(meeting_id, meeting_date=recorded_at.date(), meeting_type, client, confidential=False, consent=None, meeting_folder)` and `settings.paths`. The note's frontmatter therefore shows `confidential: false`, `consent: null`, and its transcript link points at `<meeting_folder>/transcript.md` (spec 0005 AC-3, AC-6).
- **AC-5** (checks before any work): In this order, each fails with a one line message on stderr and returns 2, with no folder made, no provider built and no transcription started: (1) `--confidential` (AC-8); (2) the path is not an existing file: `No such file: <path>`; (3) an unknown `--type`: `load_prompt_template` raises `SummarizationFailed("unknown_meeting_type")`, and its detail (which lists the available types) is printed; (4) the config cannot be loaded (`OSError`, `tomllib.TOMLDecodeError` or pydantic `ValidationError` from `load_settings`): `Could not load the config: <ErrorClass>: <message>`. A `--client` that is blank after `strip()` counts as no client; one whose stripped value still holds a line break (`\n` or `\r`, so the check runs after `strip()`) fails here with `--client must be one line` and returns 2; any other value is used stripped. A client not in `settings.clients` is accepted, with `Note: client <name> is not in config.toml clients.` on stderr. Detail text printed by any check or failure is its first line only.
- **AC-6** (fail fast on the provider): The provider is built after the AC-5 checks and **before** the meeting folder is made and before transcription. It is labelled `summarizing` on purpose, because that is the stage that needs it. A `ProviderError` (for example `api_key_missing` or `provider_disabled`) prints `Failed at summarizing: <reason>` and the detail's first line on the next line; any other exception from `build_provider` (for example `keyring.errors.KeyringError` from a locked Keychain) prints `Failed at summarizing: <ErrorClass>` with no detail. Either returns 1 and leaves no meeting folder. If making the meeting folder fails (`FileExistsError` after 10 tries, or any `OSError`), it prints `Could not create the meeting folder: <ErrorClass>` and returns 1. If the recording can't be read for its modified time after passing the AC-5 check (for example it was deleted in between), it prints `Could not read the recording: <ErrorClass>` and returns 1, with no provider built and nothing on disk. If saving `raw_response.txt` fails, the `invalid_json` failure is still reported, followed by `Could not save raw_response.txt: <ErrorClass>` (added after the code review, 2026-12-14).
- **AC-7** (a stage fails): The stages are: **transcribing** = `transcribe_audio_file(path, settings.transcription)` then `write_transcript_files(transcript, folder)`; **summarizing** = `summarize_transcript(...)` then `write_summary_file(summary, folder)`; **writing** = `render_note(...)`. `TranscriptionFailed` → `Failed at transcribing: <reason>`; `SummarizationFailed` → `Failed at summarizing: <reason>`; `RenderFailed` → `Failed at writing: <reason>`; an `OSError` while a stage reads or writes files → `Failed at <stage>: <ErrorClass>`; any other `Exception` in a stage (for example a pydantic `ValidationError`, or the `RuntimeError` that `transcribe_audio_file` re raises) → `Failed at <stage>: <ErrorClass>`. For the three murmur errors the next line is the first line of `.detail`; for `OSError` it is the first line of `str(error)`; for any other exception no detail is printed, because a pydantic message can echo input values such as transcript text (NFR-08). Then `Meeting folder: <meeting_folder>`, and it returns 1. The folder and every file already written stay (`transcript.*` survive a summary failure). On `SummarizationFailed("invalid_json")` with `raw_replies`, `write_raw_response` saves `raw_response.txt` in the folder before the message is printed. Stage names are spec 0004's `Stage` values (`transcribing`, `summarizing`, `writing`). Ctrl+C: `main` catches `KeyboardInterrupt`, prints `Interrupted.` (plus `Meeting folder: <path>` if one was made) and returns 130. Every file write is already atomic (`.tmp` then rename), so it leaves no partial file.
- **AC-8** (ADR-009, `--confidential`): `--confidential` is checked first, before the config is read. It prints `--confidential is not available yet (feature 16); nothing was processed.` to stderr and returns 2. A unit test proves `build_provider` and the transcriber are never called and no folder exists afterwards. As a second guard, `process_file` takes a required `confidential: bool` and raises `ProcessFailed(stage=None, reason="confidential_refused")` before any work when it is `True`; a unit test calls it directly with `True` and proves no provider is built and no folder is made.
- **AC-9** (NFR-08, logging): `process` calls `logging.basicConfig(level=logging.WARNING)` once (stderr). `set-key` is unchanged. `process` adds no log events of its own; the stage loggers already keep transcript text, summary text and secrets out of their records. Nothing on stdout or stderr from `process` holds transcript or summary text (only the note path, stage names, reasons and details, which spec 0001, 0002 and 0005 keep free of meeting text).
- **AC-10** (reruns, accepted for M1): Running `murmur process` twice on the same file makes two meeting folders with different `meeting_id`s and two notes. This is documented, not prevented; feature 7's sha256 index adds the duplicate check (spec 0004 AC-5).
- **AC-11** (Done when, manual): A real test recording (ADR-018: test recordings only, no client meetings) run with the real config produces a note in `02-Areas/Meetings/` that opens cleanly in Obsidian, and its transcript link opens `transcript.md` in the meeting folder. The run redirects stdout (`> out.txt`), and `out.txt` holds exactly one line, the note path (no mlx-whisper or download output leaked to stdout). `/develop` adds this as a `verify.md` step.

## Decision

**Chosen option**: Option 1: a thin `process_file` orchestrator in a new `murmur/process.py`, plus `new_meeting_id` in a new `murmur/meeting.py`, using spec 0004's folder layout and id rule now.

`murmur process` chains the three existing public stage functions into `data_root/meetings/<meeting_id>/`, with every check before work and a clear stage failure message, and builds nothing of feature 7 beyond the id function.

**Implementation skills**: `pydantic` (`pydantic/skills`, `.agents/skills/pydantic/`) for building `MeetingDetails` and `NoteDetails` · `pytest-coverage` (`github/awesome-copilot`, `.agents/skills/pytest-coverage/`)

## Rationale

Reasoning, options and the decision table: see [rationale.md](rationale.md).

## Feature design

**Data model sketch**: no stored model is new. Feature 6 only builds existing input models.

| Model | Where | Built from |
|---|---|---|
| `MeetingDetails` (spec 0002, existing) | `summarize.py` | `--type`, `--client`, `recorded_at.date()` |
| `NoteDetails` (spec 0005, existing) | `render.py` | `meeting_id`, `recorded_at.date()`, `--type`, `--client`, `confidential=False`, `consent=None`, `meeting_folder` |
| `ProcessFailed` (new exception) | `process.py` | `stage: Stage \| None`, `reason: str`, `detail: str`, `meeting_folder: Path \| None` |

Files on disk per run: `data_root/meetings/<meeting_id>/` with `transcript.json`, `transcript.md`, `summary.json` (plus `raw_response.txt` only after an `invalid_json` failure). No `meeting.json`, no `audio.<ext>`, no `index.json`.

**State transitions**: none stored. One run walks: checks → provider built → folder made → transcribing → summarizing → writing → done; any stage can end in failed (exit 1). Nothing resumes; you run the command again (AC-10).

**API surface** (Python functions and one CLI command):

| Name | Kind | Key inputs | Key outputs | Auth | Key errors |
|---|---|---|---|---|---|
| `murmur process <path> [--type TYPE] [--client NAME] [--confidential]` | CLI subcommand in `cli.py` | path, `--type` (default `general`), `--client` (optional), `--confidential` flag | stdout: note path; exit 0 | local user | exit 2: AC-5, AC-8 checks; exit 1: `ProcessFailed` (AC-6, AC-7) |
| `meeting.new_meeting_id(recorded_at, token=...) -> str` | pure | aware `datetime`, `Callable[[], str]` | `YYYY-MM-DD_HHMM_xxxx` | none | `ValueError` on a naive datetime |
| `process.process_file(audio_path, *, meeting_type, client, confidential, settings, transcribe=transcribe_audio_file, make_provider=build_provider, now=lambda: datetime.now().astimezone(), token=lambda: secrets.token_hex(2), progress=lambda line: print(line, file=sys.stderr)) -> Path` | orchestrator (edge: disk, Whisper, network) | path, validated type, client or `None`, `confidential: bool` (required, must be `False`), `Settings`; injectable stage seams for tests | note `Path` | local process | `ProcessFailed` (stage, reason, detail, folder) |
| `process.create_meeting_folder(meetings_root, recorded_at, token) -> tuple[str, Path]` | edge (disk) | root, aware `datetime`, token function | `(meeting_id, folder)` | local process | `FileExistsError` after 10 tries |

`cli.py` owns argument parsing, the AC-5 and AC-8 checks, `basicConfig`, mapping `ProcessFailed` to messages and exit codes, Ctrl+C, and printing. Its signature becomes `main(argv=None, getpass=getpass.getpass, process=None)`: when `process` is `None`, the `process` branch imports `murmur.process.process_file` there and then (a lazy import, so `set-key` and the `--confidential` refusal never load mlx-whisper); tests pass a fake. The `process` branch sits before the closing `AssertionError`. `process_file` owns the order of work and the stage seams, and sets `ProcessFailed.meeting_folder` once the folder exists (`None` before). The prompt template is loaded three times (the AC-5 check, `summarize_transcript`, `render_note`); that is cheap and keeps each stage self contained.

**Value sourcing**:

| Action | Value | Source |
|---|---|---|
| process | `recorded_at` | input file `st_mtime` → `datetime.fromtimestamp(...).astimezone()` (spec 0004 AC-2) |
| process | `meeting_id` | `new_meeting_id(recorded_at, token)`; token `secrets.token_hex(2)`, injectable |
| process | meeting folder | `settings.paths.data_root / "meetings" / meeting_id` (spec 0004 AC-1) |
| process | `meeting_type` | `--type`, default `general` (FR-ING-05) |
| process | `client` | `--client`, stripped, blank → `None` |
| process | `meeting_date` (both models) | `recorded_at.date()` (spec 0004 summarize stage row); one `recorded_at` feeds the id and both models, so `NoteDetails`' date check always holds |
| process | provider | `build_provider(settings, confidential=False)` (spec 0002) |
| process | transcription settings | `settings.transcription` (spec 0001) |
| process | known clients for the warning | `settings.clients` (`config.py`) |
| process | `Summary.created_at` | `now()`, default `datetime.now().astimezone()`, injectable (spec 0002 AC-12: aware) |
| process | `confidential`, `consent` | constants `False` and `None` (spec 0005 Follow-up; `--confidential` never reaches here) |
| process | note path | return value of `render_note` (spec 0005) |
| process | README date | `render_note`'s default `today` |
| failure message | stage, reason, detail | `ProcessFailed` from the caught error's `.reason` and `.detail`; `OSError` uses its class name as reason and `str(error)` as detail |

**Key invariants**:
- Nothing is created on disk and no provider is built until every AC-5 check passes.
- No network call happens when `--confidential` is given (ADR-009).
- The input file is never moved or changed.
- Every file in the meeting folder is written atomically by the existing writers (R6).
- No output line holds transcript or summary text (NFR-08).

**Security model**: Local user, local process. The only cloud call is the existing summarize call through `build_provider` (OpenRouter key from the Keychain, NFR-05). `confidential` is hard coded `False` and `--confidential` stops before any work, so a confidential meeting can't reach a cloud provider through this command (ADR-009). Meeting folders sit under `data_root`, which `config.py` already keeps out of cloud synced folders.

**Configuration required**: none new. Uses `paths.data_root`, `paths.vault`, `paths.vault_meetings_subdir`, `[transcription]` and `[providers]`.

**Critical test scenarios** (fakes for Whisper and the provider; `tmp_path` config through `MURMUR_CONFIG`):
- Happy path: `main(["process", file])` with a fake transcriber and provider writes the three files into `meetings/<id>/`, a note in the vault whose frontmatter has `meeting_id`, `consent: null`, `confidential: false` and a transcript link into that folder; stdout is just the note path; exit 0, verifies **AC-1**, **AC-3**, **AC-4**
- Meeting id: fixed aware datetime plus fixed token gives `2026-10-12_1430_a1b2`; naive raises; collision draws a new token; 10 collisions raise, verifies **AC-2**, **AC-3**
- Checks: missing file, unknown type, broken config each exit 2 with no `meetings/` folder and no fake called, verifies **AC-5**
- Confidential: `--confidential` exits 2 before the config loads; `build_provider` and transcriber spies never called, verifies **AC-8**
- Provider missing key: exit 1, `Failed at summarizing: api_key_missing`, no meeting folder, transcriber never called, verifies **AC-6**
- Summary fails with `invalid_json`: exit 1, `transcript.*` and `raw_response.txt` kept, no note, verifies **AC-7**
- Transcription and render failures map to their stage names, verifies **AC-7**
- Output hygiene: captured stdout, stderr and logs hold no transcript or summary text from the fixtures, including when a stage raises a pydantic `ValidationError` built from that text, verifies **AC-7**, **AC-9**
- Locked Keychain and an unknown `RuntimeError` from the transcriber map to `Failed at <stage>: <ErrorClass>` with no detail; folder creation failure prints its message, verifies **AC-6**, **AC-7**
- `process_file(confidential=True)` refuses before any work; Ctrl+C returns 130, verifies **AC-7**, **AC-8**
- Client rules: blank → none, a line break → exit 2, unknown name → stderr note, verifies **AC-5**
- Rerun: two runs on one file give two ids and two notes, verifies **AC-10**
- Real recording in Obsidian (manual, `verify.md`), verifies **AC-11**

## Build plan

Skateboard: task 2 already gives you a working command on fakes; task 3 hardens it; task 4 is the real run.

1. `meeting.py` with `new_meeting_id` and its tests, satisfies **AC-2**
2. `process.py` (`ProcessFailed`, `create_meeting_folder`, `process_file` happy path) and the `process` subcommand in `cli.py` with progress lines, stdout path and `basicConfig`, satisfies **AC-1**, **AC-3**, **AC-4**, **AC-9**
3. Checks before work, `--confidential` in the CLI and in `process_file`, provider fail fast, folder creation failure, stage failure mapping (catch all with no detail, `raw_response.txt`), Ctrl+C, client rules, rerun test, satisfies **AC-5**, **AC-6**, **AC-7**, **AC-8**, **AC-10**
4. `verify.md` step for a real test recording; run it at the Mac, satisfies **AC-11**

## Consequences

**Positive**:
- M1 runs end to end from one command, the scope's Done when for feature 6.
- Notes made now link to transcripts where feature 7 keeps them, so the links keep working after feature 7.
- `new_meeting_id` is written once and reused by spec 0004's `ingest_file`.
- A missing key fails in a second, not after a long transcription.

**Negative / tradeoffs**:
- Every folder made by feature 6 has no `meeting.json`. Spec 0004 AC-7 recovery leaves such folders alone and logs `meeting_folder_unreadable` at WARNING on every `JobRunner.start()`. Until you delete them, each start logs one warning per folder.
- These folders can't be reprocessed or resumed: they hold no audio and no job state.
- Running the same file twice gives two notes (AC-10); you delete the extra one by hand until feature 7.
- `recorded_at` comes from the file's modified time, so a copied, downloaded or AirDropped recording gets the copy's date in its id and note, not the meeting's. Accepted for M1; feature 7 uses the same rule (spec 0004 AC-2), so a fix belongs in both.
- `process.py`'s orchestration is replaced in feature 7 (spec 0004 AC-17), so its tests are partly temporary.

**Neutral**:
- Exit code 2 now means "nothing was done" and 1 means "a stage failed"; spec 0004 AC-17 keeps 0 and 1 and should keep 2 for the same checks.

## Follow-up

- [ ] Spec 0004 AC-17: keep feature 6's exit 2 checks (AC-5, AC-8), the progress lines on stderr and the provider fail fast, or decide to drop them, when `murmur process` moves onto `ingest_file` + `run_job`.
- [ ] Spec 0004: `meeting.py` already exists with `new_meeting_id` when feature 7 starts; build the rest of it around that function.
- [ ] Spec 0004 recovery: decide whether to clean up or quietly skip feature 6's folders without `meeting.json`, or leave the warning (see Negative). ⚠ Not decided; raise it when feature 7 is built.
