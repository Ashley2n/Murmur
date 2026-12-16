# Scope: Murmur

A personal macOS meeting recorder for one user (Ashley): audio in, an on-device transcript and an AI summary note in the Obsidian vault out. The why is in [PRD](../prd.md), the testable requirements in [SRS](../srs.md), the how in [SDD](../sdd.md), the big decisions in [ADR](../adr.md).

**Build approach:** Skateboard (each milestone ends in something usable on its own, [ADR-015](../adr.md#adr-015-milestone-based-delivery-m1--m4-backend-first)).
**Workflow:** Beta (after `/develop`: `/check verify`, then `/test`). One feature is tagged `· GA` because it is a privacy guarantee.

**This push (target 2026-11-29):** Slice 1, M1 backend end to end. Slices 2 and 3 complete the SRS MVP (M1 to M3) after that. Agreed with Ashley, 2026-11-22.

_This file is the ticket list ([ADR-017](../adr.md#adr-017-planning-docs-and-tickets-live-in-the-repo)). Each feature is one ticket; the next step is its first unticked box. Requirement IDs (FR-, NFR-) point into the SRS. These are recommendations to keep the build orderly, not requirements: skip a box that does not fit, and you decide when a feature is `done`._

## At a glance

| # | Feature | Phase | Status |
|---|---------|-------|--------|
| A | Config loading (M1.1) | Foundation | existing |
| 1 | Machine setup | Foundation | in-progress |
| 2 | Coding standards & tooling | Foundation | in-progress |
| 3 | Transcription (M1.2) | Slice 1: M1 | done |
| 4 | Summarize with OpenRouter (M1.3) | Slice 1: M1 | done |
| 5 | Render the vault note (M1.4) | Slice 1: M1 | done |
| 6 | `murmur process` end to end (M1.5) | Slice 1: M1 | in-progress |
| 17 | Model connections | Slice 1: M1 | in-progress |
| 7 | Meeting folders and jobs (M1.6) | Slice 1: M1 | in-progress |
| 8 | Inbox watcher (M1.7) | Slice 1: M1 | in-progress |
| 9 | Background service (M1.8) | Slice 1: M1 | planned |
| 10 | Local API | Slice 2: M2 | planned |
| 11 | Recorder capture and handoff | Slice 2: M2 | planned |
| 12 | Stop dialog and consent banner | Slice 2: M2 | planned |
| 13 | Me/Them merge and echo dedupe | Slice 2: M2 | planned |
| 14 | Local provider (Ollama) | Slice 3: M3 | planned |
| 15 | Provider health and fallback | Slice 3: M3 | planned |
| 16 | Confidential mode | Slice 3: M3 | planned |

## Foundations

### A. Config loading (M1.1) · existing
Load and validate `~/Murmur-Data/config.toml` with pydantic; rejects unknown keys and a `data_root` inside a synced folder (FR-CONF-03). Built 2026-10-14, 9 tests. code in `backend/src/murmur/config.py`

### 1. Machine setup · in-progress
Things only you can do on the Mac, so M1's *Done when* can be tested for real.
**Done when:** Google Drive for Desktop syncs `My Drive/Murmur/Inbox` and `My Drive/Clients`, an OpenRouter key exists, and `synced_inbox` / `drive_clients_root` are set in `~/Murmur-Data/config.toml`.
- [x] Install Google Drive for Desktop; create `My Drive/Murmur/Inbox` and `My Drive/Clients` (you) (2026-12-13; Stream mode; folder locations checked against `config.toml`)
- [x] Create an OpenRouter API key (you; feature 4 stores it in the Keychain) (2026-12-13: rotated key in the Keychain, `build_provider` reads it)
- [ ] Fill in the two Drive paths in `config.toml`, then make them required again in `PathsConfig`: `/develop machine setup` (paths filled in 2026-12-13; `PathsConfig` change still to do)
- [x] Make `My Drive/Murmur/Inbox` Available offline (you; spec 0003: in Stream mode, a placeholder file never downloads on its own) (Ashley, 2026-12-13; a real upload gets checked in spec 0003 AC-14)

### 2. Coding standards & tooling · in-progress
Your global standards, mapped to Murmur's Python rules, plus lint and format tooling.
**Done when:** `docs/coding-standards.md` and root `AGENTS.md` reflect the real stack, and lint/format run clean on `backend/`.
- [x] Capture conventions: `docs/coding-standards.md` + `AGENTS.md` (2026-11-22)
- [ ] Choose and add lint/format (a new dev package, so ask first): `/audit`
- [ ] Check it runs clean: `/test`

## Slice 1: M1 backend end to end (this push)

M1 *Done when* ([PRD](../prd.md) §8): a Windows recording dropped into the synced inbox appears as a note in `02-Areas/Meetings/` with no manual steps.

### 3. Transcription (M1.2) · done
Turn one audio or video file into a timestamped transcript on device with mlx-whisper (single track; Me/Them is feature 13).
**Done when:** FR-TRN-01, FR-TRN-04, FR-TRN-05, FR-TRN-06 and FR-ING-02 pass their SRS acceptance checks (spec 0001 AC-1 to AC-9).
- [x] Design it (spec): `/architect transcription` (2026-11-22)
- [x] Build it: `/develop transcription` (2026-11-22)
   - [x] Dependency, pytest markers and no network guard (AC-8)
   - [x] `Transcript` / `Segment` models, `TranscriptionFailed`, and `transcribe_audio_file` with a fake Whisper (AC-1, AC-2, AC-4, AC-5, AC-7)
   - [x] `write_transcript_files`: atomic JSON + Markdown (AC-6, AC-7)
   - [x] Loudness gate before Whisper (NumPy), decoded once and passed to Whisper (AC-3, AC-4, AC-5) (2026-11-22)
   - [x] Opt in real model tests: m4a, mp4, silence, noise, room noise, quiet speech, offline rerun; SDD §2, §4.2 and §6.1 updated (AC-1, AC-3, AC-4, AC-9) (2026-11-22)
- [x] Verify it: `/check verify transcription` (2026-11-22, PASS; real recording steps run on generated stand-ins by Ashley's call)
- [x] Test it: `/test transcription` (2026-11-22, 67 passed, 7 real model deselected)
spec [0001](../specs/0001-transcription/index.md) · verify [steps](../specs/0001-transcription/verify.md) · code in `backend/src/murmur/transcribe.py` · silence rule updated 2026-11-22 (loudness gate) · AC-4 quiet speech fixture settled 2026-11-22 (sentence said twice, `say -v Samantha`)

### 4. Summarize with OpenRouter (M1.3) · done
Build the prompt from `prompts/general.md`, call OpenRouter, repair and validate the JSON. Design in SDD §7.1, §7.3, §7.5.
**Done when:** FR-SUM-01, FR-SUM-02, FR-SUM-04, FR-PRV-01, FR-PRV-02, FR-PRV-05 and NFR-05 (key in the Keychain) pass. Chunking (FR-SUM-03) waits for feature 14.
- [x] Design it (spec): `/architect summarize with openrouter` (2026-11-22; model recorded as ADR-016: `anthropic/claude-haiku-5.5`; ADR-018, 2026-12-12: `openrouter/free` until M1 works end to end)
- [x] Build it: `/develop summarize with openrouter`
   - [x] Config, dependencies, test markers and `murmur set-key openrouter` (AC-6, AC-10, AC-13)
   - [x] Template, provider, router and a real summary end to end, gated by the `real_network` test (AC-1, AC-2, AC-4, AC-5, AC-7, AC-9, AC-12) (2026-11-23)
   - [x] Hardening: JSON repair and corrective turn, retries and error mapping, `too_long` (AC-3, AC-8, AC-11) (2026-12-13)
   - [x] ADR-016 check and SDD §2, §7.1, §9 updates (AC-2, AC-5, AC-6) (2026-12-13)
- [x] Verify it: `/check verify summarize with openrouter` (2026-12-13)
  - [x] 5 manual Keychain steps (AC-10), done at the Mac 2026-12-13; evidence in [verify.md](../specs/0002-summarize-openrouter/verify.md)
- [x] Test it: `/test summarize with openrouter` (2026-12-13)
spec [0002](../specs/0002-summarize-openrouter/index.md) · decision [ADR-016](../adr.md#adr-016-openrouter-and-ollama-model-choice) · code in `backend/src/murmur/`

### 5. Render the vault note (M1.4) · done
Render `summary.json` into a Markdown note with the vault's frontmatter using Jinja2, and write it atomically. Design in SDD §8.1.
**Done when:** FR-OUT-01 to FR-OUT-05 pass, and the note opens cleanly in Obsidian.
- [x] Design it (spec): `/architect render the vault note` (2026-12-13; `NoteDetails` input so it builds before feature 7, `consent: null` in M1, `#meeting` tasks, never overwrite via `os.link`, model text escaped; two Sonnet cross checks applied)
- [x] Build it: `/develop render the vault note` (2026-12-13, branch `feat/render-vault-note`; 383 tests; `|` and bare-URL escaping added to AC-16 after the security review, Ashley 2026-12-13)
   - [x] Milestone 1, a note in the vault: `NoteDetails`, slug, duration, `note.md.j2` with golden file, summary checks, README, hidden `.tmp` + `os.link` write, logs, `verify.md` steps (AC-1, AC-3 to AC-9, AC-11 to AC-15)
   - [x] Milestone 2, safe on hostile text, reruns and collisions: `escape_model_text`, `-2` suffixes, same `meeting_id` reuse, SDD §8.1 updated (AC-2, AC-10, AC-16)
- [x] Verify it: `/check verify render the vault note` (2026-12-13, PASS: scratch and real vault in Obsidian, escapes and Dataview duration held; evidence in `docs/specs/0005-render-vault-note/evidence/`)
- [x] Test it: `/test render the vault note` (2026-12-13: gap check against AC-1 to AC-16 found no missing case; 136 render tests, 383 total pass)
spec [0005](../specs/0005-render-vault-note/index.md) · code in `backend/src/murmur/render.py`, `templates/`

### 6. `murmur process` end to end (M1.5) · in-progress
`murmur process <file> [--type] [--client]` runs transcribe, summarize and render in one go. `--confidential` fails loudly until feature 16 exists.
**Done when:** FR-ING-07 passes, and a real recording produces a note in `02-Areas/Meetings/`.
- [x] Design it (spec): `/architect murmur process end to end` (2026-12-13; spec 0004's folder layout and id rule now, no `meeting.json`, audio left in place, reruns allowed, provider built before transcription; Sonnet cross check applied)
- [ ] Build it: `/develop murmur process end to end`
   - [x] `meeting.new_meeting_id`, then `process_file` and the `process` subcommand working on fakes (AC-1 to AC-4, AC-9)
   - [x] Checks before work, `--confidential` in two layers, provider fail fast, failure messages, Ctrl+C, client rules, reruns (AC-5 to AC-8, AC-10)
   - [ ] At the Mac: a real test recording into the vault, stdout one line (AC-11)
- [ ] Verify it: `/check verify murmur process end to end`
- [x] Test it: `/test murmur process end to end` (2026-12-15: gap check against AC-1 to AC-11 found no missing automated case; 452 tests pass; AC-11 is manual)
spec [0006](../specs/0006-murmur-process/index.md) · code in `backend/src/murmur/process.py`, `meeting.py`, `cli.py`

### 17. Model connections · in-progress
Summarize through the Claude subscription (`claude -p`) by default, and let any OpenAI format service be added in `config.toml`. New 2026-12-15, built before feature 7: 3 of 7 `openrouter/free` summaries failed. Numbered 17 so the other feature numbers stay as they are.
**Done when:** FR-PRV-01 and FR-PRV-06 pass for `claude_cli`, an OpenAI format section works with no code change, and confidential meetings are still refused for every connection (spec 0007 AC-1 to AC-17).
- [x] Design it (spec): `/architect model providers` (2026-12-15; subscription is the default with `sonnet`, paid Haiku 5.5 is the manual backup; Sonnet cross check applied)
- [ ] Build it: `/develop model connections`
   - [ ] A real summary through the subscription: config fields and rules, `claude_cli` provider, login check, router (AC-1 to AC-5, AC-9, AC-12, AC-13, AC-15, AC-16)
   - [ ] OpenAI format by config: shared provider, address and key rules, `set-key` (AC-6 to AC-10, AC-12, AC-15)
   - [ ] Repeat a cut off reply once, prompt version 2 for unclear task owners, SRS and SDD updated (AC-11, AC-14)
   - [ ] At the Mac: training setting off, real config changed, one note through each connection (AC-17)
- [ ] Verify it: `/check verify model connections`
- [ ] Test it: `/test model connections`
spec [0007](../specs/0007-model-connections/index.md) · decision [ADR-019](../adr.md#adr-019-claude-subscription-is-the-default-summary-connection) · code in `backend/src/murmur/providers/`

### 7. Meeting folders and jobs (M1.6) · in-progress
Each input gets `meetings/<meeting_id>/` with `meeting.json`; a FIFO job runs the stages, resumes after a crash and never loses a meeting. Design in SDD §4.3, §9.
**Done when:** FR-ING-04, FR-ING-05, FR-ING-06, FR-JOB-01 to FR-JOB-05 and NFR-08 (JSON lines logs, no transcript text) pass. FR-JOB-05's click to open waits for M2.
- [x] Design it (spec): `/architect meeting folders and jobs` (2026-12-13; duplicates move to `duplicates/`, confidential if inbox or sidecar says so, `waiting_provider` until feature 14, build after features 5 and 6)
- [ ] Build it: `/develop meeting folders and jobs`
   - [ ] `log_setup.py`: JSON lines handler with the key allowlist, daily rotation (AC-15, AC-18)
   - [ ] `meeting.py`: models, confidential rule, crash safe ingest, dedupe, index and recovery (AC-1 to AC-7, AC-18)
   - [ ] `jobs.py`: state machine, stage skip, attempts, failures, `waiting_provider`, notifications (AC-4, AC-8 to AC-12, AC-14)
   - [ ] `JobRunner` worker and resume, real stages, `murmur process` on the shared ingest; SDD §2, §4.2, §4.3, §9 updated (AC-13, AC-16, AC-17)
   - [ ] At the Mac: Drive modified time, a drop end to end, a `kill -9` resume (AC-19)
- [ ] Verify it: `/check verify meeting folders and jobs`
- [ ] Test it: `/test meeting folders and jobs`
spec [0004](../specs/0004-meeting-folders-jobs/index.md) · code in `backend/src/murmur/meeting.py`, `jobs.py`, `log_setup.py`

### 8. Inbox watcher (M1.7) · in-progress
Pick up files from the local and synced inboxes once their size is stable.
**Done when:** FR-ING-01 and FR-ING-03 pass, including a file that is still syncing from Google Drive.
- [x] Design it (spec): `/architect inbox watcher` (2026-12-13; polling every 2 s, not watchdog events; size, mtime and the macOS dataless flag decide "ready")
- [ ] Build it: `/develop inbox watcher` (build feature 7 first: milestone 3 needs its ingest entry point and logging setup)
   - [ ] `poll_interval_s` default 2 and the watcher core on local inboxes: filter, stability, confidential tag, handoff once, startup pickup, logging (AC-1, AC-2, AC-3, AC-5, AC-6, AC-8, AC-10, AC-13, AC-15)
   - [ ] Drive cases: placeholder wait, missing inbox, retry after a failed handoff (AC-4, AC-7, AC-9, AC-13, AC-15)
   - [ ] `Watcher.run` and `murmur watch` wired to feature 7 (AC-11, AC-12)
   - [ ] At the Mac after feature 1's Drive setup: the three manual Drive checks (AC-14)
- [ ] Verify it: `/check verify inbox watcher`
- [ ] Test it: `/test inbox watcher`
spec [0003](../specs/0003-inbox-watcher/index.md) · code in `backend/src/murmur/watcher.py`

### 9. Background service (M1.8)
`murmur serve` plus a user LaunchAgent and `scripts/install.sh`, so the watcher runs at login with no manual steps. New 2026-11-22: M1's *Done when* needs it and no M1 task covered it.
**Done when:** NFR-11 passes (starts at login, restarts after a crash), and the M1 *Done when* above passes end to end.
- [ ] Build it: `/develop background service`

## Slice 2: M2 Swift recorder

M2 *Done when* ([PRD](../prd.md) §8): a real Zoom call produces a labeled transcript and note.

### 10. Local API · needs a decision
FastAPI on `127.0.0.1:8765` with a Keychain bearer token, so the client can show status. Design in SDD §5.
**Done when:** FR-API-01 to FR-API-03 pass.
- [ ] Design it (spec): `/architect local api`

### 11. Recorder capture and handoff · needs a decision
Menu bar Record/Stop that captures `me.m4a` and `them.m4a` with ScreenCaptureKit and hands off atomically. Design in SDD §3.1 to §3.3.
**Done when:** FR-REC-01, FR-REC-02, FR-REC-07, FR-REC-08, FR-REC-09 pass on a real call.
- [ ] Design it (spec): `/architect recorder capture and handoff` (Xcode project shape, signing: SDD §12 item 5)

### 12. Stop dialog and consent banner
Consent reminder on Record; stop dialog with title, type, client, confidential and consent, with a 60 s timeout.
**Done when:** FR-REC-03 to FR-REC-06 pass, and dialog values land in `meeting.json`.
- [ ] Build it: `/develop stop dialog and consent banner`

### 13. Me/Them merge and echo dedupe
Transcribe both tracks, merge by time, drop echoed mic lines. Design in SDD §6.2, §6.3.
**Done when:** FR-TRN-02 and FR-TRN-03 pass on the with and without headphones fixtures.
- [ ] Build it: `/develop me them merge and echo dedupe`

## Slice 3: M3 confidential and providers

M3 *Done when* ([PRD](../prd.md) §8): a confidential meeting is processed with Wi-Fi off and the logs show no network calls.

### 14. Local provider (Ollama) · needs a decision
Ollama provider plus map reduce chunking for long transcripts. Design in SDD §7.1, §7.4.
**Done when:** FR-SUM-03 passes (a 2 hour transcript completes on the local provider).
- [ ] Design it (spec): `/architect local provider` (local model for 16 GB RAM, ADR-016)

### 15. Provider health and fallback
Test providers on demand, health check before each summary, fall back through `fallback_order`. Design in SDD §7.2.
**Done when:** FR-PRV-03 and FR-PRV-04 pass.
- [ ] Build it: `/develop provider health and fallback`

### 16. Confidential mode · GA
Confidential meetings run only on the local provider, never fall back to cloud, and make no network calls ([ADR-009](../adr.md#adr-009-confidential-mode-is-enforced-local-only-processing)).
**Done when:** FR-CONF-01 to FR-CONF-05 and NFR-04 pass, including the offline acceptance test.
- [ ] Design it (spec): `/architect confidential mode`

## Deferred
M4 (v1.1), kept so the plan stays honest ([PRD](../prd.md) §6).
- **Client .docx export to Drive**: FR-OUT-06
- **History and Export window**: md, docx, pdf export and re-summarize (FR-OUT-07, FR-OUT-08) · needs a decision
- **More meeting types**: client call, 1:1, interview, lecture prompt files
- **Audio retention cleanup**: FR-RET-01, FR-RET-02

## Legend

- **Next step** = the first unticked box. A box ending in `(spec)` is the decision box; `/architect` ticks it and fills in `Build it` with 2 to 5 milestones from the spec.
- **needs a decision** = run `/architect` first; otherwise go straight to `/develop`.
- **Status** `planned` → `in-progress` → `done`, plus `existing` (built before this workflow) and `dropped` (kept for history).
- **Workflow tier tag** beside a heading (`· GA`) overrides the project default (Beta). GA adds `/check review` and `/document`.
- **Pointer line** (`spec <n> · code in <path>`) appears once a spec or code exists.
