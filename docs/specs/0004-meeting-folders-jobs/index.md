# 0004. Meeting folders, the job queue and JSON lines logs

**Date**: 2026-12-13
**Status**: Proposed

## Summary

Every recording that arrives gets its own folder `meetings/<meeting_id>/` with a `meeting.json` that says where the meeting is in its life (queued, transcribing, summarizing, writing, done, failed or waiting for a provider). One worker thread runs the meetings one at a time in arrival order, and after a crash or restart it picks each unfinished meeting up again at the first stage whose output is missing. The same file is never processed twice (SHA-256 dedupe, duplicates go to `~/Murmur-Data/duplicates/`), a meeting is confidential if either its inbox or its sidecar says so, and every log line is one JSON object that can never hold transcript text. The work lives in three small modules: `meeting.py`, `jobs.py` and `log_setup.py`.

## Requirements

**User stories**:
- As Ashley, I want every recording to end up in exactly one meeting folder and never vanish, so that a crash, a restart or a full disk never costs me a meeting.
- As Ashley, I want the same recording dropped twice to be processed once, so that I don't get two notes and pay for two summaries.
- As Ashley, I want a meeting that crashed halfway to carry on where it stopped, so that a 40 minute transcription is never repeated just because the summary step died.
- As Ashley, I want anything in `inbox/confidential/` or marked 🔒 to stay confidential all the way through, so that it can never reach a cloud provider (ADR-009).
- As Ashley, I want a notification when a meeting is done, failed or waiting, so that I don't have to watch the logs.

**Acceptance criteria**:
- **AC-1** (FR-ING-04): `ingest_file(source, inbox_kind=..., sidecar_confidential=None, meeting_type="general", client=None, move=True, ...)` creates exactly one folder `paths.data_root / "meetings" / <meeting_id>` holding `audio.<ext>` (the source suffix lowercased, so `TALK.M4A` becomes `audio.m4a`) with the same bytes as the source, plus `meeting.json` with `status: "queued"`. Afterwards the source is gone from the inbox. The move is `os.rename` when source and target are on the same volume; on `OSError` with `errno.EXDEV` (different volumes, for example the Drive inbox) it copies with `shutil.copy2` to `audio.<ext>.tmp` in the meeting folder, checks the copy's size equals the source's (else deletes the `.tmp` and raises `OSError`), renames it to `audio.<ext>`, then deletes the source. With `move=False` it always copies the same way and never deletes the source. If deleting the source fails, the meeting still goes ahead, and `source_not_removed` is logged at WARNING with the exception class name. Video files are stored as they are (`audio.mp4`): `transcribe_audio_file` decodes them with ffmpeg itself, so there is no extraction step (spec 0001, SDD §4.2, FR-ING-02).
- **AC-2**: `meeting_id` is `YYYY-MM-DD_HHMM_xxxx`: the source file's `st_mtime` converted to local time (`datetime.fromtimestamp(st_mtime).astimezone()`), then 4 lowercase hex characters from `secrets.token_hex(2)` (injectable). If that folder already exists, a new token is drawn (at most 10 tries, then `FileExistsError`). `recorded_at` in `meeting.json` is that same local, timezone aware time, and it is what feature 4's `MeetingDetails.meeting_date` uses (`recorded_at.date()`).
- **AC-3** (FR-ING-05): A file with no sidecar gets `meeting_type: "general"`, `client: null`, `title: null`, one track (`audio_file: "audio.<ext>"`) and `confidential` from AC-4. `meeting_type` and `client` are written once, in the first `meeting.json` (`ingesting`), from `ingest_file`'s parameters. In M1 loose files never have a sidecar (folder handoffs arrive with feature 11), so `sidecar_confidential` is always `None` from the watcher.
- **AC-4** (ADR-009, R3, SDD §4.2): `resolve_confidential(inbox_kind, sidecar_confidential)` returns `True` when `inbox_kind == "confidential"` **or** `sidecar_confidential is True`, and `False` otherwise. A unit test covers every combination: the three inbox kinds plus `None` (the CLI), times `True`, `False` and `None` for the sidecar. `ingest_file` is the only place that sets `Meeting.confidential`; no code path changes it afterwards, and the summarize stage passes `meeting.confidential` to `build_provider` unchanged. A second test runs a whole job for a meeting ingested from the confidential inbox with a fake summarize stage that records the meeting it was given, and asserts `confidential` was `True`.
- **AC-5** (FR-ING-06): `ingest_file` first hashes the source with `hashlib.file_digest(f, "sha256")`, **before** taking the lock (a long video hash never blocks the other process), then takes the lock (AC-6) and looks the hash up in `meetings/index.json`. If it is there and that meeting's status is anything but `failed`, no meeting folder is made: with `move=True` the source moves to `paths.data_root / "duplicates" / f"{YYYYMMDD-HHMMSS}_{original name}"` (pickup time, local), using the same rename or copy rule as AC-1; if that name exists, `_2`, `_3`, … is added before the suffix (checked under the lock, because `os.rename` would overwrite silently), and the stem is shortened so the name fits 255 bytes. `duplicate` is logged at INFO with `duplicate_of: <meeting_id>`, `file`, `inbox_kind`. With `move=False` (the CLI) nothing is copied and the result is `Duplicate(of=<meeting_id>)`. If the indexed meeting is `failed`, the file is ingested as a new meeting and the index entry points to the new id; the old failed folder is left as it is (this is how you retry a failed meeting by hand: drop the file again). `duplicates/` is created on first use and lives outside every synced folder.
- **AC-6**: `meetings/index.json` is a `MeetingIndex` (`version: 1`, `by_sha256: dict[str, str]`) written atomically (`.tmp` then `os.replace`, R6). Every ingest holds an exclusive `fcntl.flock` on `meetings/.lock` from the index lookup to the end of the ingest (including the move and any rollback), so `murmur watch` and `murmur process` running at the same time can't both create a meeting for one file or lose an index entry. Every lock is taken on a freshly opened file descriptor, never one shared between threads. `meeting.json` is the source of truth: recovery (AC-7) rebuilds `index.json` from every `meetings/*/meeting.json` whose status is not `ingesting` (for two meetings with one hash, the newest `created_at` wins).
- **AC-7** (never lose a meeting): `ingest_file` runs in this order: (1) write `meeting.json` with `status: "ingesting"` and `source_path`; (2) put the audio in place per AC-1; (3) set `status: "queued"` and add the hash to the index. If any step raises, `ingest_file` cleans up before re-raising: if `audio.<ext>` is not in place yet, it deletes the new folder (the source is untouched); if it is, it finishes step 3 (deleting the source if `move=True`). So a failed ingest that the watcher retries 60 seconds later never finds a half made meeting. Recovery runs in `JobRunner.start()` while holding `meetings/.lock`, so it never sees an ingest that another process is still running. It handles every folder under `meetings/`: stray `*.tmp` files are deleted; `ingesting` with `audio.<ext>` present → delete the source only if it still exists, `source` is `inbox` and its SHA-256 matches the meeting's, then finish step 3; `ingesting` with no `audio.<ext>` → delete the folder (the source is still where it was, so the watcher or the user offers it again) and log `ingest_rolled_back`; a folder with no readable `meeting.json` → left alone and logged once as `meeting_folder_unreadable` at WARNING. A test simulates a crash after each of the three steps, and a raise inside each step, and checks that afterwards exactly one meeting exists for the file and the source is either in the inbox or in that meeting, never in both and never in neither.
- **AC-8** (FR-JOB-01): A job moves `queued → transcribing → summarizing → writing → done`, or ends in `failed` or `waiting_provider`. Before a stage starts, `status` is set to that stage and `meeting.json` is written; when it ends, `stage_timings[<stage>]` (seconds, from the injected monotonic clock) and `updated_at` are written. `done` sets `note_path` and clears `next_retry_at` and `error`. Any transition not in the diagram under *State transitions* raises `InvalidTransition`, which is a bug, not a meeting failure. Each stage is an adapter in `jobs.py` that takes `(folder, meeting)` and writes its own output: transcribe calls `transcribe_audio_file(folder / meeting.audio_file, settings.transcription)` then `write_transcript_files(transcript, folder)`; summarize reads `transcript.json`, calls `build_provider` and `summarize_transcript`, then `write_summary_file`; render calls feature 5's function and returns the note path.
- **AC-9** (FR-JOB-02): A stage is skipped when its output is valid: `transcribing` when `transcript.json` parses as `Transcript`; `summarizing` when `summary.json` parses as `Summary`; `writing` when `note_path` is set and that file exists. A file that exists but does not parse is treated as missing and the stage runs again. A unit test calls `run_job` directly with a summarize fake that raises `KeyboardInterrupt` (standing in for a crash), then calls `run_job` again, and checks the transcribe fake was called once in total. AC-19c is the real kill.
- **AC-10**: `attempts[<stage>]` is increased and written to `meeting.json` **before** the stage starts. If it is already `retry.max_attempts` (default 3) when a stage is about to start, the job goes to `failed` with `error.reason: "interrupted"` and the message `interrupted <n> times`, without running the stage. So a stage that crashes the whole process runs at most 3 times. A stop that times out (AC-13) also counts as one start. Entering `waiting_provider` resets `attempts["summarizing"]` to 0, so waiting never counts as a crash.
- **AC-11** (FR-JOB-03, R5): A stage that raises becomes `failed` at once, with `error = {stage, reason, message, attempts, at}`: `TranscriptionFailed` and `SummarizationFailed` give their own `reason` and `detail`; a `ProviderError` that does not lead to AC-12 gives its `reason` and `detail`; any other `Exception` gives `reason: "unexpected"` and `message: <exception class name>`. On `SummarizationFailed` with `raw_replies`, `write_raw_response` is called first. A failed meeting keeps every file, and `failed` clears `next_retry_at`. `failed` is final: resume never picks it up again (a re-drop retries it, AC-5). The worker loop catches `Exception` from a job, logs `job_crashed` with the class name, and moves to the next one.
- **AC-12** (FR-CONF-02, ADR-009): For a meeting with `confidential: true`, a `ProviderError` with reason `confidential_refused` or `unavailable` from the summarize stage sends the job to `waiting_provider` (never `failed`, never another provider), keeps `transcript.json`, leaves `error` empty, and sets `next_retry_at = now + worker.waiting_retry_minutes`. The worker waits with `queue.get(timeout=<seconds until the earliest next_retry_at>)` and queues each waiting meeting once its time has passed. `start()` schedules waiting meetings by their saved `next_retry_at` (a restart doesn't skip the wait; one already past is queued at once). In M1 every confidential meeting ends up here, because no local provider exists yet (router raises `confidential_refused`).
- **AC-13** (FR-JOB-04): One worker thread takes meeting ids from a `queue.Queue` in arrival order and runs one job at a time; an id already queued is not queued twice. Every `run_job`, in either process, holds an exclusive `fcntl.flock` on `meetings/.worker.lock` while it runs, then reads `meeting.json` again and returns at once if the meeting is already `done` or `failed` (so a meeting the other process finished is never run twice). A `murmur process` started during a background job waits for it (and prints `Waiting for the running job to finish.` once). `JobRunner.start()` runs recovery (AC-7), then queues every meeting in `queued`, `transcribing`, `summarizing` or `writing`, oldest `created_at` first, schedules `waiting_provider` meetings (AC-12), then starts the worker (a daemon thread). `stop(timeout_s=30)` sets a stop event, puts a sentinel on the queue so `queue.get` wakes, never interrupts a running stage, and returns `False` if the current job hasn't finished by the timeout (the stage then resumes on the next start).
- **AC-14** (FR-JOB-05, partly): When a job reaches `done` or `failed`, or enters `waiting_provider` while `next_retry_at` was empty (the first wait, not each 10 minute retry), and `worker.notifications` is true, `notify(title, message)` runs `osascript` with the text passed as arguments (`on run argv` … `display notification (item 2 of argv) with title (item 1 of argv)`), never pasted into the script. Texts: `Meeting note ready` / the summary title (or the original file name); `Meeting failed` / `<stage>: <original file name>`; `Waiting for the local model` / `<original file name>`. A failed notification logs `notify_failed` and never changes the job. Clicking the notification to open the note waits for the Swift client (M2), so FR-JOB-05's click check stays open.
- **AC-15** (NFR-08, R7): `configure_logging(settings)` attaches one handler to the `murmur` logger: a `logging.handlers.TimedRotatingFileHandler` on `paths.data_root / "logs" / "murmur.log"` (`when="midnight"`, `backupCount=14`, UTF-8), creating `logs/` if missing, with a `JsonLinesFormatter`. Calling it twice adds no second handler. Each line is one JSON object with `ts` (local ISO 8601 with offset), `level`, `logger`, `event` (the record message), `meeting_id` and `stage` (both `null` when the record has none), plus only these extra keys when present: `inbox_kind`, `file`, `reason`, `error`, `attempts`, `duplicate_of`, `status`, `duration_s`. Every other extra key, the exception text and the traceback are dropped. A test logs a record carrying a transcript sentence in an unknown extra key and in the exception message, and asserts the sentence is nowhere in the file.
- **AC-16** (spec 0003 contract): `JobRunner.ingest(arrival)` is the watcher's `on_ready`. It accepts anything with `path: Path` and `inbox_kind: InboxKind` (the `ArrivalLike` protocol), calls `ingest_file(arrival.path, inbox_kind=arrival.inbox_kind, sidecar_confidential=None, move=True)`, queues the new meeting id, and returns. It never runs a stage itself. Any `OSError` (disk full, permission) propagates after AC-7's cleanup, so the watcher keeps the file and retries it (spec 0003 AC-9). `murmur watch` calls `configure_logging(settings)`, builds `JobRunner(settings)`, calls `runner.start()`, then runs the watcher with `on_ready=runner.ingest`, and calls `runner.stop()` on the way out.
- **AC-17** (FR-ING-07): `murmur process <path> [--type] [--client]` calls `configure_logging`, checks `--type` with `load_prompt_template` (an unknown type exits 2 before anything is copied), then calls `ingest_file(path, inbox_kind=None, meeting_type=..., client=..., move=False)` (a copy, so the input file stays where it was), and runs `run_job` in the foreground under the worker lock (AC-13). It prints the note path and returns 0 on `done`; prints `Duplicate of <meeting_id>` and returns 0 on a duplicate; prints `Failed at <stage>: <reason>` and returns 1 on `failed`. `--confidential` keeps failing loudly as feature 6 builds it, until feature 16.
- **AC-18** (R9): Unit tests take no real time and make no network call: the clocks (`now` for wall time, `monotonic` for durations), the token, the stages and the notifier are injected; stages are fakes. Files are real files under `tmp_path`. Test names carry the requirement ID (for example `test_fr_job_02_resume_skips_valid_transcript`).
- **AC-19** (manual, at the Mac): (a) upload a file to `My Drive/Murmur/Inbox` from another device and check its local `st_mtime` matches the recording time, not the upload time (⚠ unsourced whether Drive keeps it); (b) with `murmur watch` running, drop a file, see `meeting_queued` then `job_done` in `logs/murmur.log` and a notification; (c) kill the process (`kill -9`) during summarizing, start it again, and check the log shows no second `stage_started` for `transcribing` (FR-JOB-02's own check).

## Decision

**Chosen option**: Option 2: a folder per meeting with `meeting.json` as the source of truth, a crash safe ingest order, and one in process worker thread, with two file locks (`meetings/.lock` for ingest and recovery, `meetings/.worker.lock` for jobs) across processes.

`meeting.py` owns the folder, the `meeting.json` and `index.json` models, `ingest_file` and recovery; `jobs.py` owns the state machine, `run_job`, the `JobRunner` queue and worker, the stage adapters and notifications; `log_setup.py` owns `configure_logging`. Duplicates move to `~/Murmur-Data/duplicates/` (Ashley, Q1).

**Implementation skills**: `pydantic` (`pydantic/skills`, `.agents/skills/pydantic/`) for the `Meeting`, `JobError` and `MeetingIndex` models · `pytest-coverage` (`github/awesome-copilot`, `.agents/skills/pytest-coverage/`)

**Calls made in this spec** (each with its runner up, see rationale.md):
- Ingest order `ingesting` → audio → `queued` (runner up: move first, then adopt orphan folders, which loses the inbox kind and so the confidential flag).
- `index.json` rebuilt from `meeting.json` at start (runner up: trust `index.json` as is, which drifts after a crash between steps).
- `fcntl.flock` on two files, ingest and worker (runner up: a PID file, which goes stale after a crash; `flock` is released by the OS when the process dies). No per meeting lock: `run_job` rereads `meeting.json` under the worker lock, which already stops double work (cross check, 2026-12-13).
- A re-drop of a file whose meeting `failed` is a new meeting (Ashley, Q12; runner up: always skip, which blocks the only manual retry before M4).
- `InboxKind` defined in `meeting.py`, imported by `watcher.py` (runner up: `jobs.py` imports `Arrival` from `watcher.py`, which can't work because feature 8 is built after this one).
- Unknown exceptions store only the class name (runner up: `str(error)`, which might carry text from inside a library).
- Logs go to the file only, no console handler (runner up: also stderr; the LaunchAgent would then write every line twice).
- `atomic_write_text` reused from `summarize.py` (runner up: move it to a shared module now, a refactor this ticket doesn't need).

## Rationale

Reasoning and options: see [rationale.md](rationale.md).

## Feature design

**Data model sketch** (pydantic models with `extra="forbid"`, R5, R8):

| Model | Key | Fields (type, required or nullable) | Relationships | Rules |
|---|---|---|---|---|
| `Meeting` (`meeting.json`) | `meeting_id` | `meeting_id: str` (pattern `^\d{4}-\d{2}-\d{2}_\d{4}_[0-9a-f]{4}$`), `source: Literal["inbox", "cli"]`, `source_path: str`, `original_name: str`, `audio_file: str`, `sha256: str` (64 lowercase hex), `inbox_kind: InboxKind \| None` (None for the CLI), `recorded_at: AwareDatetime`, `title: str \| None = None`, `meeting_type: str = "general"`, `client: str \| None = None`, `confidential: bool`, `status: JobStatus`, `attempts: dict[Stage, int] = {}`, `stage_timings: dict[Stage, float] = {}`, `error: JobError \| None = None`, `next_retry_at: AwareDatetime \| None = None`, `note_path: str \| None = None`, `created_at: AwareDatetime`, `updated_at: AwareDatetime` | one per folder; one `index.json` entry once queued | written only through `write_meeting` (atomic, R6); `confidential` set once at ingest |
| `JobError` | none | `stage: Stage`, `reason: str`, `message: str` (at most 500 characters), `attempts: int`, `at: AwareDatetime` | inside `Meeting.error` | never holds transcript text |
| `MeetingIndex` (`meetings/index.json`) | `sha256` | `version: Literal[1]`, `by_sha256: dict[str, str]` (hash → `meeting_id`) | points at `Meeting` | one entry per hash; rebuilt from `meeting.json` at start |
| `IngestResult` | none | `Queued(meeting_id: str)` or `Duplicate(of: str)` (frozen dataclasses) | returned by `ingest_file` | not stored |
| `Stages` (frozen dataclass) | none | `transcribe(folder: Path, meeting: Meeting) -> None`, `summarize(folder, meeting) -> None`, `render(folder, meeting) -> Path` (each writes its own output, AC-8) | used by `run_job` | `default_stages(settings)` wires the real ones |

`InboxKind = Literal["local", "confidential", "synced"]` · `Stage = Literal["transcribing", "summarizing", "writing"]` · `JobStatus = Literal["ingesting", "queued", "transcribing", "summarizing", "writing", "done", "failed", "waiting_provider"]`. `ingesting` is internal (it never reaches the API or a notification). Fields SDD §9 lists that belong to later features (`speaker_labels`, `drive_path`, `audio_deleted_at`, the client sidecar's `tracks`, `consent`, `started_at`) are added by those features (R13).

Folder layout this feature writes:
```
~/Murmur-Data/
├── duplicates/<YYYYMMDD-HHMMSS>_<original name>
├── logs/murmur.log (+ 14 rotated days)
└── meetings/
    ├── .lock, .worker.lock          # flock files, empty
    ├── index.json
    └── <meeting_id>/
        ├── audio.<ext>
        ├── meeting.json
        ├── transcript.json, transcript.md    (feature 3's writer)
        ├── summary.json, raw_response.txt     (feature 4's writers)
```

**State transitions**:
```
ingesting ──audio in place──▶ queued ──▶ transcribing ──▶ summarizing ──▶ writing ──▶ done
    │                                        │               │   │            │
    └─crash, no audio─▶ (folder removed)     ▼               ▼   │            ▼
                                           failed          failed │          failed
                                                                  ▼
                              waiting_provider (confidential, no local provider)
                                     │ after waiting_retry_minutes
                                     └──────────────▶ summarizing
Resume: transcribing | summarizing | writing | queued | waiting_provider ──restart──▶ first stage whose output is not valid
Any stage started retry.max_attempts times ──▶ failed (reason "interrupted")
```

**API surface** (Python functions; no HTTP in this feature):

| Function | Kind | Key inputs | Key outputs | Auth | Key errors |
|---|---|---|---|---|---|
| `meeting.resolve_confidential(inbox_kind, sidecar_confidential) -> bool` | pure | `InboxKind \| None`, `bool \| None` | `True` if either says confidential | none | none |
| `meeting.new_meeting_id(recorded_at, token=...) -> str` | pure | aware datetime | `YYYY-MM-DD_HHMM_xxxx` | none | none |
| `meeting.ingest_file(source, *, inbox_kind, sidecar_confidential, meeting_type, client, move, settings, now, token=...) -> IngestResult` | file I/O | source path, inbox kind, type, client, move or copy | `Queued` or `Duplicate` | local process | `OSError` propagates after cleanup (file stays put, AC-7); `FileExistsError` after 10 id tries |
| `meeting.read_meeting(folder) -> Meeting` / `write_meeting(folder, meeting)` | file I/O | folder | model / atomic write | local process | `ValidationError`, `OSError` |
| `meeting.recover_meetings(meetings_root) -> list[Meeting]` | file I/O, under `meetings/.lock` | `meetings/` path | non final meetings, oldest first; index rebuilt; `*.tmp` removed | local process | logs, never raises for one bad folder |
| `jobs.run_job(meeting_id, *, settings, stages, notifier, now, monotonic) -> Meeting` | sync | id | final or waiting `Meeting` | local process | `InvalidTransition` (bug); stage errors become `failed` |
| `jobs.JobRunner(settings, stages=None, *, notifier=notify, now=..., monotonic=...)` | constructor | settings | runner (no thread yet) | local process | none |
| `JobRunner.start()` / `stop(timeout_s=30)` | lifecycle | none | worker thread running / `stop` returns `False` if the job outlives the timeout | local process | `OSError` from recovery fails loudly |
| `JobRunner.ingest(arrival: ArrivalLike) -> None` | watcher `on_ready` | `path`, `inbox_kind` | meeting queued | local process | `OSError` propagates (spec 0003 AC-9 retries) |
| `jobs.default_stages(settings) -> Stages` | wiring | settings | real stages: feature 3's `transcribe_audio_file` + `write_transcript_files`, `build_provider` + `summarize_transcript` + `write_summary_file`, feature 5's render | local process | none |
| `jobs.notify(title, message) -> None` | side effect | two strings | `osascript` run | local user | `OSError`, non zero exit → `notify_failed` logged |
| `log_setup.configure_logging(settings) -> None` | setup | settings | handler on `murmur` | local process | `OSError` if `logs/` can't be made |
| `murmur watch` / `murmur process` | CLI | see AC-16, AC-17 | exit codes 0 / 1 | local user | config errors as today |

**Value sourcing**:

| Action | Value produced / displayed | Source |
|---|---|---|
| `ingest_file` | meeting folder root, duplicates folder | `settings.paths.data_root / "meetings"`, `/ "duplicates"` (NFR-07, R4) |
| `ingest_file` | `meeting_id`, `recorded_at` | source `st_mtime` in local time + `secrets.token_hex(2)` (Ashley, Q6) |
| `ingest_file` | `sha256` | `hashlib.file_digest` over the source |
| `ingest_file` | `confidential` | `resolve_confidential(arrival.inbox_kind, sidecar)` (Ashley, Q9) |
| `ingest_file` | `meeting_type`, `client`, `title` | defaults `general`, `None`, `None` (FR-ING-05); the CLI flags for `murmur process` |
| `ingest_file` | `created_at`, `updated_at`, duplicate time stamp | injected `now()` (default `datetime.now().astimezone()`) |
| `ingest_file` | `source` | `"inbox"` when `inbox_kind` is set, else `"cli"` |
| `run_job` | stage durations | injected `monotonic` (default `time.monotonic`) |
| `run_job` | attempt limit | `settings.retry.max_attempts` (Ashley, Q7) |
| `run_job` | `next_retry_at`, retry delay | `now() + settings.worker.waiting_retry_minutes` (Ashley, Q4) |
| summarize stage | `MeetingDetails` | `meeting.meeting_type`, `meeting.client`, `meeting.recorded_at.date()` |
| summarize stage | provider | `build_provider(settings, confidential=meeting.confidential)` (R2, R3) |
| summarize stage | `created_at` for `Summary` | injected `now()` |
| writing stage | `note_path` | the `Path` feature 5's render returns |
| `notify` | title text | `summary.json` `content["title"]`, else `original_name` |
| `notify` | on or off | `settings.worker.notifications` |
| `configure_logging` | log file, rotation | `settings.paths.data_root / "logs" / "murmur.log"`; midnight, 14 kept (NFR-08) |
| every log line | `meeting_id`, `stage` | the `extra` the caller passes; `null` when absent |
| `murmur watch` | `on_ready` | `JobRunner.ingest` (spec 0003 AC-12) |

**Key invariants**:
- A file is in exactly one place at any moment that matters: the inbox, `meetings/<id>/audio.<ext>`, or `duplicates/`. Never deleted before a complete copy exists.
- `meeting.json` and `index.json` are only written through `.tmp` plus `os.replace` (R6).
- `Meeting.confidential` is only ever set by `ingest_file`, and only `True` can come from the inbox path or the sidecar.
- A confidential meeting never reaches a cloud provider: the job hands the flag to the router, and `confidential_refused` leads to `waiting_provider`, never to another provider.
- Only one job runs at a time across both processes (`meetings/.worker.lock`), and `run_job` rereads `meeting.json` under that lock before doing anything.
- No log line holds transcript text, reply text or a secret: the formatter writes an allowlist of keys only.

**Security model**: Local only, single user, runs as Ashley. No new secrets and no new network use; the only network call is feature 4's OpenRouter call, which the router already gates. Confidential enforcement happens at ingest (AC-4) and in the router (spec 0002), as R3 asks. `duplicates/`, `meetings/` and `logs/` live under `data_root`, which `config.py` already refuses inside a synced folder (FR-CONF-03). Notification text holds a file name or a summary title, never transcript text, and is passed to `osascript` as arguments, so a file name can't inject AppleScript.

**Configuration required**: no new keys. Uses `paths.data_root`, `retry.max_attempts`, `worker.waiting_retry_minutes`, `worker.notifications`, all already in `config.py`.

**Critical test scenarios**:
- Happy path: a local inbox file goes through ingest and a job with fake stages to `done`; `meeting.json` shows each status in order, the note path, timings and a notification, verifies **AC-1**, **AC-2**, **AC-3**, **AC-8**, **AC-14**
- Crash during summary: restart resumes at summarizing and transcribe runs once in total, verifies **AC-9**, **AC-13**
- Crash loop: a stage that raises `KeyboardInterrupt` three times leads to `failed` with `interrupted`, verifies **AC-10**
- Crash at each ingest step: exactly one meeting, file never lost or doubled, verifies **AC-7**
- Duplicate: the same bytes dropped twice → one meeting, the second file in `duplicates/`, verifies **AC-5**, **AC-6**
- Confidential (permission rule): every inbox kind and sidecar combination; a confidential job reaches `waiting_provider` and never `failed` or a cloud provider, verifies **AC-4**, **AC-12**
- Logs: a transcript sentence in an extra key or an exception never reaches `murmur.log`, verifies **AC-15**
- Two processes: `murmur process` waits while a worker job holds the lock, verifies **AC-13**, **AC-17**

## Build plan

Skateboard: by task 3 you can run a meeting through a real job from a test, and by task 4 `murmur process` uses the real folders, so each step leaves something usable. Build after features 5 and 6 (Ashley, Q2); feature 8 then wires `murmur watch` to task 4.

1. `log_setup.py`: `JsonLinesFormatter` with the key allowlist and `configure_logging` with midnight rotation and no duplicate handlers, satisfies **AC-15**, **AC-18**
2. `meeting.py`: `InboxKind`, `Stage`, `JobStatus`, `Meeting`, `JobError`, `MeetingIndex`, `resolve_confidential`, `new_meeting_id`, `read_meeting`, `write_meeting`, `ingest_file` (hash, dedupe, move or copy, crash safe order, `flock` on `meetings/.lock`), `recover_meetings` with index rebuild, satisfies **AC-1**, **AC-2**, **AC-3**, **AC-4**, **AC-5**, **AC-6**, **AC-7**, **AC-18**
3. `jobs.py` core: `Stages`, `run_job` with the transition table, stage skip, attempts, failures, `waiting_provider`, the worker `flock` with the reread of `meeting.json`, `notify`, satisfies **AC-4**, **AC-8**, **AC-9**, **AC-10**, **AC-11**, **AC-12**, **AC-14**, **AC-18**
4. `JobRunner` (queue, worker thread, resume order, waiting retry timer, `ingest`, `start`, `stop`), `default_stages` wired to features 3, 4 and 5, and `murmur process` moved onto `ingest_file` + `run_job`, satisfies **AC-13**, **AC-16**, **AC-17**
5. Docs: SDD §2 (`log_setup.py` instead of `logging.py`), §4.2 ("either one says confidential", duplicates folder, ingest order), §4.3 (`ingesting`, `interrupted`), §9 (`duplicates/`, `.lock` files, the `Meeting` fields), satisfies **AC-4**, **AC-7**
6. At the Mac: the three manual checks, satisfies **AC-19**

## Consequences

**Positive**:
- A crash at any moment leaves the meeting recoverable, and the startup rules for each case are written down and tested.
- `murmur process` and the background service share one pipeline, so FR-ING-07's "identical note" holds by construction.
- Confidential meetings wait instead of failing, so features 14 and 16 finish them with no extra work.
- The log can't leak transcript text even when a future caller passes the wrong `extra`.

**Negative / tradeoffs**:
- `duplicates/` grows until FR-RET (M4) sweeps it; until then you clean it by hand.
- Clicking a notification does nothing useful until M2 (FR-JOB-05 partly passes).
- Every confidential meeting in M1 sits in `waiting_provider` and retries every 10 minutes until features 14 and 16 ship. Cheap (no network), but it will show in the logs.
- A non confidential meeting that fails because OpenRouter is down stays `failed`; you retry it by dropping the file again (AC-5). The fallback chain is feature 15.
- Dropping traceback text from logs makes debugging harder; you'll rely on `meeting.json`'s `error` and running the job by hand.
- Hashing a large video on the watcher thread pauses inbox scans for a second or two.
- `fcntl.flock` is macOS and Linux only, which fits a macOS only app but would need changing for Windows.

**Neutral**:
- A new internal status `ingesting` that the API (feature 10) must hide or show as `queued`.
- `meeting.py` imports `atomic_write_text` from `summarize.py` for now.
- Spec 0003 changes slightly: `watcher.py` imports `InboxKind` from `meeting.py`, and `murmur watch` also calls `runner.start()` and `runner.stop()`.

## Follow-up

- [ ] Feature 5 names its public render function; `default_stages` adapts it to `render(summary, meeting) -> Path`.
- [ ] FR-RET (M4, audio retention cleanup): also delete files in `duplicates/` older than `retention.audio_days` (Ashley, Q1).
- [ ] M2 (Swift client): notification click opens the note (FR-JOB-05); feature 11 extends `Meeting` with the sidecar fields and passes `sidecar_confidential`.
- [ ] Feature 10 (local API): decide how `ingesting` shows up.
- [ ] Feature 9 (background service): `murmur serve` needs a SIGTERM handler that sets the stop event, because launchd sends SIGTERM, not Ctrl+C.
- [ ] Spec 0003: `murmur watch` (AC-12) also calls `runner.start()` and `runner.stop()`; `watcher.py` imports `InboxKind` from `meeting.py`.
- [ ] Move `atomic_write_text` to a shared module when a third caller needs it.
- [ ] ⚠ unsourced: whether Google Drive keeps a file's modified time on download (AC-19a), and what clicking an `osascript` notification opens (likely Script Editor).

## References

**Project sources**:
- SRS FR-ING-04, FR-ING-05, FR-ING-06, FR-ING-07, FR-JOB-01 to FR-JOB-05, FR-CONF-02, FR-CONF-03, FR-RET-01, NFR-08
- SDD §2 (module list), §4.1 (process model), §4.2 (ingestion), §4.3 (job state machine), §9 (data layout)
- ADR-009 (confidential is local only), ADR-010 (no database)
- `docs/coding-standards.md` R1, R3, R4, R5, R6, R7, R8, R9, R13
- Spec 0001 (`transcribe_audio_file`, `write_transcript_files`, `TranscriptionFailed`), spec 0002 (`build_provider`, `summarize_transcript`, `SummarizationFailed`, `ProviderError` reasons), spec 0003 (AC-5, AC-8, AC-9, AC-12, `Arrival`)
- `config.py` `RetryConfig`, `WorkerConfig`, `PathsConfig`
- Ashley's answers, 2026-12-13: Q1 duplicates folder, Q2 build order, Q3 three modules, Q4 waiting_provider, Q5 osascript, Q6 modified time, Q7 attempts, Q8 process shares ingest, Q9 either one confidential, Q10 sources, Q12 cross check fixes and re-drop retries a failed meeting

**Practices & standards**:
- Write ahead state: record intent before the side effect, then recover from the recorded state (the `ingesting` step)
- Atomic replace for files other processes read (`.tmp` then rename)
- Advisory file locks released by the OS on process death, instead of PID files
- Allowlist over blocklist for what a log line may contain
