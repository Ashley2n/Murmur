# 0002. Summarize a transcript with OpenRouter

**Date**: 2026-11-22
**Status**: In Progress

_Decision history (context, options, model comparison, references) is in [rationale.md](rationale.md)._

## Summary

This spec covers how Murmur turns a finished transcript into a structured meeting summary. It fills a prompt template (`general.md`, a Markdown file whose header lists the note's sections), sends it to OpenRouter (one web API that gives access to many AI models), and checks that the reply is valid JSON in the right shape, asking once more if it is not. The default model is Claude Haiku 5.5 (recorded as ADR-016), because it fits the $5 a month budget with plenty of room to spare, and changing it later is one line in `config.toml`. Confidential meetings are refused before anything leaves the Mac, and the API key lives only in the macOS Keychain.

## Requirements

**User stories**:
- As Ashley, I want each transcript turned into a summary with the same sections every time, so that feature 5 can render a consistent vault note.
- As Ashley, I want a broken or cut off AI reply to fail clearly with the raw reply saved, so that I never get a half empty note and can see what went wrong.
- As Ashley, I want my OpenRouter key kept only in the Keychain and confidential meetings never sent to the cloud, so that client data and secrets stay safe.

**Acceptance criteria**:
- **AC-1**: Given a `Transcript` (spec 0001), `MeetingDetails(meeting_type="general", ...)`, a `Provider` and `created_at`, `summarize_transcript` returns a `Summary` whose `content` validates against the `general` template, with `provider`, `model` (as the provider reports it), `prompt_version="general@1"`, `input_tokens`, `output_tokens`, `cost_usd` and the given `created_at` (FR-SUM-01).
- **AC-2**: `load_prompt_template(meeting_type)` first checks `meeting_type` against `^[a-z][a-z0-9_]*$`, then reads `<type>.md` with `importlib.resources.files("murmur.prompts")`, so it works from the installed package (a test proves `general` loads that way). The file is split once on its opening and closing `---` lines; the frontmatter is parsed with `yaml.safe_load` (never `yaml.load`) and validated (`id`, `name`, `version` a strict `int >= 1` so `1.0` or `"1"` is rejected, at least one section, unique snake_case keys, no key named `title`, `kind` one of `text`, `bullets`, `tasks`, unknown keys rejected); the rest is `body`. The body is rendered with `jinja2.StrictUndefined` and exactly these variables: `name`, `date` (ISO `YYYY-MM-DD`), `client` (or `None`, which the body shows as `n/a`), `section_keys` (comma separated), `speaker_labels`, `transcript`. The rendered prompt contains each of them, the speaker label note (worded in the body) when `speaker_labels` is false, and the transcript in `transcript.md` line format. A bad name or a type with no file raises `SummarizationFailed(reason="unknown_meeting_type")` naming the available types, and no provider call is made (FR-SUM-01, ADR-014).
- **AC-3**: A reply wrapped in code fences or surrounding text is repaired (keep from the first `{` to the last `}`) and parsed; a reply with a stray `}` in trailing text fails repair and goes to the corrective turn (tested). Missing `bullets`/`tasks` keys become `[]`. A missing or blank `title` or `text` section, a wrong type, or an unknown key is invalid. On an invalid reply, exactly one corrective turn is sent (the original user message, the bad reply as the assistant message, then a user message "Your previous reply was not valid JSON for this schema; return only the JSON."). If that also fails, `SummarizationFailed(reason="invalid_json")` is raised with `raw_replies: list[str]` holding both replies; `detail` never contains reply text. `write_raw_response(raw_replies, folder)` saves them as `raw_response.txt`, joined with the line `--- reply 2 ---`, through `.tmp` plus rename (FR-SUM-02, R6).
- **AC-4**: `content.title` is never blank (a blank title is invalid per AC-3), and a title longer than 8 words is split on whitespace and rejoined from its first 8 words with single spaces, without a retry (FR-SUM-04).
- **AC-5**: `summarize.py` depends only on the `Provider` protocol in `providers/base.py` (`name`, `is_local`, `context_tokens`, `max_output_tokens`, `complete(messages, *, json_schema, max_tokens) -> Completion`) and never imports `providers/openrouter.py`. A fake provider in the unit tests satisfies the protocol with no pipeline change (FR-PRV-01, R2).
- **AC-6**: The OpenRouter model, `context_tokens`, `timeout_s` and `max_output_tokens` come from `[providers.openrouter]` in config. Changing `model` changes the `model` field of the next request. No model id appears in Python code (FR-PRV-02, NFR-07).
- **AC-7**: Each OpenRouter request is `POST https://openrouter.ai/api/v1/chat/completions` with `Authorization: Bearer <key>` and a body holding `model`, `messages`, `max_tokens`, `response_format = {type: "json_schema", json_schema: {name: "meeting_summary", strict: false, schema: <template schema>}}` and `provider = {data_collection: "deny"}`. The schema is the content model's `model_json_schema()` with `$defs` inlined (no `$ref`). It sends no system message, no `provider.require_parameters` and no `reasoning`. Timeouts are `httpx.Timeout(timeout_s, connect=10)`.
- **AC-8**: HTTP 408, 429, 500 to 599, read or connect timeouts and connection errors are retried up to `retry.max_attempts` attempts in total, waiting `base_delay_s * 2^(n-1)` seconds after failed attempt `n` (2 s, then 4 s by default), with no wait after the last attempt. On 429 a numeric `Retry-After` header replaces the wait, capped at 60 s; a missing, zero or non numeric `Retry-After` uses the normal wait. Failing at once: 400 and any other unlisted 4xx (`bad_request`), 401 (`auth_failed`), 402 (`no_credits`), 403 (`refused`), 404 (`model_not_found`), a body that is not JSON or has no `choices` (`bad_response`). A 200 reply with an `error` object is classified by its numeric `error.code` the same way (a non numeric code is `bad_response`). `finish_reason == "length"` raises `truncated` and `"content_filter"` raises `refused`, neither retried. `message.content` of `null` is treated as `""` and goes to repair. When retries run out, `ProviderError(reason="unavailable")` is raised. `summarize_transcript` turns any `ProviderError` into `SummarizationFailed(reason="provider_error")` with the provider reason in `detail`. The corrective turn gets its own full retry budget. The wait function is injected, so tests take no real time (FR-PRV-05).
- **AC-9**: `build_provider(settings, confidential=True)` raises `ProviderError(reason="confidential_refused")` before it reads the Keychain, builds a provider or opens a connection; a unit test proves all three never happen. For a non confidential meeting it returns the provider named by `providers.default`. A name with no `[providers.<name>]` section, or a name with no provider class, raises `unknown_provider`; a section with `enabled = false` or no `model` raises `provider_disabled`. `fallback_order` is ignored until feature 15 (ADR-009, R3).
- **AC-10**: The key is read with `keyring` from service `murmur`, account `openrouter`. A missing key raises `ProviderError(reason="api_key_missing")` before any request. The provider keeps it in a private `_api_key`; tests prove it never appears in `repr(provider)`, an exception message, `summary.json` or `raw_response.txt`. No httpx debug logging is enabled. `murmur set-key openrouter` (`main(argv) -> int`, `getpass` injected for tests, provider name limited by argparse `choices=["openrouter"]`) asks for the key with hidden input, strips whitespace, stores it with `keyring.set_password` and prints `Saved the openrouter key in the Keychain.`; on empty input it stores nothing and exits 1; a `keyring` error exits 1 with a message that does not contain the key (NFR-05, R7).
- **AC-11**: Before each provider call (the first and the corrective one), when the estimated size of all message text (`len(text) / 4`) is greater than `context_tokens - max_output_tokens - 1000`, `SummarizationFailed(reason="too_long")` is raised and that call is not made. `detail` holds only the two numbers (chunking waits for feature 14, FR-SUM-03).
- **AC-12**: `write_summary_file(summary, folder)` writes `summary.json` (`model_dump_json(indent=2)`, replacing any existing file) through `summary.json.tmp` plus `os.replace`, the same pattern as `write_transcript_files`, and leaves no `.tmp` behind even on error. `created_at` must be timezone aware. Reading the file back with `Summary.model_validate_json` gives an equal object, including a summary with tasks, and a file with an unknown key is rejected (R6, R8).
- **AC-13**: The default `uv run pytest` makes no network call and no Keychain call: `conftest.py` lets only `real_model` or `real_network` tests connect, and installs a keyring backend that raises on use, so an unfaked Keychain call fails loudly. `addopts` deselects both markers. One test marked `real_network`, run with `uv run pytest -m real_network`, sends a short fixture transcript to the configured model and gets a valid `Summary` with `cost_usd` set; it is the acceptance gate for the model slug (a wrong slug shows as `model_not_found` or `bad_request`). No `SummarizationFailed` or `ProviderError` detail contains transcript or reply text (R7, R9, NFR-08).

## Decision

**Chosen option**: Option 1: a thin OpenRouter provider on `httpx`, with our own prompt templates, JSON repair and validation.

`summarize.py` builds the prompt from a packaged template, calls whatever `Provider` the router hands it, and repairs and validates the reply against a pydantic model built from the template's sections. `providers/openrouter.py` owns the HTTP call, the retry rules and the error mapping. `providers/router.py` refuses confidential meetings and otherwise returns the default provider. Default model: `anthropic/claude-haiku-5.5` ([ADR-016](../../adr.md#adr-016-openrouter-and-ollama-model-choice)), deferred: `openrouter/free` until M1 works end to end ([ADR-018](../../adr.md#adr-018-build-m1-on-openrouters-free-models-router), 2026-12-12).

**Ashley's calls (2026-11-22, this session)**: thin router that refuses 🔒 · fail on `too_long` · `summary.json` holds content plus run facts · tasks are `{task, due}` with `due` as spoken text · `general.md` sections below · PyYAML approved under R12 · Haiku 5.5 · `json_schema` sent as a hint, no `require_parameters` · `data_collection: "deny"` · retry rules in AC-8 · timeout 120 s in config · no `reasoning` parameter (model default) · `max_output_tokens = 8000` in config · prompts inside the package · unknown type fails · missing list keys default to `[]` · long titles trimmed · `health()` deferred to feature 15 · `murmur set-key openrouter` · one opt in real network test. After the cross check (Sonnet 5.5), Ashley applied its fixes: `strict: false` with an inlined schema, a budget that subtracts the output cap, `content` as plain JSON values, and the error, config, key and test details now in AC-2 to AC-13.

**Implementation skills**: `pydantic` (`pydantic/skills`, `.agents/skills/pydantic/`) for the template and summary models · `openrouter-models` (`openrouterteam/skills`, `.agents/skills/openrouter-models/`) for build task 1 · `pytest-coverage` (`github/awesome-copilot`, `.agents/skills/pytest-coverage/`) for the tests. Installed 2026-11-22. Context7 serves current httpx, Jinja2, PyYAML and keyring docs; the OpenRouter MCP (`https://mcp.openrouter.ai/mcp`) is optional once Ashley connects it.

## Feature design

**Data model sketch** (pydantic, all `extra="forbid"`, R8):

| Entity | Field | Type | Required | Rule |
|---|---|---|---|---|
| `TemplateSection` (N per template) | `key` | `str` | yes | snake_case, unique in its template, not `title` |
| | `heading` | `str` | yes | used by feature 5 |
| | `kind` | `Literal["text", "bullets", "tasks"]` | yes | |
| `PromptTemplate` (one per `prompts/<type>.md`) | `id` | `str` | yes | equals the file stem |
| | `name` | `str` | yes | |
| | `version` | `int` | yes | `>= 1` |
| | `sections` | `list[TemplateSection]` | yes | at least one |
| | `body` | `str` | yes | Jinja2 text after the frontmatter (not from YAML) |
| `Task` | `task` | `str` | yes | stripped, not empty |
| | `due` | `str \| None` | yes, nullable | the words said, e.g. `"Thursday"` |
| Content model (built per template with `pydantic.create_model`) | `title` | `str` | yes | stripped, not empty, trimmed to 8 words |
| | one field per section | `text: str` (required) · `bullets: list[str]` (default `[]`) · `tasks: list[Task]` (default `[]`) | | |
| `Summary` (one per meeting, `summary.json`) | `content` | `dict[str, Any]` | yes | the validated content model's `model_dump()` (plain JSON values, `title` included); feature 5 validates it again from `prompt_version` |
| | `provider` | `str` | yes | e.g. `openrouter` |
| | `model` | `str` | yes | the model the response names |
| | `prompt_version` | `str` | yes | `"<id>@<version>"` |
| | `input_tokens`, `output_tokens` | `int` | yes | `>= 0` |
| | `cost_usd` | `float \| None` | yes, nullable | `usage.cost` when present |
| | `created_at` | `datetime` | yes | timezone aware (naive rejected), passed in |
| `MeetingDetails` (input, not stored) | `meeting_type` | `str` | yes | matches `^[a-z][a-z0-9_]*$` |
| | `client` | `str \| None` | yes, nullable | |
| | `meeting_date` | `date` | yes | |
| `Message` | `role`, `content` | `Literal["user", "assistant"]`, `str` | yes | |
| `Completion` (provider reply) | `text`, `model`, `input_tokens`, `output_tokens`, `cost_usd` | `str`, `str`, `int`, `int`, `float \| None` | yes | |

`general.md` (version 1) sections, in order: `summary` (text, "Summary"), `key_points` (bullets, "Key points"), `decisions` (bullets, "Decisions"), `my_actions` (tasks, "My action items"), `their_actions` (bullets, "Their action items / waiting on"), `open_questions` (bullets, "Open questions"), `people_mentioned` (bullets, "People mentioned"). Body follows SDD §7.3, rendered with `jinja2.StrictUndefined`.

**State transitions**: none in this module. The job stage `summarizing → writing | failed` belongs to feature 7.

**API surface** (Python functions and one CLI command; no HTTP endpoint):

| Function | Kind | Key inputs | Key outputs | Auth | Key errors |
|---|---|---|---|---|---|
| `summarize.load_prompt_template(meeting_type)` | query | `meeting_type: str` | `PromptTemplate` | none | `SummarizationFailed`: `unknown_meeting_type` |
| `summarize.summarize_transcript(transcript, meeting, provider, created_at)` | query (one or two provider calls, no file writes) | `Transcript`, `MeetingDetails`, `Provider`, `datetime` | `Summary` | none | `SummarizationFailed`: `unknown_meeting_type`, `too_long`, `invalid_json` (`.raw_replies`), `provider_error` |
| `summarize.write_summary_file(summary, folder)` | command | `Summary`, existing `Path` | writes `summary.json` | none | `OSError` passes through |
| `summarize.write_raw_response(raw_replies, folder)` | command | `list[str]`, existing `Path` | writes `raw_response.txt` | none | `OSError` passes through |
| `providers.router.build_provider(settings, *, confidential, get_password=None, http_client=None, sleep=time.sleep)` | query | `Settings`, `bool`; `get_password=None` means `keyring.get_password`, resolved only after the confidential check | a `Provider` | Keychain | `ProviderError`: `confidential_refused`, `unknown_provider`, `provider_disabled`, `api_key_missing` |
| `OpenRouterProvider(*, api_key, model, context_tokens, max_output_tokens, timeout_s, max_attempts, base_delay_s, client=None, sleep=time.sleep)` | constructor | values from `ProviderConfig` and `RetryConfig` | provider; `name="openrouter"`, `is_local=False` | | |
| `OpenRouterProvider.complete(messages, *, json_schema, max_tokens)` | external call | `list[Message]`, `dict`, `int` | `Completion` | Bearer key | `ProviderError`: `bad_request`, `auth_failed`, `no_credits`, `refused`, `model_not_found`, `bad_response`, `truncated`, `unavailable` |
| `murmur set-key openrouter` (`cli.main(argv=None, getpass=getpass.getpass) -> int`) | CLI command | hidden prompt | key stored, exit 0 | Keychain | empty key or keyring error: nothing stored, exit 1; unknown name: argparse exit 2 |

`ProviderError(reason, detail, status_code=None)` lives in `providers/base.py`. `detail` is at most 500 characters and holds the HTTP status and OpenRouter's error message, never the key, transcript text or reply text. `SummarizationFailed(reason, detail, raw_replies=None)` lives in `summarize.py`. With `client=None` the provider creates its own `httpx.Client` per `complete` call inside a `with` block; an injected client (tests) is never closed by the provider.

**Usage when fields are missing**: no `usage` → tokens `0`; no `usage.cost` → `cost_usd=None`; no `model` → the configured model. Across a corrective turn, tokens are summed, and `cost_usd` is `None` if either call's cost is `None`.

**Value sourcing**:

| Action | Value produced / displayed | Source |
|---|---|---|
| render prompt | template `name`, section keys | `PromptTemplate` from `load_prompt_template(meeting.meeting_type)` |
| render prompt | date | `meeting.meeting_date` (input; feature 6/7 supplies it) |
| render prompt | client or `n/a` | `meeting.client` (input) |
| render prompt | speaker label note | `transcript.speaker_labels` |
| render prompt | transcript text | `transcribe.render_markdown(transcript)` (same lines as `transcript.md`) |
| request | model, max tokens, read timeout | `settings.providers.get("openrouter")`: `model`, `max_output_tokens`, `timeout_s` |
| request | retry count and base delay | `settings.retry` (`max_attempts`, `base_delay_s`) |
| request | API key | Keychain `murmur` / `openrouter` via `get_password` |
| request | JSON schema | `model_json_schema()` of the template's content model |
| too long check | budget | `provider.context_tokens - provider.max_output_tokens - 1000` (protocol exposes `max_output_tokens` too) |
| request | `max_tokens` | `provider.max_output_tokens`, passed by `summarize_transcript` |
| `Summary` | `provider` | `provider.name` |
| `Summary` | `model` | response `model` field, else the configured model |
| `Summary` | `input_tokens`, `output_tokens`, `cost_usd` | response `usage.prompt_tokens`, `usage.completion_tokens`, `usage.cost` (summed over both calls when a corrective turn ran) |
| `Summary` | `prompt_version` | `f"{template.id}@{template.version}"` |
| `Summary` | `created_at` | input (R1: the stage never reads the clock) |
| `Summary` | `content.title` | model reply, trimmed to 8 words. Which title the note shows (meeting title when set, else this) is feature 5's rule (FR-SUM-04) |

**Key invariants**:
- A confidential meeting never reaches `OpenRouterProvider`: the router refuses before any secret read or network setup (ADR-009, R3).
- No stage reads config, the clock or the Keychain on its own; `summarize_transcript` gets everything as parameters (R1).
- `summary.json` exists only for a reply that passed validation; failures leave only `raw_response.txt` (written by the caller).
- At most two provider calls per summary (one plus one corrective turn); transport retries happen inside each call. Worst case with defaults: 2 calls × 3 attempts × 120 s plus waits, about 12 minutes.
- `raw_response.txt` is the one file that may hold model reply text (which can quote the transcript); it stays in the local meeting folder and is never logged (deliberate exception, NFR-08 covers logs).

**Security model**: single user, local process. The key is only in the Keychain (NFR-05). Only transcript text goes to OpenRouter, never audio (NFR-04), with `data_collection: "deny"` so only providers that do not store or train on prompts are used. Confidential meetings are refused (ADR-009). No logging is added in this feature; feature 7's logger must not log prompts or replies (NFR-08). Prompt injection (a meeting where someone says "ignore your instructions") is low risk: the model has no tools and its reply must pass schema validation. Templates are packaged files, not user input, so Jinja2 runs unsandboxed.

**Configuration required**:
- `[providers.openrouter] model = "anthropic/claude-haiku-5.5"` in `config.example.toml` (now `openrouter/free` until M1 works end to end, ADR-018) (confirm the exact slug on openrouter.ai first, build task 1).
- New `ProviderConfig` fields with defaults: `timeout_s: float = 120` (`> 0`), `max_output_tokens: int = 8000` (`> 0`).
- Keychain item: service `murmur`, account `openrouter`, set with `murmur set-key openrouter`.
- New dependencies: `httpx`, `keyring`, `jinja2` (approved by R12), `pyyaml` (approved by Ashley 2026-11-22).

**Critical test scenarios**:
- Happy path: fake provider returns valid JSON → `Summary` with every run fact and `general@1`, verifies **AC-1**, **AC-5**
- Repair: fenced reply parses; bad reply then good reply → success after exactly 2 calls; bad twice → `invalid_json` with both replies, verifies **AC-3**
- Transport: `httpx.MockTransport` returns 503, 503, 200 → success, waits `[2, 4]`; 503 three times → `unavailable`, waits `[2, 4]` only; 429 with `Retry-After: 7` → waits 7; 402 → one call, `no_credits`; 404 → `model_not_found`; 200 with `error` 502 → retried; `finish_reason: "length"` → `truncated`, verifies **AC-8**
- Round trip: a `Summary` with tasks written and read back is equal, verifies **AC-12**
- Key safety: `repr(provider)` and every `ProviderError` string lack the key, verifies **AC-10**
- Request shape: captured request body and headers match AC-7; changing config model changes body, verifies **AC-6**, **AC-7**
- Confidential: `build_provider(confidential=True)` with a `get_password` spy and a transport spy → `confidential_refused`, neither called, verifies **AC-9**
- Key missing: `get_password` returns `None` → `api_key_missing`, no request, verifies **AC-10**
- Too long: tiny `context_tokens` → `too_long`, fake provider never called, verifies **AC-11**

## Build plan

Skateboard: the first four tasks give a real `summary.json` from a real transcript with the happy path only; the rest hardens it.

1. Confirm the Haiku 5.5 slug and price on openrouter.ai; set it in `config.example.toml`. Add `timeout_s` and `max_output_tokens` to `ProviderConfig`, the `httpx`, `keyring`, `jinja2`, `pyyaml` dependencies, the `real_network` marker (`addopts = "--strict-markers -m 'not real_model and not real_network'"`, registered), and in `conftest.py` let `real_model` or `real_network` connect and install a keyring backend that raises on use. Config tests, satisfies **AC-6**, **AC-13**
2. `cli.py` with `murmur set-key openrouter` (argparse, getpass, keyring). Point `[project.scripts]` at `murmur.cli:main` and delete the placeholder `main` in `__init__.py` (nothing imports it). Tests with a fake keyring, satisfies **AC-10**
3. `prompts/general.md`, `PromptTemplate` loading and validation, content model built from sections, prompt rendering, satisfies **AC-2**, **AC-4**
4. `providers/base.py` (protocol, `Message`, `Completion`, `ProviderError`), `providers/openrouter.py` happy path (request shape, inlined schema, usage defaults), `providers/router.py` (confidential refusal, `unknown_provider`, `provider_disabled`, key lookup), `summarize_transcript` happy path, `write_summary_file`, and the `real_network` test. The real test passing is the gate before task 5, satisfies **AC-1**, **AC-5**, **AC-7**, **AC-9**, **AC-10**, **AC-12**, **AC-13**
5. JSON repair, missing key defaults, the one corrective turn, `invalid_json` with raw replies, `write_raw_response`, satisfies **AC-3**
6. Retry and error mapping in the OpenRouter provider (status classes, `Retry-After`, 200 with `error`, `truncated`, injected sleep), satisfies **AC-8**
7. The `too_long` check, satisfies **AC-11**
8. Fill [ADR-016](../../adr.md#adr-016-openrouter-and-ollama-model-choice) status if anything changed in task 1; update SDD §2 (prompts in the package, `pyyaml`), §7.1 (`complete` takes messages, returns `Completion`; `health()` arrives with feature 15) and §9 (new config fields), satisfies **AC-2**, **AC-5**, **AC-6**

## Consequences

**Positive**:
- Any template with declared sections works with no code change, and a new provider needs no pipeline change.
- Every summary records model, tokens and cost, so NFR-09 can be checked from real files.
- Failures are specific (`too_long`, `invalid_json`, `no_credits`, ...), so feature 7 can record a useful `error` in `meeting.json`.

**Negative / tradeoffs**:
- Transcripts over the budget fail until feature 14 adds chunking (rare at about 200k tokens of context).
- Without `require_parameters` and with `strict: false`, the schema is only a hint; a provider that ignores it relies on our repair and retry, which can cost a second call. The corrective turn resends the whole transcript, so it roughly doubles that meeting's cost.
- No `reasoning` parameter means behaviour follows the model's default; if that default turns on thinking, cost rises and `truncated` becomes more likely (8000 token cap is the buffer).
- `data_collection: "deny"` can narrow routing; if no endpoint qualifies, the call fails with 503 after retries.
- The `Completion` and messages signature differs from SDD §7.1 and must be updated there (task 8).

**Neutral**:
- `murmur` gains a real CLI entry point (`cli.py`), which feature 6 extends with `process`.
- A fourth runtime dependency type (YAML) joins the project.

## Follow-up

- [ ] Feature 5: title rule (meeting title when set, else `content.title`) and render `content` by validating it against the template named in `prompt_version`.
- [ ] Feature 7: logger must never log prompts or replies; record `SummarizationFailed.reason` in `meeting.json` and call `write_raw_response` on `invalid_json`.
- [ ] Feature 15: add `health()` to the protocol and providers; decide whether routing ever retries with another model on `truncated`.
- [ ] ADR-016 still owes the local Ollama model choice before M3 (feature 14).
- [ ] `pydantic`, `openrouter-models` and `pytest-coverage` skills are installed but not yet in `AGENTS.md`: `pydantic` and `pytest-coverage` are project wide (root `## Agent skills`); `openrouter-models` is area specific (a nested `backend/src/murmur/providers/AGENTS.md`). Record the OpenRouter MCP under `MCP servers:` once connected (`/sync` owns this).
- [ ] **⚠ CRITICAL, Ashley at the Mac:** the five manual Keychain checks in [verify.md](verify.md) (AC-10). Then tick `Verify it`, mark feature 4 `done` and set this spec to `Accepted`.
- [ ] For `/check review` (found by `/check verify`, 2026-12-13): `ProviderConfig` is validated only when `providers.get` runs, so a bad `timeout_s` fails on the first summary, not at startup. One `openrouter/free` summary took 5m40s with 4,600 output tokens (another took 13 s).
- [ ] Choices made during the build, ⚠ unsourced until Ashley agrees (2026-12-13): `Summary.model` after a corrective turn is the second reply's model (under `openrouter/free` the two calls can differ); `raw_response.txt` holds reply text as is, not scrubbed of the key; a `Retry-After` given as a date uses the normal wait; only an integer `error.code` counts as numeric.
- [ ] Coding standards: R11 asks for `# FR-...` comments, but Ashley's global rule (2026-12-11) says no new comments and no IDs in comments. The new code follows the global rule; R11 needs rewording to match.
- [ ] Connect the OpenRouter MCP yourself: `claude mcp add --transport http openrouter https://mcp.openrouter.ai/mcp` (check the auth step on its docs page).

## Rationale

Reasoning, options and the model comparison: see [rationale.md](rationale.md).
