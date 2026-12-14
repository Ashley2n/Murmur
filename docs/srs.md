# SRS: Murmur

Status: draft
Checked against: scope.md, specs none (2026-11-22)

> Moved from the vault (`MyVault/01-Projects/Personal-Projects/Murmur/Docs/srs.md`, created 2026-10-12) on 2026-11-22. This repo copy is canonical, see [ADR-017](adr.md#adr-017-planning-docs-and-tickets-live-in-the-repo).

## Summary
> Testable requirements for Murmur v1 (milestones M1–M4), with definitions and must/should/could priorities.

## 1. Introduction

### 1.1 Purpose
This document lists the testable requirements for Murmur v1 (milestones M1–M4). The *why* is in [PRD](prd.md); the *how* is in [SDD](sdd.md).

### 1.2 Definitions
- **Client app**: the Swift/SwiftUI menu-bar application (recorder + UI).
- **Backend**: the Python background service (pipeline + local API).
- **Meeting**: one recording and everything derived from it, identified by a `meeting_id` (e.g. `2026-10-12_1430_a1b2`).
- **Job**: the backend's processing of one meeting through the pipeline stages.
- **Provider**: an LLM backend used for summarization: `openrouter`, `claude_cli` or `local`.
- **Confidential meeting**: a meeting flagged 🔒, which may only be processed on-device.
- **Inbox**: a folder the backend watches for new audio. There is a local inbox, a local confidential inbox and a synced inbox.

### 1.3 Priority key
**M** = must (MVP, M1–M3) · **S** = should (M4) · **C** = could (later)

### 1.4 Environment
- macOS 15+ on Apple Silicon (M4 MacBook Air).
- Python 3.12, managed with `uv`.
- Xcode 16+ / Swift 6.
- Obsidian vault at `/Users/aa/Documents/03-Resources/MyVault`.
- Google Drive for Desktop (M1 for the synced inbox; M4 for exports).
- Ollama (M3).
- Claude Code CLI (M4, optional).

---

## 2. Functional requirements

### 2.1 Recording (client app)

| ID | Pri | Requirement | Acceptance |
|---|---|---|---|
| FR-REC-01 | M | The client shall show a menu-bar icon with **Record** / **Stop** actions and a configurable global hotkey. | Clicking or pressing the hotkey toggles recording; the icon shows an elapsed timer while recording. |
| FR-REC-02 | M | The client shall capture **system audio** and **microphone** as two separate tracks (`them.m4a`, `me.m4a`) using ScreenCaptureKit. No virtual audio device is required. | A Zoom test call produces two files whose content matches each side. |
| FR-REC-03 | M | On Record, the client shall show a non-blocking consent reminder for about 5 seconds. A setting shall turn it off. | Banner appears; recording is not delayed. |
| FR-REC-04 | M | On Stop, the client shall show a stop dialog with: Title (optional), Meeting type (default General), Client (optional, from config), 🔒 Confidential, ☑ Consent given. | Dialog values appear in the meeting's `meeting.json`. |
| FR-REC-05 | M | The 🔒 Confidential toggle shall be settable before, during and after recording, up until processing starts. | Toggling during recording is reflected in the final metadata. |
| FR-REC-06 | M | If the stop dialog is dismissed or times out (60 s), the client shall hand off using defaults. | The recording is never lost because of the dialog. |
| FR-REC-07 | M | The client shall write recordings to a staging folder and move them into the inbox **atomically**, together with a `meeting.json` sidecar, only after both tracks are finalized. | The backend never sees a partial recording. |
| FR-REC-08 | M | If the app quits or crashes while recording, the audio captured so far shall be recoverable on next launch. | Kill the app mid-recording; on relaunch it offers "Process recovered recording". |
| FR-REC-09 | M | On first run, the client shall walk the user through Microphone and Screen & System Audio Recording permissions and verify both. | Missing permission shows a clear fix-it message, not a silent empty track. |

### 2.2 Ingestion (backend)

| ID | Pri | Requirement | Acceptance |
|---|---|---|---|
| FR-ING-01 | M | The backend shall watch `~/Murmur-Data/inbox/`, `~/Murmur-Data/inbox/confidential/` and the synced inbox (`Google Drive/Murmur/Inbox/`). | Dropping a file into any of them starts a job within 10 s. |
| FR-ING-02 | M | Accepted formats: m4a, mp3, wav, mp4, mov, webm, ogg, flac. Video files shall have their audio extracted with ffmpeg. | Each format processes successfully. |
| FR-ING-03 | M | The backend shall wait until a dropped file's size is stable for 5 s before processing (to handle cloud sync in progress). | A file still syncing is not picked up early. |
| FR-ING-04 | M | Each new input shall get its own folder `~/Murmur-Data/meetings/<meeting_id>/`, and the source file shall be **moved** (not copied) out of the inbox. | The inbox is empty after pickup; exactly one meeting folder exists per input. |
| FR-ING-05 | M | Files without a sidecar shall use defaults: General type, no client, single track, not confidential, unless they came from `inbox/confidential/`. | Verified by dropping files into each inbox. |
| FR-ING-06 | M | The same file content (by SHA-256) shall not be processed twice. | Dropping a duplicate logs "duplicate of <id>" and skips it. |
| FR-ING-07 | M | `murmur process <path> [--type] [--client] [--confidential]` shall run the same pipeline from the command line. | The CLI produces an identical note to the inbox path. |

### 2.3 Transcription

| ID | Pri | Requirement | Acceptance |
|---|---|---|---|
| FR-TRN-01 | M | The backend shall transcribe on-device with mlx-whisper (default model `large-v3-turbo`, configurable). | No network access during transcription after the model is downloaded. |
| FR-TRN-02 | M | Two-track meetings shall be transcribed per track and merged by segment start time, labeled **Me** (mic) and **Them** (system). | The transcript alternates labels in correct time order. |
| FR-TRN-03 | M | The merge shall drop mic segments that duplicate overlapping system segments (echo), using text similarity ≥ 0.8 within a ±1.5 s window. | A speakers-not-headphones test shows no duplicated lines. |
| FR-TRN-04 | M | Single-track meetings shall be transcribed without speaker labels. | The transcript has timestamps only. |
| FR-TRN-05 | M | The transcript shall be saved as `transcript.md` (human-readable, timestamped) and `transcript.json` (segments). | Both files exist after this stage. |
| FR-TRN-06 | M | Silent or empty audio (no speech detected) shall fail the job with reason `no_speech` rather than calling the LLM. | A 30 s silent file ends `failed: no_speech`. |

### 2.4 Summarization and providers

| ID | Pri | Requirement | Acceptance |
|---|---|---|---|
| FR-SUM-01 | M | The backend shall summarize using the prompt template for the meeting's type, requesting **JSON output** that matches that template's schema. | The response validates against the schema. |
| FR-SUM-02 | M | Invalid JSON shall be repaired (strip code fences and surrounding text, trim) and re-parsed. On failure, retry once with a "return only valid JSON" follow-up, then fail and save the raw response. | `raw_response.txt` is saved on failure. |
| FR-SUM-03 | M | Transcripts longer than the provider's configured context budget shall be summarized by chunked map-reduce. | A 2-hour transcript completes on the local provider. |
| FR-SUM-04 | M | If the title is blank, the summary shall supply one (≤ 8 words). | The note title is not "Untitled". |
| FR-PRV-01 | M | Providers shall sit behind one interface: `openrouter` (M1), `local`/Ollama (M3), `claude_cli` (M4). | Adding a provider requires no pipeline changes. |
| FR-PRV-02 | M | The model for each provider shall come from config, not code. | Changing `config.toml` switches the model on the next job. |
| FR-PRV-03 | M | **Test providers** shall send a minimal prompt to each enabled provider and report ok/error and latency. | Results appear in the client within 30 s. |
| FR-PRV-04 | M | Before each summary, the chosen provider shall be health-checked (cached result, 5 min TTL). For non-confidential meetings, if it's unhealthy or fails after retries, the next provider in `fallback_order` shall be used. | Kill the network → OpenRouter fails → the local provider is used, and the note records which one. |
| FR-PRV-05 | M | Transient errors (HTTP 429, 5xx, timeouts) shall be retried with exponential backoff (default 3 attempts, base 2 s), as set in config. | Simulated 503s are retried, then succeed. |
| FR-PRV-06 | S | The `claude_cli` provider shall call `claude -p` non-interactively using the user's logged-in subscription and shall report "not logged in" clearly. | Health check shows a specific error when logged out. |

### 2.5 Confidential mode

| ID | Pri | Requirement | Acceptance |
|---|---|---|---|
| FR-CONF-01 | M | Confidential meetings shall be summarized **only** by the `local` provider. The fallback chain shall never include a cloud provider for them. | Code path enforced and unit-tested. |
| FR-CONF-02 | M | If the local provider is unavailable, a confidential job shall enter `waiting_provider`, notify the user, and retry every 10 minutes. It shall never fall back to cloud. | Stop Ollama → the job waits; start Ollama → the job completes. |
| FR-CONF-03 | M | Confidential audio, transcripts and metadata shall live only under `~/Murmur-Data/` and never in a cloud-synced folder. | Config validation rejects a data path inside the Google Drive or iCloud folders. |
| FR-CONF-04 | M | Confidential notes **may** be written to the vault and **may** be exported to Drive; the note's frontmatter shall include `confidential: true`. | Frontmatter verified. |
| FR-CONF-05 | M | Processing a confidential meeting shall make no outbound network connections. | M3 acceptance test: full run with networking disabled. |

### 2.6 Output

| ID | Pri | Requirement | Acceptance |
|---|---|---|---|
| FR-OUT-01 | M | Notes shall be written to `<vault>/02-Areas/Meetings/YYYY-MM-DD-<title-slug>.md`. Name collisions get a `-2`, `-3`… suffix. | No existing note is ever overwritten. |
| FR-OUT-02 | M | Notes shall be rendered from a Jinja2 template using the vault's frontmatter conventions plus the meeting fields listed in [PRD](prd.md) §7. | The note opens cleanly in Obsidian; Dataview reads the fields. |
| FR-OUT-03 | M | "My action items" shall render as Markdown checkboxes. | Tasks appear in Obsidian task queries. |
| FR-OUT-04 | M | The note shall contain the summary only, not the full transcript, plus a `file://` link to `transcript.md`. | The link opens the transcript. |
| FR-OUT-05 | M | The vault folder shall be created with a `README.md` (folder-readme frontmatter) if missing. | First run creates `02-Areas/Meetings/README.md`. |
| FR-OUT-06 | S | When a client is set, a .docx copy shall be written to `<Drive>/Clients/<Client>/Meeting-Notes/YYYY-MM-DD-<slug>.docx`, creating folders as needed. | The file appears in Drive on the web. |
| FR-OUT-07 | S | Manual export of any meeting to Markdown, .docx or PDF, to a user-chosen folder. | All three formats open correctly. |
| FR-OUT-08 | S | **Re-summarize** shall regenerate the note from the stored transcript with a chosen type and provider, writing a new version and keeping the old file as `…-v1.md` (moved into the meeting's folder, not the vault). | The vault has one current note per meeting. |

### 2.7 Job lifecycle, storage and retention

| ID | Pri | Requirement | Acceptance |
|---|---|---|---|
| FR-JOB-01 | M | A job shall pass through `queued → transcribing → summarizing → writing → done`, or end in `failed` / `waiting_provider`. State shall persist in `meeting.json`. | State is visible via the API and in the file. |
| FR-JOB-02 | M | Each stage shall be skipped if its output already exists and is valid (resume after crash or restart). | Kill the backend mid-summary → restart → transcription is not repeated. |
| FR-JOB-03 | M | Failures shall record `stage`, `error`, `attempts` and a timestamp; failed meetings keep all their files. | No silent failures. |
| FR-JOB-04 | M | Jobs shall run one at a time (FIFO) to avoid GPU and memory contention. | Two drops are processed sequentially. |
| FR-JOB-05 | M | The user shall be notified (macOS notification) when a job finishes as `done`, `failed` or `waiting_provider`. | Notification click opens the note or the History entry. |
| FR-RET-01 | S | Audio files older than `retention.audio_days` (default 30) shall be deleted daily. Transcripts, metadata and summaries are kept indefinitely. | Only audio is removed; `meeting.json` records `audio_deleted_at`. |
| FR-RET-02 | S | Audio for `failed` meetings shall not be auto-deleted. | Failed meetings remain reprocessable. |

### 2.8 Local API (backend ↔ client)

| ID | Pri | Requirement | Acceptance |
|---|---|---|---|
| FR-API-01 | M | The backend shall serve an HTTP API on `127.0.0.1` only (default port 8765), with endpoints listed in [SDD](sdd.md) §5. | Not reachable from other machines. |
| FR-API-02 | M | Requests shall require a bearer token generated at install and stored in the macOS Keychain, shared by client and backend. | A request without the token gets 401. |
| FR-API-03 | M | The client shall show backend status (running / not running) and offer **Restart backend**. | A stopped backend is detected within 5 s. |

---

## 3. Non-functional requirements

| ID | Category | Requirement |
|---|---|---|
| NFR-01 | Performance | Transcription of 60 min of two-track audio in ≤ 4 min on M4 with `large-v3-turbo`. |
| NFR-02 | Performance | The client app uses < 100 MB RAM and < 5% CPU while recording. |
| NFR-03 | Reliability | Every job reaches a terminal or waiting state; nothing silently disappears (PRD success criterion 3). |
| NFR-04 | Privacy | Confidential processing makes zero network calls (FR-CONF-05). Cloud providers receive transcript text only, never audio. |
| NFR-05 | Security | API keys are stored in the macOS Keychain (via `keyring`), never in config files, logs or git. |
| NFR-06 | Security | The local API binds to loopback only and requires a token (FR-API-01/02). |
| NFR-07 | Portability | All paths come from `config.toml`; there are no hard-coded user paths in code. |
| NFR-08 | Observability | Structured JSON-lines logs at `~/Murmur-Data/logs/murmur.log`, rotated daily and kept 14 days; each line includes `meeting_id` and `stage`. Transcript text is never logged. |
| NFR-09 | Cost | Cloud LLM spend ≤ $5/month at ~30 meetings a month. |
| NFR-10 | Maintainability | Prompt templates are plain files; adding a meeting type requires no code change. |
| NFR-11 | Operability | The backend runs as a user LaunchAgent, starts at login, and restarts on crash. |
| NFR-12 | Compliance | Every note records `consent: true/false`. The consent reminder is on by default. |

---

## 4. Configuration (`~/Murmur-Data/config.toml`)

Required keys:
- `paths.vault`, `paths.vault_meetings_subdir`, `paths.data_root`, `paths.synced_inbox`, `paths.drive_clients_root`
- `transcription.model`, `transcription.language`
- `providers.default`, `providers.fallback_order`, `providers.<name>.model`, `providers.<name>.context_tokens`
- `retry.max_attempts`, `retry.base_delay_s`
- `retention.audio_days`
- `clients` (list)
- `ui.consent_banner`

The full example is in [SDD](sdd.md) §9.

## 5. Traceability (goal → requirements)

| Goal | Requirements |
|---|---|
| G1 one-click recording | FR-REC-01…09 |
| G2 automatic notes | FR-ING-*, FR-TRN-*, FR-SUM-*, FR-OUT-01…05, FR-JOB-* |
| G3 Me vs Them | FR-REC-02, FR-TRN-02/03 |
| G4 switchable providers + health | FR-PRV-* |
| G5 confidential | FR-CONF-*, NFR-04 |
| G6 Drive export | FR-OUT-06/07 |
| G7 cost | NFR-09 |
