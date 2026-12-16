# Architecture Decision Records: Murmur

Status: draft
Checked against: scope.md, specs none (2026-11-22)

> Moved from the vault (`MyVault/01-Projects/Personal-Projects/Murmur/Docs/adr.md`, created 2026-10-12) on 2026-11-22. This repo copy is canonical, see [ADR-017](adr.md#adr-017-planning-docs-and-tickets-live-in-the-repo).

## Summary
> Architecture decisions for Murmur, e.g. replacing the n8n pipeline and using a Swift client plus a Python backend.

Each ADR follows: Context → Decision → Alternatives considered → Consequences. All are **Accepted, 2026-10-12** unless noted. To change one, add a new ADR that supersedes it.

---

## ADR-001: Replace the n8n pipeline with a custom app (Murmur)

**Context**: Transcriber reached ~70% as OBS → n8n → Python/Whisper → OpenRouter → Obsidian. It was built on Windows (`C:\Transcriber\…`, file-lock retries, Execute Command nodes). Calls have since moved ~80% to a Mac, and n8n made custom behavior (two-track merge, confidential routing, a UI) awkward. Remaining Transcriber work was mostly plumbing: paths, error handling, Docker.

**Decision**: Start a new project, **Murmur**, with custom code. Archive Transcriber unchanged to `99-Archive/Transcriber/`. Port its working Python logic (Whisper wrapper, prompt loading, OpenRouter call, JSON repair) and prompts.

**Alternatives considered**: Port the n8n workflow to macOS. This keeps the visual workflow but still needs Python for everything substantive, keeps n8n's overhead, and gives no native recording or UI. Renaming Transcriber in place mixes obsolete Windows/n8n docs with the new plan.

**Consequences**: Full control over behavior and UX; n8n, OBS and Docker drop out. Some sunk work in n8n wiring is discarded, but the hard-won logic carries over.

---

## ADR-002: Native Swift menu-bar client + Python backend service

**Context**: Recording system audio and the mic on macOS without virtual devices requires ScreenCaptureKit, which is a first-class Swift/Objective-C API. The pipeline (Whisper, LLM calls, file handling) is easiest in Python, where the existing code already lives.

**Decision**: Two processes. A **Swift/SwiftUI menu-bar client** handles recording and all UI. A **Python backend** runs as a LaunchAgent and handles the pipeline. They are joined by an inbox folder (audio handoff) and a loopback HTTP API (status, providers, export).

**Alternatives considered**: All Python (rumps + PyObjC for ScreenCaptureKit): one language, but system-audio capture through PyObjC is fragile and poorly documented. All Swift: one process, but it means rewriting working Python and losing the Python ML and pandoc ecosystem. Electron/Tauri: heavy for a menu-bar utility and still needs native capture code.

**Consequences**: Two languages and two build steps. The backend is fully testable without the UI, and M1 delivers value before any Swift exists. The API contract must be versioned informally (`/health` returns `version`).

---

## ADR-003: Manual Record/Stop from the menu bar (no auto-detect)

**Context**: Recording could start automatically when Zoom, Meet or Teams grabs the mic, or manually.

**Decision**: Manual Record/Stop via the menu bar and a global hotkey for the MVP.

**Alternatives considered**: Auto-detect mic use by call apps. It's convenient, but detection is brittle (browser-based Meet, false positives from other mic users) and raises the risk of recording without noticing. Keeping OBS: an extra app to run and configure, and the setup Murmur was meant to replace.

**Consequences**: The user must remember to press Record. The consent reminder (ADR-012) naturally attaches to that moment. Auto-detect stays on the "later" list.

---

## ADR-004: Recording is Mac-only; everything else enters through an inbox folder

**Context**: Fewer than 10% of calls happen on Windows. Building a second native recorder would roughly double the capture work.

**Decision**: Only the Mac records. Any audio file dropped into an inbox folder is processed the same way, regardless of where it came from. The Swift recorder is simply one producer that writes into the inbox.

**Alternatives considered**: A cross-platform recorder, which has a high cost for low usage. No Windows support, which would leave those calls with no path at all.

**Consequences**: Windows recordings are single-track, so they get no Me/Them labels. Voice memos, Zoom cloud downloads and old files also work at no extra cost.

---

## ADR-005: All processing runs on the M4 Mac; Windows drops arrive via a cloud-synced inbox

**Context**: Processing could run on each machine, on the Mac only, or on a server (e.g. Oracle Cloud, from the old Overview).

**Decision**: Only the M4 MacBook Air processes. Remote drops go into `Google Drive/Murmur/Inbox/` (Drive for Desktop), which the Mac watches. Confidential material never uses this synced inbox.

**Alternatives considered**: Processing on both machines: two installs and configs, slow CPU Whisper on Windows, and two writers into the vault. An always-on server: hosting overhead, no Apple-Silicon acceleration, and audio leaves the house.

**Consequences**: One install and one config. Windows recordings wait until the Mac is awake. Google Drive for Desktop becomes a dependency (it is also needed for ADR-010).

---

## ADR-006: Two-track capture gives Me/Them labels instead of diarization

**Context**: Owner attribution ("you agreed to…" vs "they'll send…") makes action items useful. Full diarization (pyannote etc.) needs extra models, a Hugging Face token and more compute, and is error-prone.

**Decision**: Record the mic and system audio as separate tracks, transcribe each, and merge by timestamp with labels **Me** and **Them**. Run an echo-dedupe pass to drop mic segments that repeat call audio picked up from the speakers.

**Alternatives considered**: No labels: simplest, but weak action-item attribution. Per-speaker diarization: deferred to "later".

**Consequences**: Reliable labels at almost no cost. Transcription runs twice (once per track), which is still well within budget on M4. Using speakers instead of headphones can cause echo; the dedupe mitigates it, and the note warns when echo is heavy. Single-track inputs fall back to unlabeled text.

---

## ADR-007: On-device transcription with mlx-whisper

**Context**: Transcriber used `openai-whisper` (PyTorch, CPU on Windows). The M4 has a GPU and unified memory that MLX uses natively.

**Decision**: `mlx-whisper` with `whisper-large-v3-turbo` by default, configurable.

**Alternatives considered**: whisper.cpp (also fast on Metal, but a C++ binary to manage and less pleasant to call from Python); openai-whisper (slow on Mac); cloud speech-to-text APIs (cost, and audio leaves the device, which conflicts with confidential mode).

**Consequences**: Fast, free, private transcription. The backend can't run in Docker on macOS, because containers don't get access to the Mac GPU (see ADR-013). The model is downloaded once (~1.6 GB).

---

## ADR-008: Pluggable summary providers with health checks and a fallback chain

**Context**: The user wants to switch between OpenRouter (existing, flexible), their Claude subscription (quick, already paid for) and a local model (private), and to see whether each one is responding.

**Decision**: One `Provider` interface with three implementations: `openrouter` (default, M1), `local` via Ollama (M3) and `claude_cli` via `claude -p` using the logged-in subscription (M4, optional). Models come from config. **Test providers** checks all of them on demand, and each job health-checks its provider (5-minute cache). Non-confidential jobs fall back through `fallback_order`.

**Alternatives considered**: OpenRouter only: simplest, but no privacy option and no use of the subscription. Calling the Claude API directly: needs a separate API key and billing; OpenRouter already covers Claude models via API.

**Consequences**: Flexible and resilient. The note records which provider and model were used. The `claude_cli` provider depends on Claude Code's non-interactive mode and counts against subscription usage limits. If its terms or behavior change, it can be disabled without affecting anything else.

---

## ADR-009: Confidential mode is enforced local-only processing

**Context**: Some client meetings are confidential. A "prefer local" setting is not enough; the guarantee has to hold even when things fail.

**Decision**: Meetings flagged 🔒 (in the client, or by being dropped into `inbox/confidential/`) are summarized **only** by the local provider. There is **never** a cloud fallback. If the local model is down, the job waits (`waiting_provider`) and the user is notified. Confidential files never touch synced folders. The finished note **may** go to the vault (private, private GitHub repo) and to Drive, marked `confidential: true`.

**Alternatives considered**: Soft preference with cloud fallback (rejected: it defeats the purpose). Keeping confidential notes out of the vault (rejected by the user: the vault is personal, and only summaries go there).

**Consequences**: Confidential summaries are somewhat lower quality (smaller model, chunked). Enforcement is tested offline at M3. When the ingest path and the sidecar disagree, the confidential flag errs toward confidential.

---

## ADR-010: Storage split — summaries in the vault, everything else in `~/Murmur-Data`, no database

**Context**: The old plan embedded full transcripts in the note. The user wants only summaries in the vault. Raw audio is large; transcripts are small and useful for re-summarizing later.

**Decision**: Each meeting gets a folder `~/Murmur-Data/meetings/<id>/` holding audio, transcript (md + json), `summary.json`, `meeting.json` (state and metadata) and logs. The vault note links to the transcript by `file://`. Audio is deleted after 30 days; transcripts and metadata are kept indefinitely. No database: per-meeting JSON plus a small hash index.

**Alternatives considered**: SQLite/Postgres: unnecessary for one user at about 30 meetings a month (the old plan's Postgres and Redis were Docker-era carryovers). Transcripts in the vault: they bloat the vault and its git history.

**Consequences**: Simple, inspectable and crash-resumable (each stage checks for its own output file). The `file://` transcript link only works on the Mac. Search across meetings relies on the vault notes for now.

---

## ADR-011: Vault notes in `02-Areas/Meetings/`; client copies as .docx via Google Drive for Desktop

**Context**: Notes default to the vault. Personal-client notes also belong in Google Drive. Clients rarely edit them, and the content is the same.

**Decision**: Vault: `02-Areas/Meetings/YYYY-MM-DD-<slug>.md` with vault-convention frontmatter plus meeting fields. "My action items" are checkboxes. When a client is set, the same content goes as a .docx (pandoc) to `Google Drive/Clients/<Client>/Meeting-Notes/`, written to the Drive for Desktop folder. A manual Export (md/docx/pdf) is available from History.

**Alternatives considered**: The Google Drive API: OAuth setup, tokens and quotas for no real benefit to one user. Native Google Docs: needs the API. A separate client-facing version: not needed, since clients rarely touch the notes.

**Consequences**: Zero auth code for Drive. Drive for Desktop must be installed and running for the upload to happen (the file waits locally until then). Automatic project tags on action items (for the Dashboard) are deferred.

---

## ADR-012: Consent reminder and recorded consent flag

**Context**: Recording laws vary, and Illinois and several other states require all-party consent. A personal tool still needs a habit-forming nudge and a record. (Not legal advice.)

**Decision**: A non-blocking reminder banner appears when Record is pressed (on by default, can be switched off). The stop dialog has a "Consent given" checkbox, stored as `consent` in the metadata and note frontmatter.

**Alternatives considered**: Blocking confirmation before recording (adds friction at the worst moment). Nothing (leaves no record).

**Consequences**: Minimal friction, and every note carries an auditable consent field.

---

## ADR-013: No Docker; LaunchAgent + install script

**Context**: Transcriber's MVP target was `docker compose up` with n8n, Postgres, Whisper and Redis. Docker on macOS can't use the Apple GPU (Metal/MLX), and n8n, Postgres and Redis are gone (ADR-001, ADR-010).

**Decision**: The backend is a `uv`-managed Python project run by a user LaunchAgent (`KeepAlive`, starts at login). `scripts/install.sh` creates folders, installs dependencies, writes the plist and generates the Keychain API token.

**Alternatives considered**: Docker for the non-GPU parts plus native Whisper: two runtimes for no benefit.

**Consequences**: Simple, native and fast. Setup is Mac-specific, which is acceptable because processing is Mac-only (ADR-005).

---

## ADR-014: Meeting types as prompt templates with declared sections; LLM returns JSON

**Context**: Different meetings need different notes (client call, 1:1, interview, lecture). Transcriber already loaded prompt templates and parsed JSON.

**Decision**: Each type is one file in `prompts/` with YAML frontmatter declaring `id`, `version` and an ordered `sections` list (`text` | `bullets` | `tasks`). The LLM returns JSON for those keys plus a `title`. A single generic Jinja2 template renders any type into Markdown. `prompt_version` is stamped on every note. Ships with General (M1), plus Client call, 1:1/mentoring, Interview and Lecture/webinar (M4).

**Alternatives considered**: Asking the LLM to write the Markdown directly: inconsistent formatting, and it can't be validated. A Python class per meeting type: adding a type would mean changing code.

**Consequences**: Consistent, validated output; adding a type means adding a file. JSON repair and validation (with one corrective retry) are required, especially for local models.

---

## ADR-015: Milestone-based delivery (M1 → M4), backend first

**Context**: Originally a weekend build; now worked through during the week with no hard deadline.

**Decision**: M1 backend end to end (file → note) · M2 Swift recorder · M3 confidential mode + local provider + health checks · M4 v1.1 extras. Each milestone ends in something usable.

**Alternatives considered**: UI first: nothing is usable until the whole pipeline exists.

**Consequences**: Windows and dropped-file processing works after M1. Confidential mode arrives before the nice-to-haves because it is a safety rule, not a feature.

---

## ADR-016: OpenRouter and Ollama model choice

**Status**: OpenRouter part Accepted, 2026-11-22 (Ashley, in an `/architect` session, spec [0002](specs/0002-summarize-openrouter/index.md)); deferred by [ADR-018](#adr-018-build-m1-on-openrouters-free-models-router), 2026-12-12; now the backup, not the default, by [ADR-019](#adr-019-claude-subscription-is-the-default-summary-connection), 2026-12-15. Local model part still reserved, needed before M3.

**Context**: M1.3 needs a default OpenRouter model for meeting summaries. Budget: under $5/month at ~30 meetings (NFR-09), typically 10k to 30k input tokens and ~1.5k output tokens per meeting. Faithful, factual summaries and reliable JSON matter most. The model lives in config (FR-PRV-02), so this is a default, not a lock in.

**Decision**: `anthropic/claude-haiku-5.5` as `[providers.openrouter] model`. Slug and price are confirmed on openrouter.ai, and proven by the `real_network` test, before use (spec 0002 build task 1).

**Alternatives considered**: Claude Sonnet 5.5 (best quality, ~$2.25/month, close to the cap on long meetings, the upgrade path). Gemini 3.8 Flash (cheap; context and JSON support unverified). DeepSeek V4 Flash (cheapest; data policy unchecked for client text). Qwen3.8 Flash (cheap; details unverified). Comparison table in [spec 0002 rationale](specs/0002-summarize-openrouter/rationale.md).

**Consequences**: About $0.11 to $1.13 a month (the price sources conflict), so at least 4x headroom for retries and summarizing again. If summaries feel thin, switch to Sonnet 5.5 in `config.toml`; no code changes.

---

## ADR-017: Planning docs and tickets live in the repo

**Status**: Accepted, 2026-11-22 (Ashley, in a Claude Code session). Supersedes the line in [SDD](sdd.md) §2 that said "canonical docs live in the vault; repo README links to them".

**Context**: The PRD, SRS, design and ADRs lived in the vault (`01-Projects/Personal-Projects/Murmur/Docs/`), and tasks lived in that folder's README so the Obsidian dashboard could count them. The dev-workflow skills (`/scope`, `/architect`, `/develop`, `/project-docs`, `/check`) only read the repo's `docs/` folder, so they could not see the plan.

**Decision**: The repo's `docs/` is canonical: `prd.md`, `srs.md`, `sdd.md` (renamed from `design.md`, because `/project-docs` looks for that name) and this file. Tickets live only in `docs/scope/scope.md` (one feature per ticket, ticked by the workflow skills). Per-feature design goes in `docs/specs/NNNN-*.md` from `/architect`. The vault keeps a folder README that points here, and the Murmur dashboard tab is removed.

**Alternatives considered**: Copying into the repo and keeping both: the copies drift. Keeping the vault canonical: the skills can't read it. Mirroring tickets into the vault README for the dashboard: a second list to keep in sync (Ashley chose scope only). GitHub Issues: a third place, and it needs the repo pushed.

**Consequences**: One source of truth, versioned with the code. Murmur no longer shows on the Obsidian dashboard. Obsidian wikilinks became normal Markdown links. Project-level decisions stay in this file. Per-feature decisions go in `docs/specs/`, so no separate `docs/decisions.md` is needed.

---

## ADR-018: Build M1 on OpenRouter's Free Models Router

**Status**: Superseded by [ADR-019](#adr-019-claude-subscription-is-the-default-summary-connection), 2026-12-15. Was Accepted, 2026-12-12 (Ashley, in a Claude Code session; switch point chosen 2026-12-13). Defers the OpenRouter part of [ADR-016](#adr-016-openrouter-and-ollama-model-choice) until M1 works end to end.

**Context**: Features 4 to 9 will send many test summaries while the pipeline is being built. Ashley wants that to cost nothing. OpenRouter offers `openrouter/free`, which picks a free model at random for each request, choosing only from models that support what the request needs ([Free Models Router](https://openrouter.ai/docs/guides/routing/routers/free-router)). The `real_network` test passed with it on 2026-12-12, but took 6 min 44 s; the Haiku run took seconds.

**Decision**: `[providers.openrouter] model = "openrouter/free"` in `config.toml` and `config.example.toml` until M1's *Done when* passes end to end (scope feature 9 done). Then try `anthropic/claude-haiku-5.5` (ADR-016) and record the outcome as a new ADR.

**Alternatives considered**: `anthropic/claude-haiku-5.5` now (ADR-016; fixed model and steady JSON, but costs money during the build). `openrouter/auto` (picks paid models per request; cost varies). One fixed `:free` model, such as `meta-llama/llama-3.2-3b-instruct:free` (a model we choose, but it can disappear from the free list; [free variant](https://openrouter.ai/docs/guides/routing/model-variants/free)). Switching when feature 4 is done (Ashley chose M1 end to end instead).

**Consequences**: No cost during the build. Free models are limited to 50 requests a day, or 1000 after buying $10 of credits ([FAQ](https://openrouter.ai/docs/faq)). A different model may answer each time, so summary quality and JSON reliability vary; spec 0002 milestone 3 (JSON repair, corrective turn, retries) carries that load. `Summary.model` records which model answered. A free model's context window may be smaller than `context_tokens = 200000`, so long transcripts can fail until chunking (FR-SUM-03, feature 14). **Privacy**: free providers may log or train on prompts unless training is turned off in [OpenRouter privacy settings](https://openrouter.ai/settings/privacy) ([provider logging](https://openrouter.ai/docs/guides/privacy/provider-logging)). Transcripts hold other people's words, so turn that setting off, and use test recordings rather than client meetings until the switch. Confidential meetings are unaffected: they never reach a cloud provider (ADR-009).

---

## ADR-019: Claude subscription is the default summary connection

**Status**: Accepted, 2026-12-15 (Ashley, in an `/architect` session, spec [0007](specs/0007-model-connections/index.md)). Replaces [ADR-018](#adr-018-build-m1-on-openrouters-free-models-router). Moves `claude_cli` from M4 to M1 ([ADR-008](#adr-008-pluggable-summary-providers-with-health-checks-and-a-fallback-chain)). Takes effect when scope feature 17 is built.

**Context**: `openrouter/free` picks a different model for each request. On 2026-12-15, 3 of 7 summaries were cut off and failed. The Claude subscription passed 4 of 4 on the same recording in 3 to 5 seconds. Feature 9 will run Murmur with nobody watching, so the default has to be dependable.

**Decision**: `claude_cli` with model `sonnet` is the default. OpenRouter with `anthropic/claude-haiku-5.5` (ADR-016) is the backup, switched to by hand until feature 15. Any service that speaks the OpenAI format can be added in `config.toml`. Client meetings may be sent once "allow model improvement" is turned off in Claude's privacy settings. Confidential meetings never go to any of these connections, including a `localhost` address (ADR-009).

**Alternatives considered**: Paid Haiku as the default (no new code, but a new bill and an unused subscription). Keeping `openrouter/free` (not dependable). The direct Claude API (a separate bill for models OpenRouter already offers). Comparison in [spec 0007 rationale](specs/0007-model-connections/rationale.md).

**Consequences**: No extra bill, and summaries in seconds. Summaries now share the Pro plan limits with Ashley's own Claude Code use, and stop if the login lapses or the command changes. With training off, Anthropic keeps the data for 30 days ([data usage](https://code.claude.com/docs/en/data-usage)). Anthropic's terms say plan limits assume ordinary individual use and do not mention personal scripts ([legal and compliance](https://code.claude.com/docs/en/legal-and-compliance)); if that changes, switch `default` in the config.
