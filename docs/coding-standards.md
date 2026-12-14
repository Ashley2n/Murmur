# Coding standards: Murmur

Status: current (Ashley, 2026-11-22)

These are Murmur's project rules (Layer 2). Each one says which portable principle it implements. The principles are in the vault at `03-Resources/Coding-Standards/principles.md` (P- IDs), and the seven global rules are in `global-coding-standards.md` beside it. **When a rule here conflicts with a global rule, this file wins. Say which one applied** in the Build Packet or PR.

Scope: the Python backend (`backend/`). Swift rules get added when feature 11 (recorder) starts. Writing them now would break YAGNI (P-STD-1).

## Rules

| # | Rule | Implements | Source |
|---|---|---|---|
| R1 | Each pipeline stage (`transcribe`, `summarize`, `render`) takes its inputs and settings as parameters and returns its result. File and network I/O stays at the edges (the job runner and the CLI). No stage reads `load_settings()` or the clock on its own. | P-CODE-3, P-SOLID-2 | [SDD](sdd.md) §2 module split |
| R2 | The pipeline only talks to the `Provider` protocol. It never imports `openrouter`, `ollama` or `claude_cli` directly. Only `providers/router.py` picks a provider. | P-ARCH-1, P-SOLID-2 | [SDD](sdd.md) §7.1–7.2, FR-PRV-01 |
| R3 | The confidential rule is enforced inside the router and at ingest (the inbox path wins). Callers can't skip it by forgetting a flag. | P-ARCH-3 | [ADR-009](adr.md#adr-009-confidential-mode-is-enforced-local-only-processing), [SDD](sdd.md) §10 |
| R4 | Every path comes from `config.toml` through `Settings`. No hard-coded user paths (`/Users/aa`, `~/Murmur-Data`) in code. Tests point `MURMUR_CONFIG` or `load_settings(path)` at a temp file. | P-CODE-3 | NFR-07, `config.py` `config_path` |
| R5 | Fail loudly. Config and file models reject unknown keys (`extra="forbid"`, as in `config.py` `Section`). A failed stage records `stage`, `error`, `attempts` and a timestamp in `meeting.json`. Never catch an exception and carry on without recording it. | P-STD-3 | FR-JOB-03, NFR-03 |
| R6 | Every file another process or the user reads (`meeting.json`, `summary.json`, the vault note) is written to a `.tmp` file in the same folder, then renamed. A crash never leaves half a file. | P-ARCH-6 | [SDD](sdd.md) §8.1, FR-REC-07 |
| R7 | Secrets (OpenRouter key, API token) only go through `keyring`. Logs hold ids, stages, timings and errors, never transcript text or a secret. | P-ARCH-3 | NFR-05, NFR-08 |
| R8 | Data that crosses a file boundary (`meeting.json`, `summary.json`, provider replies) is a pydantic model, the same pattern as `config.py`. No raw dicts passed between modules. | P-STD-7, P-STD-3 | `config.py`, [SDD](sdd.md) §7.5 |
| R9 | Test first with pytest. Unit tests never touch the network or load a Whisper model: use a fake `Provider` and fixture segment lists. Real-model and real-network checks are separate, opt-in tests. | P-SOLID-2 | [SDD](sdd.md) §11, Ashley's preference (memory, 2026-10-14) |
| R10 | Names say what they hold or do (`wait_until_size_is_stable`, not `wait`). Follow PEP 8 casing. Type hints on every function other modules call. | P-STD-6 | [PEP 8](https://peps.python.org/pep-0008/), global rule 6 |
| R11 | Comments explain *why* and link the requirement (`# FR-CONF-03: ...`), as `config.py` already does. | P-CODE-4 | `config.py` |
| R12 | Adding a dependency: the packages named in the [SDD](sdd.md) (mlx-whisper, httpx, jinja2, keyring, rapidfuzz, watchdog, fastapi, uvicorn, pypandoc, weasyprint) are pre-approved for the milestone that names them. Anything else, ask first and say in one line why the existing options didn't fit. | P-STD-7 | global rule 7, [SDD](sdd.md) §2 |
| R13 | One module per ticket, as the scope lists. Don't build modules for later features ahead of time (no empty `export.py` in M1). | P-STD-1, P-STD-5 | [scope](scope/scope.md), [ADR-015](adr.md#adr-015-milestone-based-delivery-m1--m4-backend-first) |

## Review checks

When reviewing a change (`/check review`, `/review-me`), answer these yes/no:

- Does any stage read config, the clock or the network without getting it as a parameter? (R1, no = pass)
- Could a confidential meeting reach a cloud provider through any code path? (R3, no = pass; must have a unit test)
- Does any log line or error message include transcript text or a secret? (R7, no = pass)
- Is any file written in place instead of `.tmp` + rename? (R6, no = pass)
- Is any exception swallowed? (R5, no = pass)

## Commands

Run from `backend/`:

- `uv sync`: install dependencies
- `uv run pytest`: run the tests
- Lint/format: not chosen yet (scope feature 2)
