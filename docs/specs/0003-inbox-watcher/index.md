# 0003. Inbox watcher by polling with a size, time and download check

**Date**: 2026-12-13
**Status**: Proposed

_Decision history (context, options, why polling, references) is in [rationale.md](rationale.md)._

## Summary

This spec covers how the backend notices new recordings in its three inboxes: the local inbox, the local confidential inbox and the Google Drive synced inbox. The watcher scans each folder every 2 seconds (polling) instead of waiting for file system events, because nothing confirms that macOS file events fire reliably for Google Drive's cloud folder. A file counts as ready when its size and modified time have not changed for 5 seconds and macOS says its content is really on disk (not a cloud placeholder that is still downloading). Ready files go to feature 7, which moves them into a meeting folder. The watcher keeps all its state in memory, so a restart just rescans.

## Requirements

**User stories**:
- As Ashley, I want a recording I drop into any inbox to start processing within 10 seconds, so that I never have to run a command by hand (FR-ING-01).
- As Ashley, I want a file that Google Drive is still syncing to be left alone until it is complete, so that a half downloaded meeting never gets transcribed (FR-ING-03).
- As Ashley, I want anything in `inbox/confidential/` tagged confidential at the moment it is picked up, so that it can never reach a cloud provider (ADR-009, R3).

**Acceptance criteria**:
- **AC-1**: `inboxes_from(settings)` returns the local inbox `paths.data_root / "inbox"` (kind `local`), the confidential inbox `paths.data_root / "inbox" / "confidential"` (kind `confidential`) and, only when `paths.synced_inbox` is set, the synced inbox (kind `synced`). If the synced inbox equals, contains or sits inside the local inbox (compared after `Path.resolve()`), `inboxes_from` raises `ValueError` naming both paths, so one file can never belong to two inboxes. The `Watcher` constructor creates the two local inboxes with `mkdir(parents=True, exist_ok=True)` if they are missing. It never creates the synced inbox (FR-ING-01, NFR-07, R5).
- **AC-2**: With the defaults `worker.poll_interval_s = 2` and `worker.stable_seconds = 5`, a complete file dropped into any inbox reaches `on_ready` at most 8 seconds after the drop (first seen within one poll, then handed off at the first scan at least `stable_seconds` after first sight). A test on a fake clock proves the 8 second bound, and the general bound `poll_interval_s * (1 + ceil(stable_seconds / poll_interval_s))`. The default `poll_interval_s` changes from 3 to 2 in `config.py` (`WorkerConfig`) and `config.example.toml` (FR-ING-01).
- **AC-3**: A file is ready only when its version (`st_size`, `st_mtime_ns`, and whether `SF_DATALESS` is set) has been the same at every scan for at least `stable_seconds`, its size is above 0, and `SF_DATALESS` is off. `unchanged_since` is the clock value at the scan that first saw the current version (not the file's mtime), and any change to the version resets it to that scan's clock value. With `stable_seconds = 0`, a file is handed off on the scan that first sees it. A file that grows at every scan is never handed off; once it stops growing, it is handed off on the first scan at least `stable_seconds` later (FR-ING-03).
- **AC-4**: `watcher.py` defines `SF_DATALESS = 0x40000000` itself (Python 3.12's `stat` module has no such name; the value is from the macOS SDK `sys/stat.h`). A file with `SF_DATALESS` set (a cloud placeholder whose content is not downloaded) is never handed off, however long it stays, and the watcher never opens or reads it. It logs `file_waiting_download` once for that file. When the flag clears, the version changes, so the 5 second clock starts from that scan (FR-ING-03).
- **AC-5**: Every `Arrival` carries its `inbox_kind`, and `arrival.confidential` is `True` exactly when `inbox_kind == "confidential"`. A unit test drops one file into each inbox and checks all three values. The watcher never reads a sidecar to decide this; feature 7 applies "the path wins" on top (ADR-009, R3, FR-ING-05).
- **AC-6**: Each inbox is scanned one level deep (not recursive) with `os.scandir`. An entry whose path equals another inbox's path (the `confidential` folder inside the local inbox) is skipped silently. Entry type comes from the `DirEntry` (`is_symlink()`, `is_dir(follow_symlinks=False)`, `is_file(follow_symlinks=False)`); size, mtime and flags come from the injected `stat(path, follow_symlinks=False)`. A `FileNotFoundError` from `stat` (the file left between `scandir` and `stat`) is silent and drops the candidate. Any other `OSError` logs `file_stat_failed` once per path with the exception class name, and leaves that candidate's state unchanged. Accepted files are regular files (not symlinks) whose `Path(name).suffix.lower()` is in `ACCEPTED_EXTENSIONS` = `.m4a .mp3 .wav .mp4 .mov .webm .ogg .flac` (FR-ING-02), so `TALK.M4A` is accepted. Names starting with `.` are skipped silently. Every other entry stays where it is and is logged once as `file_ignored` with a `reason`: `unsupported_extension`, `folder` (folders wait for feature 11; the `confidential` folder inside the local inbox is its own inbox, so it is not reported), `symlink`, or `empty` (a stable 0 byte file).
- **AC-7**: When `paths.synced_inbox` is unset, the watcher logs `synced_inbox_not_configured` once at start and watches the two local inboxes. When any inbox is missing, not a folder, or `os.scandir` on it raises `OSError` (for example Drive not running), it logs `inbox_unavailable` once, then `inbox_available` once when the folder can be listed again, checks again on every scan, and keeps handing off files from the other inboxes meanwhile. These two events are logged once per change per process, so a restart logs the current state again.
- **AC-8**: After `on_ready` returns without raising, the same version of that file is not handed off again while it stays in the inbox (so a file feature 7 leaves in place cannot loop). If the version changes, the file is a new candidate and must be stable again. When a file leaves the inbox, its candidate is dropped with no log line. Accepted on purpose: a file renamed inside an inbox, or moved to another inbox, is a new candidate (a move into `confidential/` is tagged confidential), and any repeat handoff of the same content is caught by feature 7's SHA-256 dedupe (FR-ING-06). A file replaced at the same path with the identical version tuple is not offered again.
- **AC-9**: If `on_ready` raises an `Exception`, the file stays in the inbox, `handoff_failed` is logged once per version with the exception class name, and the same version is offered again at the first scan at least `HANDOFF_RETRY_S = 60` seconds later. Other ready files in the same scan are still handed off. Retries never stop, by design; a file that keeps failing is logged once per version, then stays quiet. `scan_once()` returns only the arrivals whose `on_ready` returned. `KeyboardInterrupt` and `SystemExit` are not caught.
- **AC-10**: Files already in an inbox when the watcher starts are treated as new candidates and still need `stable_seconds` of stability before they are handed off.
- **AC-11**: `Watcher.run(stop: threading.Event)` calls `scan_once()` and then `stop.wait(poll_interval_s)` until `stop` is set, and returns within one poll interval after it is set. An exception raised inside a scan is logged as `scan_failed` (exception class name only) and the loop carries on. Known limit: a `stat` that hangs on a stuck Drive mount blocks the thread, and `stop` takes effect only after it returns.
- **AC-12**: `murmur watch` loads settings with `load_settings()`, calls `log_setup.configure_logging(s)` (spec 0004 AC-15), builds `runner = JobRunner(s)` and calls `runner.start()` (spec 0004 AC-16), and builds `Watcher(inboxes_from(s), on_ready, poll_interval_s=s.worker.poll_interval_s, stable_seconds=s.worker.stable_seconds)` with `on_ready=runner.ingest`. It calls `runner.stop()` on the way out. It calls `watcher.run(stop)` on the main thread with a new `threading.Event`. `cli.main` catches `KeyboardInterrupt` (Ctrl+C) around `run`, prints `Stopped watching.` and returns 0. `main(argv, getpass, watcher_factory)` gains a `watcher_factory: Callable[[Settings, Callable[[Arrival], None]], Watcher]` parameter, so the unit test passes a fake whose `run` returns at once or raises `KeyboardInterrupt`. There is no stub `on_ready`: this task waits for feature 7.
- **AC-13**: Unit tests take no real time and make no network call: the clock (`time.monotonic` by default) and `stat` (`os.stat` by default) are injected, and placeholder files are faked with a fake `stat` returning a `types.SimpleNamespace(st_size, st_mtime_ns, st_flags)` whose `st_flags` has `SF_DATALESS` set. Files are real files under `tmp_path`. Test names carry the requirement ID (for example `test_fr_ing_03_growing_file_is_not_handed_off`). Log lines hold event names, inbox kinds, file names and exception class names, never file content (NFR-08, R7, R9).
- **AC-14** (manual, at the Mac, after feature 1 sets up Drive): (a) a file uploaded to `My Drive/Murmur/Inbox` from another device, while the folder is not available offline, shows the dataless flag (`python3 -c "import os; print(bool(os.stat('<file>', follow_symlinks=False).st_flags & 0x40000000))"` prints `True`), and `murmur watch` logs `file_waiting_download` and no `file_handed_off`; (b) after the Inbox folder is made "Available offline", a new upload's `file_handed_off` line is logged within 10 seconds of Drive finishing the download; (c) a large file copied slowly into the local inbox is handed off only after the copy ends (FR-ING-01, FR-ING-03).
- **AC-15**: The watcher logs through `logging.getLogger("murmur.watcher")` and never configures handlers itself. Every record's message is the event name, with `extra={"event": ..., "inbox_kind": ..., "file": <file name only>, "reason": ..., "error": <exception class name>}` (keys that don't apply are left out). Levels: INFO for `file_handed_off`, `inbox_available`, `synced_inbox_not_configured`, `file_waiting_download`; WARNING for `file_ignored`, `inbox_unavailable`, `file_stat_failed`; ERROR for `handoff_failed`, `scan_failed`. File events are logged once per path and version (the `Candidate.logged` set, cleared when the version changes); `file_ignored` and `file_stat_failed` for entries that never become candidates are logged once per path per process. Tests assert on `caplog` records by `record.event` (NFR-08, R7).

## Decision

**Chosen option**: Option 1: our own poll loop over the three inboxes, with a size, modified time and placeholder check, in `backend/src/murmur/watcher.py`.

The watcher scans each inbox every `poll_interval_s` with `os.scandir` and `stat`, keeps one in memory candidate per file, and calls `on_ready(Arrival)` once a file has stayed the same for `stable_seconds` and is fully downloaded. It adds no package: `watchdog` stays approved (R12) but unused in M1. This replaces "watchdog events" in SDD §4.2.

**Ashley's calls (2026-12-13, this session)**: web check with links · folders deferred to feature 11 · own poll loop · ready = size and mtime stable plus not a placeholder · placeholders wait, and the Drive Inbox folder is set "Available offline" during machine setup · poll every 2 s · other files skipped and logged once · a missing synced inbox warns once and scanning goes on · a failed handoff retries every 60 s and logs once · files present at startup are picked up · state in memory only · `murmur watch` command.

**Calls made in this spec** (each with its runner up, see rationale.md): injected clock and `stat` for tests (runner up: a fake file system layer) · `ACCEPTED_EXTENSIONS` as a constant in `watcher.py` (runner up: a config key; the list is fixed by FR-ING-02, not a per machine setting) · `HANDOFF_RETRY_S = 60` as a constant (runner up: a `WorkerConfig` key) · a stable 0 byte file is ignored as `empty` (runner up: hand it off and let feature 7 fail it) · symlinks ignored (runner up: follow them, which would let a link pull in files from outside the inbox).

**Implementation skills**: none.

## Feature design

**Data model sketch** (in memory only, nothing written to disk; feature 7 owns `meeting.json` and `meetings/index.json`):

| Entity | Key | Fields | Relationships | Lifetime |
|---|---|---|---|---|
| `Inbox` (frozen dataclass) | `path` | `path: Path` (required), `kind: Literal["local", "confidential", "synced"]` (required) | one Inbox has many Candidates | built once by `inboxes_from(settings)` |
| `InboxStatus` (inside `Watcher`) | `Inbox.path` | `available: bool` | 1:1 with Inbox | life of the watcher; used to log only on change |
| `Candidate` (inside `Watcher`) | absolute file path | `inbox: Inbox`, `version: tuple[int, int, bool]` (size, mtime_ns, dataless), `unchanged_since: float` (clock seconds), `state` (see below), `next_retry_at: float \| None`, `logged: set[str]` (one time events already logged for this version) | N:1 to Inbox | dropped when the file leaves the inbox |
| `Arrival` (frozen dataclass, output) | none | `path: Path`, `inbox_kind: InboxKind` (the same `Literal` as `Inbox.kind`); `confidential` is a property (`inbox_kind == "confidential"`), not stored | passed to `on_ready` | not stored |

**State transitions** (one `Candidate`):

```
watching ──ready (AC-3)──▶ handed_off        (on_ready returned)
watching ──ready, on_ready raised──▶ retry_wait (next_retry_at = now + 60)
retry_wait ──now ≥ next_retry_at, same version──▶ on_ready again
any state ──version changed──▶ watching (unchanged_since = now, logged cleared)
any state ──file gone──▶ (candidate dropped)
```

**API surface** (Python functions; there is no HTTP surface in this feature):

| Function | Kind | Key inputs | Key outputs | Auth | Key errors |
|---|---|---|---|---|---|
| `inboxes_from(settings: Settings) -> list[Inbox]` | pure | `settings.paths.data_root`, `settings.paths.synced_inbox` | 2 or 3 `Inbox` | local process | `ValueError` if the synced inbox overlaps the local one |
| `Watcher(inboxes, on_ready, *, poll_interval_s, stable_seconds, clock=time.monotonic, stat=os.stat)` | constructor | `on_ready: Callable[[Arrival], None]` | watcher; creates the local inbox folders | local process | `OSError` if a local inbox can't be created (fails loudly, R5) |
| `Watcher.scan_once() -> list[Arrival]` | one scan | none | the arrivals whose `on_ready` returned in this scan | local process | never raises for a single bad file or inbox (AC-6, AC-7) |
| `Watcher.run(stop: threading.Event) -> None` | loop | `stop` | returns after `stop` is set | local process | logs `scan_failed`, keeps going |
| `is_placeholder(st_flags: int) -> bool` | pure | `st_flags` | `st_flags & SF_DATALESS != 0` (local constant `0x40000000`) | none | none |
| `murmur watch` (`cli.main(["watch"], watcher_factory=...)`) | CLI | config via `MURMUR_CONFIG` or the default path | `Stopped watching.`, exit 0 on Ctrl+C | local user | config errors as today |

**Value sourcing**:

| Action | Value produced / displayed | Source |
|---|---|---|
| `inboxes_from` | local and confidential inbox paths | derived from `settings.paths.data_root` (NFR-07) |
| `inboxes_from` | synced inbox path | `settings.paths.synced_inbox` (optional, `config.py` `PathsConfig`) |
| `Watcher` | scan interval | `settings.worker.poll_interval_s` (default changes to 2) |
| `Watcher` | stability window | `settings.worker.stable_seconds` (default 5) |
| `scan_once` | now | injected `clock`, default `time.monotonic` |
| `scan_once` | size, mtime, placeholder flag | injected `stat(path, follow_symlinks=False)`: `st_size`, `st_mtime_ns`, `st_flags & SF_DATALESS` (constant `0x40000000` from macOS SDK `sys/stat.h`) |
| `scan_once` | entry type (file, folder, symlink) | `os.DirEntry` from `os.scandir` |
| `murmur watch` | `poll_interval_s`, `stable_seconds` passed to `Watcher` | `settings.worker.poll_interval_s`, `settings.worker.stable_seconds` |
| `murmur watch` | log handler | feature 7's NFR-08 logging setup |
| every log line | `event`, `inbox_kind`, `file`, `reason`, `error`, level | AC-15 |
| `scan_once` | accepted file types | `ACCEPTED_EXTENSIONS` constant, copied from FR-ING-02 |
| `scan_once` | retry time after a failed handoff | `HANDOFF_RETRY_S = 60` constant (Ashley, Q9) |
| `Arrival` | `inbox_kind`, `confidential` | the `Inbox` the file was found in (ADR-009, R3) |
| `murmur watch` | `on_ready` target | feature 7's ingest entry point, named in feature 7's spec |

**Key invariants**:
- The watcher never opens, reads, moves or deletes an inbox file. Reading a placeholder would start a download (Apple File Provider docs), and moving is feature 7's job (FR-ING-04).
- `arrival.confidential` is decided only by the inbox path.
- One version of one file goes to `on_ready` at most once per success, and at most once per 60 s after a failure.
- The watcher never creates the synced inbox folder (that would make a stray folder in `~/Library/CloudStorage` when Drive is down).
- The watcher thread never dies from an exception in a scan (AC-11).

**Security model**: local only, single user, runs as Ashley. No network, no secrets. The confidential tag is set here from the path, and feature 7 and the router enforce it from there (ADR-009). Logs hold file names but no content (NFR-08). File names may name a client; that matches what the meeting folder and vault note already show.

**Configuration required**: no new keys. `worker.poll_interval_s` default changes from 3 to 2 in `config.py` and `config.example.toml`. If Ashley's own `~/Murmur-Data/config.toml` sets `poll_interval_s = 3`, she changes it at the Mac. Machine setup (feature 1) gains one manual step: make `My Drive/Murmur/Inbox` "Available offline" in Google Drive for Desktop (or use Mirror mode).

**Critical test scenarios**:
- Happy path: one complete file in each inbox, fake clock advanced by 2 s per scan → each reaches `on_ready` by 8 s with the right `inbox_kind`, verifies **AC-2**, **AC-5**
- Failure case: a file whose size grows on scans 1 to 4, then stops → no handoff until 5 s after it stops, verifies **AC-3**
- Failure case: a placeholder (`SF_DATALESS` set) for 60 s → no handoff, one `file_waiting_download`; the flag clears → handoff at the scan 6 s after the scan that saw it clear, verifies **AC-4**
- Failure case: `on_ready` raises once → logged once, retried after 60 s, a second file in the same scan still handed off, verifies **AC-9**
- Failure case: `synced_inbox` points at a missing folder → one `inbox_unavailable`, local files still handed off; folder created → one `inbox_available`, verifies **AC-7**
- Confidential: a file in `inbox/confidential/` → `arrival.confidential is True`; the same file in `inbox/` or the synced inbox → `False`, verifies **AC-5**

## Build plan

Skateboard: slice 1 already gives a watcher that works on the local inboxes, and each later slice adds one failure case. Slice 4 needs feature 7's ingest entry point, so build feature 7 first (scope order).

1. Change the `poll_interval_s` default to 2 in `WorkerConfig` and `config.example.toml`, with a config test, satisfies **AC-2**
2. `watcher.py` core: `Inbox`, `Arrival`, `ACCEPTED_EXTENSIONS`, `inboxes_from`, `Watcher.scan_once` with the injected clock and `stat`, the local inbox creation, the one level scan and filter, the stability rule, startup pickup and the handed off rule, satisfies **AC-1**, **AC-2**, **AC-3**, **AC-5**, **AC-6**, **AC-8**, **AC-10**, **AC-13**, **AC-15**
3. Placeholder check (`is_placeholder`), the missing synced inbox, and the retry after a failed handoff, satisfies **AC-4**, **AC-7**, **AC-9**, **AC-13**, **AC-15**
4. `Watcher.run` and `murmur watch` wired to feature 7's ingest entry point, satisfies **AC-11**, **AC-12**
5. At the Mac, after feature 1's Drive setup: run the three manual checks, satisfies **AC-14**

## Consequences

**Positive**:
- One code path for all three inboxes. Behaviour on Google Drive is the same as on the local disk, so tests on `tmp_path` stand for the real thing.
- No new dependency, and the stability rule needs a scan loop anyway, so polling adds almost no code.
- Every rule is testable on a fake clock in milliseconds.

**Negative / tradeoffs**:
- Up to 8 s from a drop to a handoff, even when the file was complete at once. Event based watching could get local files to about 5 s.
- The Mac wakes every 2 s to list three small folders. That's tiny, but it's not zero.
- In Drive's Stream mode, a file in a folder that isn't "Available offline" waits forever. That depends on one manual setup step, and AC-14 checks it.
- The placeholder check is macOS specific (`st_flags`). That's fine for a Mac only backend, but the code won't run as is elsewhere.
- `time.monotonic` does not advance while the Mac sleeps, so sleep can only delay a handoff or a retry, never speed one up. That's intended.
- A `stat` that hangs on a stuck Drive mount blocks the single watcher thread (AC-11 known limit).
- A file that keeps failing in `on_ready` retries forever and logs only its first failure per version.

**Neutral**:
- SDD §2, §4.1 and §4.2 still say watchdog; they need updating.
- Folders in the inbox are ignored until feature 11.
- The `stat` call itself does not download a placeholder; only opening the file does.

## Follow-up

- [ ] Update SDD §2 (`watcher.py` line), §4.1 ("watchdog observers") and §4.2 ("watchdog events") to say polling, citing this spec: `/project-docs sdd`
- [ ] Feature 1 (machine setup): add the step "make `My Drive/Murmur/Inbox` Available offline (or pick Mirror mode)" and say which mode you use. Google's page doesn't confirm that one folder can be pinned offline, so check it in the app.
- [x] Feature 7's spec must name the ingest entry point that `murmur watch` calls (takes an `Arrival`) and the NFR-08 logging setup function it calls (AC-12). Done in spec 0004: `JobRunner.ingest` and `log_setup.configure_logging`; `InboxKind` lives in `meeting.py` and `watcher.py` imports it (2026-12-13).
- [x] **⚠ Vague** FR-ING-06 "skips it": either (a) the duplicate stays in the inbox, or (b) it is removed or moved out. Ashley chose (b), moved to `~/Murmur-Data/duplicates/` (spec 0004 AC-5, 2026-12-13).
- [ ] Feature 11: handle folder handoffs (a folder holding `meeting.json`), as SDD §4.2 describes.
- [x] Placeholders report their full size and carry `SF_DATALESS`: observed on Ashley's Mac 2026-12-13 (Stream mode, 4 of 4 sampled files, 0 blocks, flags `0x40000060`). See rationale.md.
- [ ] ⚠ unsourced, not needed by this design: whether FSEvents fire for File Provider folders.
- [ ] Comment rule: repo rule R11 asks for requirement IDs in comments, and your global rule (2026-12-11) asks for no comments. This spec puts the IDs in test names, which meets both. Decide which wins for this repo.

## Rationale

Reasoning and options: see [rationale.md](rationale.md).
