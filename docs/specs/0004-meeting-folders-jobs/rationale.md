# 0004. Rationale: meeting folders, the job queue and JSON lines logs

Decision record for [index.md](index.md). `/develop` reads the index; this file holds the why.

## Context

Features 3 and 4 can turn one audio file into a transcript and a summary, but nothing yet gives a recording a home. The backend needs one place per meeting where audio, transcript, summary and state live together, so a restart knows what is finished and what is not. ADR-010 rules out a database: state has to live in files under `~/Murmur-Data`, and those files are read by other processes (`murmur process`, later the local API and the Swift client), so they must never be half written (R6).

The forces pull in different directions. Transcription is slow (minutes) and heavy on memory, so jobs must run one at a time (FR-JOB-04), yet the watcher must stay responsive (spec 0003 polls every 2 seconds and retries a failed handoff after 60 seconds). A crash can happen at any point: during a move out of the Drive inbox (a copy across volumes), during a stage, or in a stage that itself kills the process. The promise is that no meeting is ever lost and no finished stage is repeated (FR-JOB-02).

Confidential meetings add a hard rule. ADR-009 and R3 say the confidential flag is enforced at ingest and in the router, and SDD §4.2 says "the path wins if they disagree (fail safe)". In M1 there is no local provider, so a confidential meeting can be transcribed but never summarized. Logging has its own rule: NFR-08 asks for JSON lines with `meeting_id` and `stage`, and no transcript text ever.

Spec 0003 waits on two names from this feature: the ingest entry point the watcher calls, and the logging setup `murmur watch` calls. It also left FR-ING-06's "skips it" open (⚠ Vague), and Ashley chose here: duplicates move to `~/Murmur-Data/duplicates/` (Q1).

## Options considered

### Option 1: Process inline, no queue

The watcher's `on_ready` runs ingest and all three stages before returning; resume is a startup scan that runs each unfinished meeting in turn.

**Pros**:
- Fewest moving parts: no thread, no queue.
- One at a time is automatic.

**Cons**:
- A 40 minute transcription blocks every inbox scan, and a slow `on_ready` looks like a failed handoff to spec 0003 AC-9.
- `waiting_provider` retries have no natural home.

### Option 2: Folder per meeting, crash safe ingest, one worker thread, file locks (chosen)

`on_ready` does only the quick, safe part (hash, dedupe, folder, move, `meeting.json`, queue) and returns. One worker thread runs jobs from a FIFO queue. `meeting.json` is the source of truth, `index.json` is rebuilt from it at start, and `fcntl.flock` keeps `murmur process` and the background service from stepping on each other.

**Pros**:
- The watcher stays responsive; slow work never looks like a failed handoff.
- Every crash point has a written, tested recovery rule.
- CLI and service share one pipeline (FR-ING-07).

**Cons**:
- A thread and three lock files to reason about.
- `fcntl` ties it to macOS and Linux.

### Option 3: A job queue library or SQLite queue

Use a persistent queue (for example a SQLite table or a queue package) for jobs and dedupe.

**Pros**:
- Transactions make the index and state updates atomic together.
- Proven retry and locking behaviour.

**Cons**:
- ADR-010 says no database, and a new package needs asking first (R12).
- State would live in two places (the queue and `meeting.json`), which is exactly what the "files are the truth" design avoids.

## Rationale

Option 2 is the only one that keeps the watcher fast without breaking ADR-010. The whole design leans on one idea, write ahead state: before any side effect, `meeting.json` records what is about to happen (`ingesting`, or `attempts[stage]` increased), so after a crash the folder itself says what to finish or undo. That is why the ingest order is `meeting.json` first, audio second, `queued` third: the runner up (move first, then adopt orphan folders) can't tell which inbox an orphan came from, and so can't tell whether it is confidential. Counting attempts before a stage starts is the same idea applied to crash loops (Q7): a stage that kills the process is visible on the next start.

`index.json` is treated as a cache, rebuilt from `meeting.json` at start, because the moment between writing the meeting and writing the index is exactly where a crash leaves them out of step. `fcntl.flock` beats a PID file because the OS releases it when a process dies, so there is never a stale lock to clean up. `murmur process` holds the same worker lock so FR-JOB-04's "one at a time" holds across both processes, not just inside one (Q8).

For confidential meetings, Ashley picked "either one says confidential" (Q9), which is the reading of "path wins (fail safe)" that can only make a meeting more private. With no local provider in M1, those meetings go to `waiting_provider` (Q4) rather than `failed`, because `failed` is final and no reprocess command exists before M4; features 14 and 16 then finish them without anyone touching them.

Logging uses an allowlist formatter rather than trusting callers: NFR-08's "never log transcript text" is enforced by the formatter dropping unknown keys and exception text, so a future mistake can't leak a sentence. Rotation uses the standard library's `TimedRotatingFileHandler`, so no package is added. Notifications use `osascript` (Q5): no package, with the click to open part left to the Swift client in M2, where it naturally belongs.

Three modules instead of one (Q3): R13 guards against building later features early, and all three belong to this feature. The SDD's `logging.py` is renamed `log_setup.py` so that `murmur/logging.py` never sits next to the standard `logging` module in someone's head.

## Design questions and answers (2026-12-13)

| # | Question | Answer |
|---|---|---|
| Q1 | ⚠ Vague FR-ING-06 "skips it": what happens to a duplicate file? | B: move to `~/Murmur-Data/duplicates/`; FR-RET (M4) sweeps it later |
| Q2 | Build order with feature 5 (render) not built | A: scope order 5 → 6 → 7 → 8; stages injected for tests |
| Q3 | Module split vs R13 | A: `meeting.py`, `jobs.py`, `log_setup.py` |
| Q4 | Confidential meeting with no local provider | A: `waiting_provider`, retry every `waiting_retry_minutes` |
| Q5 | Notifications | A: `osascript` now; click to open in M2 (FR-JOB-05 partly) |
| Q6 | Meeting id and date source | A: file modified time, local time |
| Q7 | Retries and `failed` | A: count stage starts; 3 interrupted starts → `failed`; `failed` is final |
| Q8 | `murmur process` and folders | A: same ingest (copy, not move), job in the foreground, file locks |
| Q9 | ⚠ Vague "the path wins" | A: confidential if either the inbox or the sidecar says so |
| Q10 | References | A: sources only |
| Q11 | Cross check | A: another model (Sonnet), read only |
| Q12 | Apply the cross check fixes? | A: all 13 gaps and 5 soundness fixes, including: a re-drop of a file whose meeting `failed` is processed as a new meeting |

### Cross check (2026-12-13)

An independent read only pass on another model found 13 gaps and 5 soundness issues. All were applied (Q12) except gap 12 (fallback for odd modified times), which Ashley had already settled in Q6. The main changes: the waiting retry timer and its notification rule are named; recovery takes the ingest lock; `ingest_file` cleans up after itself before re-raising; duplicate names never overwrite; the per meeting lock was dropped because `run_job` rereads `meeting.json` under the worker lock; a failed meeting can be retried by dropping the file again.

## References

**Project sources**: SRS FR-ING-04 to FR-ING-07, FR-JOB-01 to FR-JOB-05, FR-CONF-02, FR-RET-01, NFR-08 · SDD §2, §4.1, §4.2, §4.3, §9 · ADR-009, ADR-010 · coding standards R3, R5, R6, R7, R12, R13 · specs 0001, 0002, 0003 · `config.py`

**Practices & standards**: write ahead state and recovery from recorded intent · atomic replace (`.tmp` then rename) · advisory file locks over PID files · allowlist logging
