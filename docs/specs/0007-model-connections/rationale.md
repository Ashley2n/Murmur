# 0007. Model connections: rationale

Build spec: [index.md](index.md).

## Context

> ⚠️ Premise note: "support the most common ways to connect" is wider than the problem. Murmur has one user and one job for a model, and OpenRouter already reaches OpenAI, Claude and Gemini models with one key. What was broken is dependability: 3 of 7 free summaries failed on 2026-12-15. The subscription fixes that. The OpenAI format part is kept because it is small: the request shape is already in the code.

Murmur can reach only OpenRouter, at an address fixed in code. ADR-018 chose `openrouter/free` for the build, limited to test recordings. That setting picks a different model for each request, so some runs end cut off and the whole note is lost.

Ashley pays for a Claude Pro plan and wants Murmur to use it. ADR-008 planned this for M4. Feature 9 will run Murmur with nobody watching, so the default has to be dependable before then.

Transcripts hold other people's words. Confidential meetings must never reach a cloud service (ADR-009), and that rule must survive every new connection.

## Options considered

### Option 1: `claude_cli` plus one shared OpenAI format provider

Add a provider that runs `claude -p`. Turn the OpenRouter class into a general one with a configurable address.

**Pros**: dependable default with no extra bill; new services by config; reuses tested retry and error code.
**Cons**: depends on a command line tool's output; changes a working provider.

### Option 2: `claude_cli` only

Leave OpenRouter alone.

**Pros**: smallest change that fixes the problem.
**Cons**: another service later means reopening the same code; does not meet the wish for common connection types.

### Option 3: Both, plus the direct Claude API

**Pros**: official API with no command line tool in between.
**Cons**: a third request format and a separate bill; OpenRouter already offers Claude models (ADR-008).

### Option 4: Stay on OpenRouter with paid Haiku 5.5

The ADR-016 plan, one config line.

**Pros**: no code at all; normal API key; works unattended.
**Cons**: a monthly bill, though a small one; leaves the paid subscription unused; still a single company.

## Rationale

Option 4 is the strongest rival, because it needs no code. It loses as the default because Ashley already pays for the subscription and it gave the best result in the test, but it stays as the backup. Option 1 beats Option 2 because the OpenAI format is already what the code sends, so the extra work is mostly config rules. Option 3 adds a format and a bill without reaching a model the others cannot.

| Decision | Options considered | Why this one | Risk / tradeoff | Source |
|---|---|---|---|---|
| Subscription is the default | paid Haiku, `openrouter/free` | Passed 4 of 4 in the test; no new bill | Shares plan limits; login can lapse | Ashley 2026-12-15; *Evidence*; [plan limits][credits] |
| Model `sonnet` | pinned id, `haiku` | Best result; said when owners were unclear | Can change with a new release | Ashley 2026-12-15; *Evidence* |
| Client meetings allowed, training off | tests only, never | 30 day retention instead of 5 years | Murmur cannot check the setting | Ashley 2026-12-15; [data usage][data] |
| Normal login | one year token, both | Nothing new to store | May lapse while unattended | Ashley 2026-12-15; [authentication][auth] |
| Stop on failure | switch now, `--provider` | Feature 15 designs switching once | Manual step to recover | Ashley 2026-12-15 |
| Any name plus `type` | one section, built in list | Several services, no new code | More config rules | Ashley 2026-12-15 |
| `localhost` is never private | block it, trust it | Ollama can pass requests to its cloud | Confidential waits for feature 14 | Ashley 2026-12-15; [Ollama][ollama] lists a cloud address; ADR-009 |
| Retry a cut off reply once | fail, raise the limit | The same recording passed on other tries | Can double the cost of a call | Ashley 2026-12-15; spec 0006 `verify.md` |
| Optional `effort` | `low` everywhere, none | Thinking counts toward the reply limit | Not every model takes every level | Ashley 2026-12-15; [OpenRouter][reasoning] |
| Unclear tasks in `my_actions`, marked | open questions, no rule | Ashley would rather see them than miss them | Task list holds others' work | Ashley 2026-12-15 |
| Backup is paid Haiku 5.5 | free, Sonnet 5.5 | Dependable, and used only when needed | Needs credits | Ashley 2026-12-15; ADR-016 |
| Minimal environment for the command | remove known variables | An API key in the environment wins over the login in `-p` | Breaks if Claude Code needs another variable | [authentication][auth]; *Evidence* |
| `cost_usd` is `None` | store the list price, store 0 | Nothing is billed per call | No usage cost in `summary.json` | *Evidence* (`costBasis: list`) |
| No `--json-schema` flag | use it | The prompt names the keys and Murmur already validates | May need the correction turn more often | ⚠ unsourced (Claude's call); runs without it passed 4 of 4 |
| No repeat of a cut off reply for `claude_cli` | repeat as for HTTP | The command made 4 turns by itself before giving up | One less chance | *Evidence* |
| `max_completion_tokens` for `openai` | `max_tokens` | `max_tokens` is deprecated | Some services only know the old name | [OpenAI][openai]; [Ollama][ollama] takes both |
| Only a `claude.ai` login passes the check | any login | A Console login would bill per call | Feature 9 must widen this for a token | Cross check; Ashley 2026-12-15 |
| Retry a plan limit like any 429 | fail at once | FR-PRV-05 requires it for 429 | About 6 s wasted | Ashley 2026-12-15; SRS FR-PRV-05 |
| `subprocess.run`, no process group code | `Popen` with `killpg` | It stops the command on a timeout or Ctrl+C, and the command has no tools to start others | Would miss grandchildren | ⚠ unsourced (Claude's call); proven by the AC-5 test |
| Hide `error.message` from unknown servers | show it | A server may repeat the prompt | Less helpful errors | NFR-08; ⚠ unsourced that any server does this |

## Evidence

**Model comparison**, 2026-12-15, one 46 s mock transcript with Murmur's own prompt and checks. One short, clean recording is a hint, not proof.

| Model | Passed | Time | Note |
|---|---|---|---|
| Sonnet 5.5, subscription | 2 of 2 | 4 to 5 s | said task owners were unclear |
| Haiku 5.5, subscription | 2 of 2 | 3 to 4 s | gave Ashley both people's tasks |
| muse-ember-1.1, free | 4 of 4 | 7 to 23 s | one run missed the decisions; listed to expire 2026-12-16 |
| glm-5.3, free | 1 of 8 | | HTTP 429 |
| gemma-4, free | 0 of 12 | | HTTP 429 |
| flint-v1.1, free | 0 of 2 | 294 s | used all 8,000 tokens thinking |
| nemotron, free | 0 of 4 | | 404, blocked by `data_collection: deny` |

**Command checks**, 2026-12-15, Claude Code 2.1.347:
- Success: exit 0, `is_error: false`, `result`, `stop_reason: end_turn`. `usage.input_tokens` was 2 while `cache_creation_input_tokens` was 585, so the three input counts must be added.
- Logged out: exit 1, `api_error: no_credential`, `result: Not logged in · Please run /login`. The same error appears when `USER` is missing from the environment, even when logged in.
- Cut off (limit set to 60): exit 1, `api_error: max_output_tokens`, `num_turns: 4`.
- Unknown model: exit 1, `api_error_status: 404`.
- Unknown `--effort` value: ignored with a warning, exit 0. So Murmur has to check it.
- `claude auth status`: 0.07 s, exit 1 when logged out, `loggedIn` in the JSON.
- A correction turn joined into one stdin text returned clean JSON.

## Cross check

Sonnet 5.5 read the draft on 2026-12-15 and raised 15 points. Ashley approved the fixes for the order of checks, config typos, `set-key` states, the login check, plan limit retries, cost after a cut off reply and the default in code. Two points were not taken: extra code to stop child processes (see the table), and doubt that OpenRouter accepts `reasoning_effort` (its [parameters page][orparams] lists it).

## References

**Project sources**:
- ADR-008, ADR-009, ADR-016, ADR-018; specs 0002 and 0006; `docs/coding-standards.md` R2, R3, R7
- `providers/base.py` (`Provider`, `ProviderError`), `providers/router.py` (`build_provider`), `providers/openrouter.py` (`OpenRouterProvider`)

**Links** (read 2026-12-15):
- [Claude Code headless mode][headless]: JSON output, `--bare`, the 10 MB stdin limit
- [Claude Code authentication][auth]: which login wins, `claude setup-token`
- [Claude Code data usage][data]: training setting and retention
- [Claude Code legal and compliance][legal]: plan limits assume ordinary individual use; personal scripts are not mentioned
- [Plan limits and `claude -p`][credits]
- [OpenAI Chat Completions][openai] · [Ollama OpenAI compatibility][ollama] · [OpenRouter reasoning tokens][reasoning] · [OpenRouter parameters][orparams]

[headless]: https://code.claude.com/docs/en/headless
[auth]: https://code.claude.com/docs/en/authentication
[data]: https://code.claude.com/docs/en/data-usage
[legal]: https://code.claude.com/docs/en/legal-and-compliance
[credits]: https://support.claude.com/en/articles/17154008-monthly-api-credits-for-max-ultra-and-team-plans
[openai]: https://developers.openai.com/api/reference/resources/chat
[ollama]: https://docs.ollama.com/api/openai-compatibility
[orparams]: https://openrouter.ai/docs/api/reference/parameters
[reasoning]: https://openrouter.ai/docs/guides/best-practices/reasoning-tokens
