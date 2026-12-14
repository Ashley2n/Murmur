# SDD: Murmur

Status: draft
Checked against: scope.md, specs none (2026-11-22)

> Moved from the vault (`MyVault/01-Projects/Personal-Projects/Murmur/Docs/design.md`, created 2026-10-12) on 2026-11-22. This repo copy is canonical, see [ADR-017](adr.md#adr-017-planning-docs-and-tickets-live-in-the-repo).

## 1. Overview

Murmur has two processes on the Mac. They talk through **a folder** and **a loopback HTTP API**.

```
┌───────────────────────────── MacBook Air (M4) ─────────────────────────────┐
│                                                                            │
│  ┌──────────────── Swift client (menu-bar app) ────────────────┐          │
│  │ Record/Stop · consent banner · stop dialog · History/Export │          │
│  │ Provider status · first-run permissions                     │          │
│  │ ScreenCaptureKit → me.m4a + them.m4a (+ meeting.json)       │          │
│  └──────────────┬──────────────────────────────▲───────────────┘          │
│        atomic move into inbox          HTTP 127.0.0.1:8765 (token)         │
│                 ▼                              │                           │
│  ~/Murmur-Data/inbox/ ──┐                      │                           │
│  ~/Murmur-Data/inbox/confidential/ ──┐         │                           │
│  Google Drive/Murmur/Inbox/ ◄── (Windows / other drops, synced)            │
│                          ▼  ▼         │         │                           │
│  ┌────────────── Python backend (LaunchAgent) ──┴────────────┐            │
│  │ watcher → job queue (FIFO, 1 worker)                       │            │
│  │   transcribe (mlx-whisper) → merge Me/Them                 │            │
│  │   summarize (provider router: openrouter | claude_cli |    │            │
│  │              local/ollama; confidential ⇒ local only)      │            │
│  │   render note (Jinja2) → vault  ·  .docx → Drive (client)  │            │
│  │ FastAPI: status, jobs, providers test, export              │            │
│  └────────────────────────────────────────────────────────────┘            │
│        │                          │                        │               │
│        ▼                          ▼                        ▼               │
│  ~/Murmur-Data/meetings/<id>/   MyVault/02-Areas/Meetings/  Google Drive/   │
│  (audio, transcript, meta)      (summary notes)             Clients/<C>/…  │
└────────────────────────────────────────────────────────────────────────────┘
          cloud calls (non-confidential only): OpenRouter API, `claude -p`
```

**Key idea:** the backend only knows that *audio files show up in an inbox*. The Swift recorder is one producer among several (Windows, voice memos, old files). That keeps the backend testable from day one (M1) with no UI.

## 2. Repository layout

The GitHub repo `Ashley2n/Murmur`, as a monorepo (layout below is the target; `backend/` uses uv's `src/` layout, so the package lives at `backend/src/murmur/`):

```
murmur/
├── README.md
├── client/                         # Xcode project, SwiftUI, macOS 15+
│   └── Murmur/
│       ├── MurmurApp.swift         # MenuBarExtra entry point
│       ├── Recording/
│       │   ├── Recorder.swift      # SCStream setup, start/stop
│       │   ├── TrackWriter.swift   # AVAssetWriter → AAC .m4a per track
│       │   └── Handoff.swift       # staging → inbox atomic move + sidecar
│       ├── UI/                     # MenuView, StopDialog, HistoryWindow, ProvidersView, FirstRun
│       ├── API/BackendClient.swift # typed client for the local API
│       └── Settings/
├── backend/                        # Python 3.12, uv
│   ├── pyproject.toml
│   ├── src/murmur/
│   │   ├── cli.py                  # `murmur serve | process | test-providers | doctor`
│   │   ├── config.py               # load + validate config.toml (pydantic)
│   │   ├── watcher.py              # watchdog on inbox folders, size-stable check
│   │   ├── jobs.py                 # queue, state machine, resume logic
│   │   ├── meeting.py              # meeting folder + meeting.json model
│   │   ├── transcribe.py           # mlx-whisper wrapper, numpy loudness gate, merge, echo dedupe
│   │   ├── summarize.py            # prompt build, JSON repair/validate, chunking (feature 14)
│   │   ├── providers/              # base.py, openrouter.py, ollama.py, claude_cli.py, router.py
│   │   ├── prompts/                # general.md, client-call.md, one-on-one.md, interview.md, lecture.md (package data)
│   │   ├── render.py               # Jinja2 note rendering, slugging, vault write
│   │   ├── export.py               # docx (pypandoc), pdf (WeasyPrint), md
│   │   ├── retention.py
│   │   ├── api.py                  # FastAPI app
│   │   └── logging.py
│   ├── templates/note.md.j2
│   └── tests/
├── scripts/
│   ├── install.sh                  # uv sync, LaunchAgent plist, keychain token, folder creation
│   └── com.murmur.backend.plist
└── docs/                           # canonical planning docs, scope (tickets) and specs (ADR-017)
```

Rewritten from scratch (the old Transcriber code is unavailable): the Whisper wrapper (→ `transcribe.py`, using `mlx-whisper`), prompt loading (→ `summarize.py`), the OpenRouter call and JSON parsing/repair (→ `providers/openrouter.py`, `summarize.py`), and the prompts (→ `prompts/general.md`).

Prompts ship inside the package as `murmur.prompts`, so `summarize.py` reads them with `importlib.resources.files("murmur.prompts")` and they work wherever the package is installed (`summarize.py`, `load_prompt_template`).

Runtime dependencies (`backend/pyproject.toml`): `mlx-whisper`, `numpy`, `pydantic`, `httpx` (OpenRouter calls), `keyring` (Keychain secrets), `pyyaml` (prompt frontmatter, `yaml.safe_load` only), `jinja2` (prompt bodies, `StrictUndefined`). Ask before adding a package not named here.

## 3. Swift client

### 3.1 Capture
- Use **ScreenCaptureKit** `SCStream` with `SCStreamConfiguration`:
  - `capturesAudio = true`
  - `captureMicrophone = true` (macOS 15+)
  - `excludesCurrentProcessAudio = true`
  - `sampleRate = 48000`, `channelCount = 1`
- SCStream needs a content filter even for audio, so give it the main display with the smallest video settings (2×2 px, 1 fps) and discard the video buffers.
- The two outputs, `.audio` (system → **Them**) and `.microphone` (**Me**), each feed their own `AVAssetWriter` (AAC, 64 kbps mono → about 30 MB/hour/track). Both writers start at the same host time, so the tracks are aligned.
- Fallback: if `captureMicrophone` is unavailable, record the mic with `AVAudioEngine` on the same clock reference.

### 3.2 Recording lifecycle
1. **Record:** create `~/Murmur-Data/staging/<meeting_id>/`, start the stream, show the consent banner (if enabled), and write a `recording.lock` file.
2. **During:** the menu shows the timer, 🔒 toggle and Stop. Writers flush every 10 s so a crash loses at most 10 s.
3. **Stop:** stop the stream, finalize both writers, show the stop dialog (60 s timeout → defaults).
4. **Handoff:** write `meeting.json` (sidecar), then `rename()` the staging folder into `inbox/` or `inbox/confidential/`. It's the same volume, so the move is atomic.
5. **Crash recovery:** at launch, any staging folder that still has `recording.lock` → offer "Process recovered recording".

### 3.3 Sidecar written by the client (`meeting.json`, initial)
```json
{
  "meeting_id": "2026-10-12_1430_a1b2",
  "source": "murmur-recorder",
  "started_at": "2026-10-12T14:30:05-05:00",
  "ended_at": "2026-10-12T15:12:40-05:00",
  "tracks": {"me": "me.m4a", "them": "them.m4a"},
  "title": null,
  "meeting_type": "client-call",
  "client": "Acme",
  "confidential": false,
  "consent": true
}
```

### 3.4 UI surfaces
- **Menu:** Record/Stop, 🔒 toggle, current job status, Providers (status + Test), History…, Settings…, Restart backend, Quit.
- **Stop dialog:** Title, Type, Client, 🔒, Consent.
- **History window (M4):** table of meetings (from `GET /meetings`) with actions: Open note, Show transcript, Re-summarize, Export…
- **First run:** permission checklist (Microphone; Screen & System Audio Recording), backend check, vault path picker.

## 4. Python backend

### 4.1 Process model
- A LaunchAgent (`~/Library/LaunchAgents/com.murmur.backend.plist`, `KeepAlive=true`) runs `murmur serve`.
- `serve` starts the FastAPI app (uvicorn, 127.0.0.1:8765), the watchdog observers and **one** worker thread consuming a FIFO queue.
- On startup the worker scans `meetings/*/meeting.json` for non-terminal states and re-queues them (resume).

### 4.2 Ingestion
- watchdog events on the three inbox paths. For a **folder** (client handoff), process it as one meeting. For a **loose file**, wait until its size is stable for 5 s, then create `meetings/<id>/` and move the file in as `audio.<ext>`.
- Video (`.mp4`, `.mov`, `.webm`) is kept as is and transcribed like audio: mlx-whisper's own `ffmpeg` decode keeps one mono 16 kHz audio channel, so there is no separate extraction step (spec 0001, FR-ING-02).
- Dedupe by SHA-256 of the audio, kept in `meetings/index.json`.
- The confidential flag comes from the sidecar, or from the source path being `inbox/confidential/`. **The path wins if they disagree** (fail-safe).

### 4.3 Job state machine
```
queued → transcribing → summarizing → writing → done
            │               │   ╲          │
            ▼               ▼    ╲         ▼
          failed          failed  waiting_provider (confidential + local down; retry every 10 min)
```
Each stage first checks for its output (`transcript.json`, `summary.json`, `note_path` in meta). If it's present and valid, the stage is skipped.

## 5. Local API

Base: `http://127.0.0.1:8765`, header `Authorization: Bearer <token>` (token stored in Keychain under service `murmur`, account `api`).

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Backend up, version, queue length |
| GET | `/jobs/current` | Active job id, stage, progress |
| GET | `/meetings?limit=50` | History list (id, date, title, type, client, status, confidential) |
| GET | `/meetings/{id}` | Full `meeting.json` |
| POST | `/meetings/{id}/retry` | Re-queue a failed or waiting meeting |
| POST | `/meetings/{id}/resummarize` | Body: `{type?, provider?}` |
| POST | `/meetings/{id}/export` | Body: `{format: md\|docx\|pdf, dest_dir}` → path |
| GET | `/providers` | Configured providers + last test result |
| POST | `/providers/test` | Test all (or `{name}`) → `[{name, ok, latency_ms, model, error?}]` |
| PUT | `/providers/default` | Body: `{name}` |
| GET | `/config/ui` | Clients list, meeting types, consent banner flag |

## 6. Transcription

### 6.1 Engine
`mlx-whisper` with `mlx-community/whisper-large-v3-turbo`, `word_timestamps=False`, language from config (`en`, or `auto`). The model is downloaded once to `~/.cache/huggingface`; after that there's no network use.

`murmur/transcribe.py` (spec 0001): `transcribe_audio_file(audio_path, transcription_settings)` returns a `Transcript`; `write_transcript_files(transcript, folder)` saves it atomically.

- **Decode once**: mlx-whisper's `load_audio` (ffmpeg, 16 kHz mono) decodes the file, and the same samples go to the gate and to Whisper.
- **Loudness gate** (before Whisper): fewer than 2.0 s of 30 ms frames louder than -45 dBFS → `TranscriptionFailed(reason="no_speech")`, and Whisper never runs. `large-v3-turbo` reports `no_speech_prob` 0.0 even on silence and transcribes it as "Thank you.", so loudness is the real silence check (FR-TRN-06, spec 0001 *Silence rule*). Uses `numpy`.
- **Segment filter** (after Whisper, a backstop for other configurable models): drop a segment when `no_speech_prob > 0.6` or its text is blank, then sort by `start`. Nothing left → `no_speech`. Either way silence never reaches the LLM. Other reasons: `audio_unreadable`, `ffmpeg_missing`, `model_unavailable`.
- **`Transcript` shape** (`transcript.json`, unknown keys rejected): `transcription_model`, `language` (detected or configured), `speaker_labels`, and `segments: [{start, end, text, speaker}]`, where `speaker` is `null` for single track and `"Me"` / `"Them"` after the merge (6.2).

### 6.2 Merge (two tracks)
1. Transcribe `me.m4a` and `them.m4a` separately → segment lists `[{start, end, text}]`.
2. Tag segments with `speaker = "Me" | "Them"`.
3. Run echo dedupe (6.3), then sort by `start`.
4. Coalesce consecutive segments from the same speaker separated by < 2 s.
5. Write `transcript.json` (segments) and `transcript.md`:
   ```
   **[00:03:12] Them:** Can you send the revised scope by Friday?
   **[00:03:18] Me:** Yes, I'll have it over Thursday.
   ```

### 6.3 Echo dedupe
Without headphones, the mic picks up call audio, so "Them" speech also shows up in the Me track. For each Me segment, find Them segments overlapping within ±1.5 s. If `rapidfuzz.ratio(me.text, them.text) ≥ 80`, drop the Me segment. Log how many were dropped. If more than 30% of Me segments are dropped, add `warnings: ["echo_heavy"]` to the meta and a callout in the note suggesting headphones.

### 6.4 Single track
Transcribe as is, with no speaker labels, and set `speaker_labels: false` in the meta. The prompt is told that speakers are unlabeled.

## 7. Summarization and providers

### 7.1 Provider interface
```python
class Provider(Protocol):
    name: str
    is_local: bool
    context_tokens: int                             # from config, sets the too_long budget (chunking: feature 14)
    max_output_tokens: int                          # from config, reply cap
    def complete(self, messages: list[Message], *, json_schema: dict, max_tokens: int) -> Completion: ...
```

`Message` has `role` (`user` or `assistant`, no `system`) and `content`; the whole prompt goes as one user message. `Completion` carries `text`, `model`, `input_tokens`, `output_tokens` and `cost_usd`, the run facts that go into `Summary`. Failures raise one `ProviderError` with a `reason` code. Source: `providers/base.py` (`Provider`, `Message`, `Completion`, `ProviderError`). `health()` (tiny prompt "Reply with OK", timeout 20 s) arrives with feature 15.

| Provider | Transport | Notes |
|---|---|---|
| `openrouter` | HTTPS `POST /api/v1/chat/completions` (httpx) | Key in Keychain (`murmur/openrouter`). `response_format: json_schema` (non-strict) from the prompt's content model (`summarize.py`, `inline_schema_refs`). Default provider. |
| `local` | Ollama HTTP `127.0.0.1:11434/api/chat` | `format: "json"`, `options.num_ctx` from config. Model chosen at M3 based on RAM (≈7–8B for 16 GB, ≈14B for 24 GB). `is_local=True`. |
| `claude_cli` | subprocess `claude -p --output-format json` with the prompt on stdin | Uses the logged-in Claude subscription; counts against its usage limits. Health check also detects "not logged in". Optional (M4). |

### 7.2 Router
```
candidates = [local] if meeting.confidential else [default] + fallback_order (deduped)
for p in candidates:
    if confidential and not p.is_local: continue          # belt and braces
    if not p.health_cached(ttl=300).ok: continue
    try: return p.complete(...) with retry(429/5xx/timeout, max_attempts, exp backoff)
    except PermanentError: continue
if confidential: state = waiting_provider
else: state = failed(stage="summarizing")
```
The provider and model actually used go into the meta and the note frontmatter.

### 7.3 Prompt templates (`prompts/<type>.md`)
Each template is a Markdown file with YAML frontmatter. The frontmatter declares **sections**, the note renderer is generic, and adding a type means adding a file.

```markdown
---
id: client-call
name: Client call
version: 1
sections:
  - {key: summary,          heading: Summary,               kind: text}
  - {key: key_points,       heading: Key points,            kind: bullets}
  - {key: requirements,     heading: Requirements & asks,   kind: bullets}
  - {key: scope_changes,    heading: Scope changes,         kind: bullets}
  - {key: decisions,        heading: Decisions,             kind: bullets}
  - {key: my_actions,       heading: My action items,       kind: tasks}
  - {key: their_actions,    heading: Their action items / waiting on, kind: bullets}
  - {key: next_deliverable, heading: Next deliverable,      kind: text}
  - {key: open_questions,   heading: Open questions,        kind: bullets}
---
You are a precise meeting note-taker. The transcript labels lines "Me" (the user) and "Them" (everyone else) {{ "— labels unavailable; infer owners cautiously" if not speaker_labels }}.
Return ONLY a JSON object with keys: title (≤8 words), {{ section_keys }}.
- text → string; bullets → array of strings; tasks → array of {task, due?}.
- Only include facts stated in the transcript. Empty arrays are fine.
Meeting type: {{ name }}. Date: {{ date }}. Client: {{ client or "n/a" }}.

Transcript:
{{ transcript }}
```

Shipped types: `general` (M1), plus `client-call`, `one-on-one` (feedback received, advice, personal follow-ups), `interview` (questions asked, how I answered, impressions, next steps) and `lecture` (key concepts, terms, study outline, no action items) in M4.

### 7.4 Long transcripts
Count tokens with `len(text)/4` as an approximation, over all message text, before each provider call. The budget is `context_tokens − max_output_tokens − 1000`. Until feature 14 adds chunking, a call over the budget fails the stage with `too_long` (spec 0002 AC-11). With feature 14, an over-budget transcript is chunked instead:
1. **Map:** split on segment boundaries into chunks of about 60% of the budget with a 1-minute overlap, and ask for the same JSON per chunk.
2. **Reduce:** send the per-chunk JSONs together and ask for one merged, deduplicated JSON.

This matters mainly for the local model.

### 7.5 JSON hardening
Strip code fences and anything outside the outermost `{…}`, then `json.loads`, then validate against a pydantic model built from the template's `sections`. On failure, send one follow-up turn: "Your previous reply was not valid JSON for this schema; return only the JSON." If that fails too, save `raw_response.txt` and fail the stage.

## 8. Output

### 8.1 Vault note
- Path: `<vault>/02-Areas/Meetings/YYYY-MM-DD-<slug>.md` (kebab-case ASCII slug from the title, ≤ 60 chars, `meeting` if empty; collision suffixes `-2` … `-99`, then the stage fails with `name_collision`). Spec 0005 AC-1, AC-2.
- Template (`templates/note.md.j2`) renders:
```markdown
---
title: Acme Q4 Scope Review
type: meeting
status: done
tags: [meeting, meeting/client-call]
aliases: []
created: 2026-10-12
source: murmur
related: []
meeting_id: 2026-10-12_1430_a1b2
meeting_type: client-call
duration: 42m
client: Acme
confidential: false
consent: null
provider: openrouter
model: <openrouter-model-id>
prompt_version: client-call@1
---

## Summary

…

## Decisions

None.

## My action items

- [ ] Send revised scope (due: Thu) #meeting

…

---

Transcript: [transcript.md](file:///Users/aa/Murmur-Data/meetings/2026-10-12_1430_a1b2/transcript.md)
```
- Frontmatter is written by `yaml.safe_dump` (not the template), so strings are quoted only when YAML needs it and `tags` stays in flow style (`[meeting, meeting/<type>]`). `consent` is `null` on every M1 note (nobody was asked); M2 passes the stop dialog's answer. Spec 0005 AC-3.
- One `## <heading>` per section of the prompt template, in its order; a section with nothing in it renders `None.` Spec 0005 AC-4.
- "My action items" render as `- [ ] <task> (due: <due>) #meeting` (no `(due: …)` when there is none), so a task query finds them. Spec 0005 AC-5.
- Every model string in the body is escaped (`escape_model_text`): backslash first, `&` and `<` as entities, a `\` before backticks, `[`, `#`, `$`, `%%`, `::` and Markdown block markers at a line start, then before every `|` (no tables) and before the `:` of `scheme://` and the `.` of a word-start `www.` (no bare-URL autolinks). Meeting text can never become a tag, link, embed, HTML, callout, table or Dataview code. Frontmatter values are not escaped (YAML quoting covers them). Spec 0005 AC-16.
- There is always an empty line before the `---` above the transcript link (a `---` right under text would make that text a heading). Spec 0005 AC-6.
- If `confidential: true`, add a `> [!warning] Confidential` callout at the top.
- If `README.md` is missing from the meetings folder, it is created first: frontmatter `type: folder-readme`, `folder: <vault_meetings_subdir>`, `created: <today>`, then `## Purpose` ("Meeting notes written by Murmur, one per recording.") and `## Context` ("Files are named YYYY-MM-DD-<title>.md. Murmur never overwrites a note, so edit them freely. Transcripts stay in the meeting folder under Murmur's data folder."). Spec 0005 AC-8.
- Writes never overwrite: the note goes to a hidden `.<meeting_id>.md.tmp` in the same folder, then `os.link` gives it its final name (a name that already exists raises `FileExistsError` and the next suffix is tried; `rename` would replace it), then the `.tmp` is deleted. A note with the same `meeting_id` on the same date is reused instead of written again. Spec 0005 AC-2, AC-9, AC-10.

### 8.2 Google Drive (M4)
When `client` is set: `pypandoc.convert_text(note_body, "docx")` → `<Drive>/Clients/<Client>/Meeting-Notes/YYYY-MM-DD-<slug>.docx`. Frontmatter is converted to a small header table (date, type, duration, confidential). Drive for Desktop uploads it.

### 8.3 Manual export (M4)
`md` (copy), `docx` (pandoc), `pdf` (Markdown → HTML → WeasyPrint).

## 9. Data layout and configuration

```
~/Murmur-Data/                       # NOT inside any synced folder (validated at startup)
├── config.toml
├── inbox/                           # local drops + client handoffs
│   └── confidential/
├── staging/                         # client in-progress recordings
├── meetings/
│   ├── index.json                   # sha256 → meeting_id
│   └── 2026-10-12_1430_a1b2/
│       ├── me.m4a, them.m4a         # or audio.<ext>; deleted after 30 days
│       ├── meeting.json             # sidecar + state, timings, models, warnings
│       ├── transcript.json, transcript.md
│       ├── summary.json             # validated LLM output
│       ├── raw_response.txt         # only on failure
│       └── note-v1.md …             # previous versions after re-summarize
└── logs/murmur.log                  # JSON lines, rotated daily
```

`meeting.json` (after processing) adds:
`status`, `stage_timings`, `duration_s`, `size_bytes`, `speaker_labels`, `transcription_model`, `provider`, `model`, `prompt_version`, `note_path`, `drive_path`, `error {stage,message,attempts,at}`, `warnings[]`, `audio_deleted_at`.

```toml
# ~/Murmur-Data/config.toml
[paths]
vault = "/Users/aa/Documents/03-Resources/MyVault"
vault_meetings_subdir = "02-Areas/Meetings"
data_root = "~/Murmur-Data"
synced_inbox = "~/Library/CloudStorage/GoogleDrive-<account>/My Drive/Murmur/Inbox"
drive_clients_root = "~/Library/CloudStorage/GoogleDrive-<account>/My Drive/Clients"

[transcription]
model = "mlx-community/whisper-large-v3-turbo"
language = "en"

[providers]
default = "openrouter"
fallback_order = ["claude_cli", "local"]

[providers.openrouter]
model = "openrouter/free"               # ADR-018: free models until M1 works end to end, then try anthropic/claude-haiku-5.5 (ADR-016)
context_tokens = 200000
timeout_s = 120                         # read timeout per request, seconds
max_output_tokens = 8000                # reply cap sent as max_tokens; also subtracted from the too_long budget (context_tokens - this - 1000)

[providers.local]
model = "qwen2.5:7b-instruct"           # pick at M3 based on RAM
context_tokens = 16384

[providers.claude_cli]
enabled = false                         # M4
context_tokens = 200000

[retry]
max_attempts = 3
base_delay_s = 2

[retention]
audio_days = 30

[ui]
consent_banner = true
clients = ["Acme", "Personal Client B"]
```

## 10. Security and privacy
- Secrets live in the Keychain (`keyring`): the OpenRouter key and the API token. `murmur doctor` checks that no secrets appear in config or logs.
- The API is loopback-only and requires the token.
- Cloud providers receive transcript **text** only, never audio.
- Confidential enforcement happens in three places: ingest (the path wins), the router (local-only filter), and an M3 offline acceptance test.
- Logs never contain transcript text, only ids, stages, timings and errors.

## 11. Testing
- **Unit tests:** merge and echo dedupe (fixture segment lists), JSON repair, router (confidential never reaches a cloud provider), slug/collision, config validation (rejects synced data_root).
- **Fixtures:** 2-minute two-track sample (with and without headphones), 30 s silence, a 2-hour single track (chunking), a .mp4.
- **Integration:** `murmur process fixtures/two-track/` with a fake provider → golden note.
- **Acceptance per milestone:** see [PRD](prd.md) §8; M3 is run with Wi-Fi off.

## 12. Open items
1. ~~Locate the Transcriber Python scripts and prompts.~~ Resolved 2026-10-14: code unavailable; M1 is rewritten from scratch.
2. ~~Confirm the macOS version and RAM.~~ Resolved 2026-10-14: macOS 27.0.1, 16 GB RAM.
3. Pick the OpenRouter default model and the local model, and record both in a new ADR.
4. Confirm Google Drive for Desktop paths after installing it.
5. Decide whether to sign and notarize the client, or run unsigned from Xcode for personal use. Unsigned is fine for now; permissions are tied to the build, so they may need re-granting after rebuilds.
