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

## Conventions

Follow `docs/coding-standards.md`. The ones that matter most:
- Requirement IDs in comments and test names (`# FR-CONF-03: ...`).
- No hard-coded paths; everything goes through `murmur.config.Settings` (NFR-07).
- Never log transcript text or secrets (NFR-08, NFR-05).
- Confidential meetings never reach a cloud provider (ADR-009). This needs a unit test whenever routing changes.
- Ask before adding a package not named in `docs/sdd.md` §2.

## Workflow

- Default tier **Beta**: after `/develop`, run `/check verify`, then `/test`. Feature 16 (confidential mode) is **GA**.
- Ashley's preference: one module per session, tests written for her, explanations she could defend to a lead.
- When a ticket finishes, tick it in `docs/scope/scope.md`. Nothing else tracks it.

## Gotchas

- Real config lives at `~/Murmur-Data/config.toml` (copy of `backend/config.example.toml`). Tests use `MURMUR_CONFIG` or a temp path.
- `data_root` must not be inside a cloud-synced folder; `config.py` rejects it.
- `synced_inbox` and `drive_clients_root` are optional until Google Drive for Desktop is installed (scope feature 1), then required again.
- `.idea/` is Rider/PyCharm state and is git-ignored.

## Context files

(none nested yet)
