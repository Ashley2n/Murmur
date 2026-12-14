# Murmur

Personal macOS meeting recorder: audio in, on-device transcript (mlx-whisper) and an AI summary note in the Obsidian vault out. Two processes: a Python backend (pipeline, LaunchAgent) and a Swift menu-bar client (recorder, M2). Single user, personal project.

## Where things live

| What | Where | Owned by |
|---|---|---|
| Product why / goals | `docs/prd.md` | `/project-docs prd` |
| Testable requirements (FR-, NFR- IDs) | `docs/srs.md` | edit by hand, cite IDs everywhere |
| System design | `docs/sdd.md` | `/project-docs sdd` |
| Project-level decisions | `docs/adr.md` (ADR-001…, supersede, never rewrite) | `/architect`, by hand |
| Per-feature decisions + build plans | `docs/specs/NNNN-*.md` | `/architect` |
| **Tickets** | `docs/scope/scope.md` (one feature = one ticket; next step = first unticked box) | `/scope`, `/architect`, `/develop` |
| Coding rules | `docs/coding-standards.md` (R1–R13, mapped to vault principle IDs) | Ashley |
| Reviews | `docs/reviews/` | `/check` |

The vault folder `MyVault/01-Projects/Personal-Projects/Murmur/` only points here (ADR-017). Don't write tasks or docs there.

## Layout

- `backend/`: uv project, Python 3.12, package `murmur` in `backend/src/murmur/` (src layout), tests in `backend/tests/`.
- `client/`: Swift app, empty until M2.
- `docs/`: see above.

## Commands (run in `backend/`)

- `uv sync`: install dependencies
- `uv run pytest`: all tests (must pass before ticking a box)
- `uv run pytest -m real_model` / `-m real_network`: the real Whisper model and real OpenRouter tests (deselected by default)
- `uv run murmur set-key openrouter`: store the OpenRouter key in the macOS Keychain (never a `.env`, NFR-05)

## Conventions

Follow `docs/coding-standards.md`. The ones that matter most:
- Requirement IDs in comments and test names (`# FR-CONF-03: ...`).
- No hard-coded paths; everything goes through `murmur.config.Settings` (NFR-07).
- Never log transcript text or secrets (NFR-08, NFR-05).
- Confidential meetings never reach a cloud provider (ADR-009). This needs a unit test whenever routing changes.
- Model text written into the vault always goes through `render.escape_model_text` (spec 0005 AC-16), and notes are never overwritten (`.tmp` then `os.link`). Note and README templates live in `murmur/templates/` (Jinja2, loaded with `importlib.resources`).
- Ask before adding a package not named in `docs/sdd.md` §2.

## Workflow

- Default tier **Beta**: after `/develop`, run `/check verify`, then `/test`. Feature 16 (confidential mode) is **GA**.
- Ashley's preference: one module per session, tests written for her, explanations she could defend to a lead.
- When a ticket finishes, tick it in `docs/scope/scope.md`. Nothing else tracks it.

## Gotchas

- Real config lives at `~/Murmur-Data/config.toml` (copy of `backend/config.example.toml`). Tests use `MURMUR_CONFIG` or a temp path.
- `data_root` must not be inside a cloud-synced folder; `config.py` rejects it.
- Google Drive for Desktop is installed in Stream mode, and `synced_inbox` / `drive_clients_root` are set in the real config. `PathsConfig` still treats them as optional until `/develop machine setup` makes them required. Drive files are placeholders until downloaded (`SF_DATALESS`), so `My Drive/Murmur/Inbox` is kept Available offline (spec 0003).
- `.idea/` is Rider/PyCharm state and is git-ignored.

## Agent skills

- [pydantic](.agents/skills/pydantic/): `pydantic/skills`, models and validation (config, `summary.json`, `meeting.json`)
- [openrouter-models](.agents/skills/openrouter-models/): `OpenRouterTeam/skills`, OpenRouter model ids, pricing and providers
- [pytest-coverage](.agents/skills/pytest-coverage/): `github/awesome-copilot`, running pytest with coverage and closing gaps
- Declined: httpx, mlx-whisper, jinja2, numpy (community skills only, small user base; 2026-12-13); keyring, pyyaml (none found)
- MCP servers: none found for the backend packages

## Context files

(none nested yet)
