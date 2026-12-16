# 0007. Model connections: Claude subscription and the OpenAI format

**Date**: 2026-12-15
**Status**: Proposed

_Decision history (context, options, evidence, references) is in [rationale.md](rationale.md)._

## Summary

Murmur gets two more ways to reach a model. The first runs the `claude -p` command, so summaries use Ashley's Claude subscription, and it becomes the default because free OpenRouter models failed too often. The second lets any service that speaks the OpenAI format (the request shape most model services accept) be added in `config.toml` with no new code. Confidential meetings are still refused before anything leaves the Mac.

## Requirements

**User stories**:
- As Ashley, I want summaries made with the Claude subscription I already pay for, so that they are dependable without another bill.
- As Ashley, I want to add another model service by editing the config, so that I am not tied to one company.
- As Ashley, I want a clear message when a connection fails, so that I know whether to log in, wait or switch.

**Acceptance criteria**:
- **AC-1** (subscription summary): With `default = "claude_cli"`, `summarize_transcript` returns a valid `Summary` with `provider = "claude_cli"`, `model` as the command reports it (for example `claude-sonnet-5-5`), token counts above zero and `cost_usd = None`. `summarize.py` and `process.py` need no change to support it (FR-PRV-01, FR-PRV-06, R2).
- **AC-2** (how the command runs): Each call runs exactly `<command> -p --model <model> --tools "" --strict-mcp-config --setting-sources "" --no-session-persistence --system-prompt "You turn meeting transcripts into JSON." --output-format json`, plus `--effort <effort>` when set. It is started as an argument list, never through a shell. The prompt goes in on stdin as UTF-8 and never appears in the arguments. The working folder is a new empty temporary folder, removed afterwards. The environment holds only `HOME`, `PATH`, `USER` and `CLAUDE_CODE_MAX_OUTPUT_TOKENS` (set to `max_tokens`), so an `ANTHROPIC_API_KEY` in the shell can never switch the run to paid API billing.
- **AC-3** (correction turn): With more than one message, stdin is exactly `<prompt>\n\nYour previous reply was:\n<bad reply>\n\n<corrective message>`, where the corrective message is `CORRECTIVE_MESSAGE` in `summarize.py`. A bad reply followed by a good one gives a `Summary`.
- **AC-4** (login check before work): `build_provider` finds the command with `shutil.which` and runs `<command> auth status` with a 10 s limit, in the same environment and kind of empty folder as AC-2. No command found raises `command_not_found`. Unless the reply has `"loggedIn": true` and `"authMethod": "claude.ai"` (a subscription login, so nothing is billed per call), it raises `not_logged_in`, whose detail says to run `claude auth login`. A check that cannot run (timeout, `OSError`, output that is not a JSON object) raises `unavailable`, with only the error's class name in the detail. Through `murmur process` each exits 1 before transcription and makes no folder (spec 0006 AC-6).
- **AC-5** (subscription failures): The reply's JSON is mapped by the table in *Failure mapping*. Retryable failures use `retry.max_attempts` and `retry.base_delay_s` with the same waits as spec 0002 AC-8 (FR-PRV-05). Ctrl+C stops the command and leaves no `claude` process running; a test interrupts and times out a slow stand in process and checks that it is gone.
- **AC-6** (OpenAI format by config): A section with any other name, `type = "openai"` and a `base_url` works with no code change, and several can exist side by side. Requests go to `<base_url>/chat/completions` (a trailing `/` on `base_url` is ignored) with `model`, `messages`, `max_completion_tokens` and the same `response_format` as OpenRouter. They never include OpenRouter's `provider` field. `Summary.provider` is the section name.
- **AC-7** (OpenRouter unchanged): The existing `[providers.openrouter]` section works without edits, and its request body is the one in spec 0002 AC-7, plus `reasoning_effort` only when `effort` is set.
- **AC-8** (safe addresses): `base_url` must be `https`, or `http` when the host is `localhost`, `127.0.0.1` or `::1`. The check uses `urllib.parse.urlsplit` and compares `.hostname` exactly, so `localhost.evil.com` and `127.0.0.2` are refused. An address with no host, or with a user name, password, query or fragment, is rejected. Redirects are not followed.
- **AC-9** (confidential, ADR-009): Every provider class in this spec has `is_local = False`, including for a `localhost` address. `build_provider(confidential=True)` refuses for every configured connection before it reads the Keychain, starts a process or opens a connection. One unit test per connection type proves all three. The section name `local` cannot use any type in this spec.
- **AC-10** (keys): The key for an OpenAI format section is stored in the Keychain under service `murmur` and the section name. A missing key raises `api_key_missing`, except for a `localhost` address: there the Keychain is still checked, and with no key the request is sent without an `Authorization` header. `murmur set-key openrouter` never reads the config, so it works when the file is missing or broken. Any other name needs a config that loads, and is accepted when its section has `type = "openai"`, even if disabled. A config that does not load, or a name that is not accepted, stores nothing, lists the accepted names (only `openrouter` when the config did not load) and exits 2 (NFR-05).
- **AC-11** (cut off reply): When an HTTP reply has `finish_reason = "length"`, the same request is sent once more at once, with no wait. A second cut off raises `truncated`. This extra request happens at most once per `complete` call and does not use up a retry attempt; a failure of the repeat itself is retried with the attempts that are left. Tokens and cost in `Completion` are the sum of both replies, with `cost_usd = None` if either cost is missing. The subscription connection does not repeat, because the command already retries by itself.
- **AC-12** (effort): `effort` is optional. Unset means nothing is sent. Set, it goes out as `reasoning_effort` (HTTP) or `--effort` (command). Accepted values are `none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max` for HTTP types and `low`, `medium`, `high`, `xhigh`, `max` for `claude_cli`.
- **AC-13** (config mistakes): A broken rule from *Config rules*, or a pydantic `ValidationError` from the chosen section (unknown field, wrong type, value not allowed), raises `ProviderError("bad_config")` before transcription. Its detail names the section, the field and the rule (for pydantic, each error's `loc` and `type`), and never repeats the value.
- **AC-14** (task owners): `general.md` becomes version 2. The prompt says: a task whose owner the transcript does not make clear goes in `my_actions` with ` (owner unclear)` at the end of its text, and a task clearly given to someone else never goes in `my_actions`. The old line "only call it mine when the wording makes that clear" is removed, because it contradicts this.
- **AC-15** (no leaks): No `ProviderError`, log line or `repr` from the new code holds the key, the prompt or reply text (R7, NFR-08). An error from an `openai` section reports only the HTTP status and the reply's `error.type`, `error.code` and `error.param`, each cut to 100 characters, never `error.message`, because an unknown server may repeat the prompt there. Command output is reported by exit code only, apart from the one case named under *Failure mapping*. stderr is captured and never shown.
- **AC-16** (test safety): The default `uv run pytest` never starts `claude`. `conftest.py` makes an unfaked run fail loudly, as it does for the Keychain. A `real_network` test runs one real summary through the configured default.
- **AC-17** (at the Mac): With "allow model improvement" confirmed off, `murmur process` on a test recording makes a correct note through the subscription. With `default = "openrouter"` and Haiku 5.5, the same recording also makes a note.

## Decision

**Chosen option**: Option 1, a small `claude_cli` provider plus one shared OpenAI format provider that also serves OpenRouter.

The pipeline keeps talking only to the `Provider` protocol. `router.py` reads the section's `type` and builds the right class. `claude_cli` with `sonnet` is the new default, and OpenRouter with `anthropic/claude-haiku-5.5` is the backup you switch to by hand.

**Ashley's calls (2026-12-15, this session)**: subscription plus OpenAI format, no direct Claude API · subscription is the default · model `sonnet` · client meetings allowed with training off, never confidential ones · normal Claude Code login, long lasting token looked at again in feature 9 · stop with a clear message, automatic switching stays in feature 15 · any section name with a `type` · `localhost` allowed but never counted as private · retry a cut off reply once · optional `effort`, unset by default · unclear tasks go in my action items, marked · backup model is paid Haiku 5.5.

**Implementation skills**: `pydantic` (`pydantic/skills`, `.agents/skills/pydantic/`) for the config models · `openrouter-models` (`OpenRouterTeam/skills`, `.agents/skills/openrouter-models/`) to confirm the Haiku slug · `pytest-coverage` (`github/awesome-copilot`, `.agents/skills/pytest-coverage/`) for the tests.

## Rationale

Reasoning, options and evidence: see [rationale.md](rationale.md).

## Feature design

**Data model sketch** (no stored data changes; `Summary` keeps its shape). New optional fields on `ProviderConfig`:

| Field | Type | Default | Used by |
|---|---|---|---|
| `type` | `Literal["openrouter", "openai", "claude_cli"] \| None` | `None` | all |
| `base_url` | `str \| None` | `None` | `openai` |
| `effort` | `Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"] \| None` | `None` | all |
| `command` | `str \| None` | `None`, meaning `claude` | `claude_cli` |

**Config rules** (checked when the router reads the chosen section):

| Section name | `type` | Must have | Must not have |
|---|---|---|---|
| `openrouter` | unset or `openrouter` | | `base_url`, `command` |
| `claude_cli` | unset or `claude_cli` | | `base_url`, `effort` of `none` or `minimal` |
| `local` | unset | reserved for feature 14, still `unknown_provider` | any `type` (`bad_config`) |
| any other | `openai` | `base_url` | `command` |

Every other mix of name and `type` is `bad_config`.

**Order of checks in `build_provider`** (the first failure wins):
1. Confidential: `confidential_refused`.
2. No section with the default's name: `unknown_provider`.
3. The section fails pydantic validation: `bad_config`.
4. `enabled = false` or no `model`: `provider_disabled`.
5. *Config rules* and the AC-8 address rules: `bad_config`. Then `local` with no `type`: `unknown_provider`.
6. Key lookup (`api_key_missing`), or command lookup (`command_not_found`) and then the login check.

`ProvidersConfig.default` stays `"openrouter"` in code. The config file sets the subscription.

**API surface** (Python functions and one CLI command):

| Function | Kind | Key inputs | Key outputs | Auth | Key errors |
|---|---|---|---|---|---|
| `providers/openai_format.py`: `OpenAIFormatProvider(*, name, base_url, api_key, model, context_tokens, max_output_tokens, timeout_s, max_attempts, base_delay_s, effort, max_tokens_field, extra_body, show_error_message, client, sleep)` | constructor | section values; the router fills the OpenRouter differences | a `Provider`, `is_local = False` | `api_key` may be `None` for `localhost` | none |
| `OpenAIFormatProvider.complete(...)` | HTTP call | messages, schema, token cap | `Completion` | Bearer key | spec 0002 AC-8 reasons |
| `providers/claude_cli.py`: `ClaudeCliProvider(*, command, model, context_tokens, max_output_tokens, timeout_s, max_attempts, base_delay_s, effort, run, sleep)` | constructor | section values; `run` defaults to `run_command` | a `Provider`, `name = "claude_cli"`, `is_local = False` | Claude Code login | none |
| `ClaudeCliProvider.check_login()` | command | none | nothing on success | Claude Code login | `not_logged_in`, `unavailable` |
| `ClaudeCliProvider.complete(...)` | command | messages, token cap; `json_schema` is ignored | `Completion` | Claude Code login | see *Failure mapping* |
| `providers/claude_cli.py`: `run_command(arguments, *, stdin, env, cwd, timeout_s)` | the only place that starts a process; uses `subprocess.run` with `input`, `capture_output` and `timeout`, which stops the command on a timeout or Ctrl+C | argument list, text | exit code, stdout and stderr, read as UTF-8 with `errors="replace"` | none | `subprocess.TimeoutExpired`, `OSError` |
| `router.build_provider(settings, *, confidential, get_password, http_client, sleep, run_command, find_command)` | query | adds two test hooks to today's | a `Provider` | Keychain or Claude login | adds `bad_config`, `command_not_found`, `not_logged_in` |
| `murmur set-key <name>` | CLI | hidden prompt | key stored, exit 0 | Keychain | unknown name: exit 2, nothing stored |

`providers/openrouter.py` is renamed to `openai_format.py`. The router passes OpenRouter's fixed values: address `https://openrouter.ai/api/v1`, `max_tokens_field = "max_tokens"`, `extra_body = {"provider": {"data_collection": "deny"}}`, `show_error_message = True`. For `openai`: `max_completion_tokens`, no extra body, `False`. Three reasons are added to `ProviderFailureReason` in `providers/base.py`: `bad_config`, `command_not_found`, `not_logged_in`.

**Failure mapping** for `claude_cli` (checked top to bottom; fields are from the command's JSON, observed on version 2.1.347):

| What came back | Result |
|---|---|
| No answer within `timeout_s` | process stopped, retry, then `unavailable` |
| The command cannot start (`OSError`) | `unavailable` at once, class name only |
| stdout is not a JSON object | `bad_response`, detail holds the exit code only |
| `api_error = "no_credential"`, or `api_error_status` 401 | `not_logged_in` |
| `api_error = "max_output_tokens"` | `truncated` |
| `api_error_status` 402 | `no_credits` |
| `api_error_status` 403, or `stop_reason = "refusal"` | `refused` |
| `api_error_status` 404 | `model_not_found` |
| `api_error_status` any other 4xx except 408 and 429 | `bad_request` |
| `is_error` true with `terminal_reason = "api_error"` (408, 429, 5xx, no status) | retry, then `unavailable` |
| `is_error` true otherwise, or exit code not 0 | `bad_response` |
| `is_error` false, exit code 0 | success; a `result` that is missing or not text counts as `""` and goes to the correction turn; missing `usage` counts as 0 |

When `terminal_reason = "api_error"`, the detail includes the first line of `result`, which is then Claude Code's own error text (for example a plan limit message), not model output. In every other case `result` stays out of the detail. A reached plan limit is retried like any 429: FR-PRV-05 asks for it, and it costs about 6 seconds.

**Value sourcing**:

| Action | Value | Source |
|---|---|---|
| build provider | connection type | section `type`, else the section name (*Config rules*) |
| build provider | command path | `shutil.which(command or "claude")` |
| build provider | API key | Keychain `murmur` / section name |
| command | `HOME`, `PATH`, `USER` | Murmur's own environment; `USER` falls back to `getpass.getuser()` |
| command | token cap | `max_tokens` argument, from `max_output_tokens` |
| command | time limit | section `timeout_s`, for the whole run |
| HTTP request | address | section `base_url`; fixed for `openrouter` |
| `Completion` (command) | `text` | `result` |
| `Completion` (command) | `model` | the `modelUsage` key with the most `outputTokens` (the first on a tie), used as it is, else the configured model |
| `Completion` (command) | `input_tokens` | `usage.input_tokens + usage.cache_creation_input_tokens + usage.cache_read_input_tokens` |
| `Completion` (command) | `output_tokens` | `usage.output_tokens` |
| `Completion` (command) | `cost_usd` | always `None`; `total_cost_usd` is a list price that is not billed |
| `Completion` (HTTP) | all fields | as spec 0002, summed over both replies after a cut off |
| `Summary` | `provider` | `provider.name`: the section name |

**Key invariants**:
- The confidential check stays the first line of `build_provider` (ADR-009, R3).
- Only `router.py` knows the concrete classes (R2). Only `run_command` starts a process.
- No connection in this spec is ever `is_local`. Only feature 14 may add one that is.
- The model gets no tools, no MCP servers, no settings files and an empty folder, so text in a transcript cannot make it read files or run anything.

**Security model**: single user, local process. Claude Code keeps its own login in the macOS Keychain, and Murmur never reads it. Transcript text goes to Anthropic, OpenRouter or the service Ashley configures, never audio (NFR-04). Murmur cannot read the "allow model improvement" setting, so AC-17 makes it a manual step. `--no-session-persistence` stops the command saving the transcript in `~/.claude`.

**Configuration required** (`config.example.toml` and `~/Murmur-Data/config.toml`):

```toml
[providers]
default = "claude_cli"
fallback_order = ["openrouter", "local"]   # ignored until feature 15

[providers.claude_cli]
model = "sonnet"
context_tokens = 200000

[providers.openrouter]
model = "anthropic/claude-haiku-5.5"       # backup (ADR-016); slug confirmed in build task 9
context_tokens = 200000

# [providers.openai]
# type = "openai"
# base_url = "https://api.openai.com/v1"
# model = "<model id>"
# context_tokens = 128000
# effort = "low"
```

**Critical test scenarios**:
- Happy path: a fake `run` returns the recorded success JSON, giving a full `Summary`, verifies **AC-1**, **AC-2**
- Environment: `ANTHROPIC_API_KEY` set in the test shell is absent from the command's environment, verifies **AC-2**
- Correction: bad reply then good reply, second stdin holds all three parts, verifies **AC-3**
- Logged out, and logged in with `authMethod = "api_key"`: exit 1, no meeting folder, verifies **AC-4**
- `effort = "hihg"`: `bad_config` names `effort` and does not contain `hihg`, verifies **AC-13**
- `set-key openrouter` with a broken config file still stores the key, verifies **AC-10**
- Each row of *Failure mapping*, using the recorded JSON, verifies **AC-5**
- Two `openai` sections, each with its own address and key, verifies **AC-6**, **AC-10**
- OpenRouter body equals the old one, verifies **AC-7**
- `http://example.com` refused, `http://localhost:11434/v1` accepted, `http://localhost.evil.com` refused, verifies **AC-8**
- Confidential with each type: Keychain, process and transport spies never called, verifies **AC-9**
- `length` then `stop` succeeds with 2 requests and no wait; `length` twice is `truncated`, verifies **AC-11**
- A server that puts the prompt in `error.message`: the prompt is not in the error, verifies **AC-15**

## Build plan

Skateboard: tasks 1 to 4 already give a real note through the subscription.

1. Record the command's JSON (success, logged out, cut off, bad model) as test fixtures with ids removed. Add the `conftest.py` guard, satisfies **AC-16**
2. `ProviderConfig` fields, *Config rules*, `bad_config`, satisfies **AC-12**, **AC-13**
3. `claude_cli.py`: `run_command`, `check_login`, `complete`, correction turn, failure mapping, retries, satisfies **AC-1**, **AC-2**, **AC-3**, **AC-5**, **AC-12**, **AC-15**
4. Router: choose by type, login check, confidential tests for `claude_cli`. Make the `real_network` test follow the configured default: expect that provider's name, and a cost only for `openrouter`, satisfies **AC-1**, **AC-4**, **AC-9**, **AC-16**
5. Rename `openrouter.py` to `openai_format.py` with the constructor above; `PROVIDER_CLASSES` gives way to the choice by type. `repr` shows name, model and context size, never the key or address. OpenRouter tests keep their assertions on requests, retries and errors; only imports, setup and the `repr` text change, satisfies **AC-7**
6. `type = "openai"`: address rules, key rules, `effort`, safe error details, confidential tests, satisfies **AC-6**, **AC-8**, **AC-9**, **AC-10**, **AC-12**, **AC-15**
7. `set-key` for configured names, satisfies **AC-10**
8. Repeat a cut off reply once; `general.md` version 2. This replaces the test that a cut off reply is not retried, and updates `general@1` in `render_helpers.py`, `test_summarize.py`, `test_render_markdown.py`, `test_summarize_real_network.py` and `fixtures/general-note.md`, satisfies **AC-11**, **AC-14**
9. Confirm the Haiku 5.5 slug on OpenRouter, then update `config.example.toml`. Update SRS FR-PRV-01 and FR-PRV-06 (now M1), SDD §7.1, §7.3 and §9, satisfies **AC-7**, **AC-14**
10. At the Mac, with Ashley: training setting off, real config updated, OpenRouter credits, both notes made, satisfies **AC-17**

## Consequences

**Positive**:
- Dependable summaries with no extra bill, in seconds in the 2026-12-15 test.
- A new OpenAI format service is a config edit, not a code change.

**Negative / tradeoffs**:
- The default depends on a command line tool that updates itself. A renamed flag or JSON field breaks summaries until Murmur is fixed. The `real_network` test finds it, but only when someone runs it.
- Summaries share the Pro plan limits with Ashley's own Claude Code use. A busy coding day can block them.
- The login shown on 2026-12-15 expires 2026-12-22. Unattended runs stop if it lapses.
- `sonnet` follows the newest Sonnet, so note style can change with no change here. `Summary.model` records which one answered.
- A cut off reply can now cost two requests.
- `my_actions` can hold other people's tasks, marked `(owner unclear)`. Dataview lists will show them.
- Summaries made with `general@1` must be made again before they can be rendered (`prompt_version_mismatch`). Existing notes are not affected.
- Some services accept only `max_tokens` and will refuse `max_completion_tokens`. Adding one needs a small code change.

**Neutral**:
- Claude support arrives in M1, not M4. This narrows the Deferred list in the scope.
- ADR-019 replaces ADR-018 and brings the ADR-016 model back as the backup.

## Follow-up

- [ ] Feature 9: the background service has a short `PATH`, so set `command` to the full path, and decide between the normal login and a `claude setup-token` token.
- [ ] Feature 14: Ollama's OpenAI format address cannot set the context size, so the native API in SDD §7.1 may still be the right choice for `local`.
- [ ] Feature 15: health checks can reuse `check_login`. Decide which connections a client meeting may switch to.
- [ ] Watch for `--bare` becoming the default for `-p`: that mode ignores the subscription login.
- [ ] ⚠ Not seen for real: the JSON for a reached plan limit. Save it as a fixture when it first happens.
