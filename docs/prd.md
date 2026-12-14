# PRD: Murmur

Status: draft
Checked against: scope.md, specs none (2026-11-22)

> Moved from the vault (`MyVault/01-Projects/Personal-Projects/Murmur/Docs/prd.md`, created 2026-10-12) on 2026-11-22. This repo copy is canonical, see [ADR-017](adr.md#adr-017-planning-docs-and-tickets-live-in-the-repo).

## Summary
> Product requirements for Murmur, a macOS menu-bar app that records meetings, transcribes on-device and writes vault notes; replaces Transcriber.

## 1. Summary

Murmur is a personal macOS menu-bar app that records meetings, transcribes them on-device, and turns them into structured, searchable notes. Notes land in the Obsidian vault by default. For client meetings, Murmur also drops a .docx copy into Google Drive. A confidential mode guarantees that sensitive meetings never leave the Mac.

It replaces **Transcriber** (archived), an OBS → n8n → Whisper → OpenRouter pipeline built on Windows. Most calls now happen on a MacBook Air, and the n8n approach was hard to customize.

## 2. Problem

1. **Notes are manual or missing.** After a call, decisions and action items live only in memory.
2. **The old pipeline is in the wrong place.** Transcriber is tied to Windows paths, OBS and n8n, but about 80% of calls are now on a Mac.
3. **One-size output.** Every meeting gets the same summary, whether it's a client call, an interview or a lecture.
4. **No privacy boundary.** Some meetings are confidential, and nothing guarantees their audio and text stay local.
5. **Client notes need a second home.** Personal-client notes are organized in Google Drive, not just the vault.

## 3. Goals

- **G1.** One click to start and stop recording on the Mac. No OBS and no audio-routing setup.
- **G2.** Every recording becomes a vault note automatically, with no manual steps after Stop.
- **G3.** Transcripts show **Me vs Them**, so action items can be attributed.
- **G4.** Switchable AI providers (OpenRouter, Claude subscription, local model) with a visible health check.
- **G5.** Confidential meetings are processed **only** on-device. This is enforced, not optional.
- **G6.** Client meetings are also exported as .docx to the right Google Drive client folder.
- **G7.** Cost stays at a few dollars a month (cloud LLM calls only; transcription is free and local).

### Non-goals (for now)

- Recording on Windows. Windows recordings go through the inbox folder instead.
- Auto-detecting that a call has started.
- Labeling each individual speaker (diarization) beyond Me/Them.
- Semantic search, embeddings, RAG, dashboards, multi-user use, mobile, Docker or Kubernetes.
- Calendar integration.

## 4. User

One user (Ashley), with three machines and situations:

| Context | Share | How audio gets in |
|---|---|---|
| Calls on the M4 MacBook Air (Zoom / Meet / Teams / anything) | ~80% | Murmur menu-bar recorder |
| Calls on the Windows machine | <10% | Record any way, drop the file into the synced inbox |
| Other audio (voice memos, cloud recordings, old files) | remainder | Drop into the inbox |

Meeting types: general, client calls, 1:1 / mentoring, interviews (job search), lectures / webinars. Some client meetings are confidential.

## 5. Core user flows

### 5.1 Record a call on the Mac
1. Click the Murmur menu-bar icon → **Record**. Optionally turn on 🔒 **Confidential** first.
2. A banner appears for about 5 seconds: *"Reminder: let everyone know this call is being recorded."*
3. The icon shows a timer while recording. Your mic and the call audio are recorded as two separate tracks.
4. Click **Stop**. The stop dialog asks for: Title (optional; AI-generated if blank), Meeting type, Client (optional), 🔒 Confidential, ☑ Consent given.
5. Murmur processes in the background and shows a notification when the note is ready. Clicking it opens the note in Obsidian.

### 5.2 Process a recording from elsewhere
1. Drop an audio file into `Google Drive/Murmur/Inbox/` (synced) or `~/Murmur-Data/inbox/` (local).
2. The Mac picks it up and processes it with default settings (General type, no client, not confidential, single track with no Me/Them labels).
3. Files that need confidential handling go into `~/Murmur-Data/inbox/confidential/`. This is local only and never in a synced folder.

### 5.3 Check and switch AI providers
1. Menu-bar → **Providers** shows each configured provider with ✅/❌ and response time from its last test.
2. **Test providers** sends a tiny prompt to each provider now.
3. Choose the default provider for non-confidential meetings. Confidential meetings always use the local model.

### 5.4 Find or export a past meeting
1. Menu-bar → **History** lists meetings: date, title, type, client, status, 🔒.
2. Select one → **Open note**, **Show transcript**, **Re-summarize** (with a different type or provider), or **Export… → Markdown / .docx / PDF** to any folder.

## 6. Scope

| Capability | MVP | Milestone |
|---|---|---|
| Inbox watcher + per-meeting folders + metadata | ✅ | M1 |
| Local transcription (mlx-whisper) | ✅ | M1 |
| OpenRouter summary → vault note (General type) | ✅ | M1 |
| Retries, failed state, resume after crash | ✅ | M1 |
| Synced inbox for Windows/other files | ✅ | M1 |
| Swift menu-bar Record/Stop, two-track capture | ✅ | M2 |
| Stop dialog (title, type, client, confidential, consent) | ✅ | M2 |
| Consent banner | ✅ | M2 |
| Me/Them merge and echo dedupe | ✅ | M2 |
| Local API for client ↔ backend | ✅ | M2 |
| Confidential mode (local-only enforcement) | ✅ | M3 |
| Local LLM provider (Ollama) | ✅ | M3 |
| Provider health check + fallback chain | ✅ | M3 |
| Claude subscription provider (Claude Code CLI) | | M4 |
| Client .docx export to Google Drive | | M4 |
| History / Export window (md, docx, pdf) | | M4 |
| Client call, 1:1, Interview, Lecture templates | | M4 |
| 30-day audio retention cleanup | | M4 |
| Project-tagged action items for the Dashboard | | later |
| Auto-detect call start, diarization, search, Windows recorder | | later |

## 7. Note content (General type)

Frontmatter: `title`, `type: meeting`, `status`, `tags`, `aliases`, `created`, `source: murmur`, `related`, `meeting_id`, `meeting_type`, `duration`, `client`, `confidential`, `consent`, `provider`, `model`, `prompt_version`.

Body: Summary → Key points → Decisions → **My action items** (checkboxes) → Their action items / waiting on → Open questions → link to the transcript file.

Each meeting type adds its own sections (see [SDD](sdd.md) §8).

## 8. Milestones

There's no hard deadline; work through them in order. Each milestone ends with something usable.

- **M1: Backend end to end.** `murmur process <file>` and the inbox watcher turn any audio file into a vault note through mlx-whisper → OpenRouter. *Done when:* a Windows recording dropped into the synced inbox appears as a note in `02-Areas/Meetings/` with no manual steps.
- **M2: Swift recorder.** Menu-bar app records two tracks, shows the consent banner and stop dialog, and hands off to the backend. The transcript shows Me/Them. *Done when:* a real Zoom call produces a labeled transcript and note.
- **M3: Confidential + providers.** Ollama provider, health check, fallback chain, confidential enforcement. *Done when:* a confidential meeting is processed with Wi-Fi off and the logs show no network calls.
- **M4: v1.1.** Claude subscription provider, Drive .docx export, History/Export window, four more meeting types, retention cleanup.

## 9. Success criteria

Acceptance criteria: each requirement's checkable criterion is the Acceptance column in [SRS](srs.md) §2, and each milestone's is its *Done when* in §8 above. Per-ticket criteria live in [the scope](scope/scope.md) and the specs.

1. Record → note in the vault with **zero manual steps** after the stop dialog.
2. A 60-minute meeting is fully processed in **under 5 minutes** on the M4 (cloud provider).
3. **No meeting silently disappears.** Every job ends as `done` or `failed`, with a reason.
4. Confidential meetings make **no outbound network requests**, verified by testing offline.
5. Switching the default provider takes one click and no code change.
6. Cloud LLM spend stays under **$5/month** at around 30 meetings a month.

## 10. Risks

| Risk | Mitigation |
|---|---|
| Speaker audio bleeds into the mic track (no headphones) and duplicates "Them" lines as "Me" | Echo dedupe step (see [SDD](sdd.md) §6.3); recommend headphones |
| Local model gives weaker summaries on long calls | Chunked map-reduce summarization; confidential mode accepts lower quality by design |
| Claude subscription usage via the CLI changes or becomes disallowed | It's an optional provider behind the same interface; OpenRouter stays the default |
| Recording consent laws (Illinois and others require all-party consent) | Consent banner + "Consent given" flag stored in every note. Not legal advice. |
| macOS permission prompts (Screen Recording, Microphone) confuse first run | First-run checklist window in the client |
