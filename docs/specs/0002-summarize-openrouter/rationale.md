# 0002. Summarize a transcript with OpenRouter: rationale

Decision record for [index.md](index.md). `/develop` does not need this file.

## Context

Feature 4 (M1.3) is the step between a transcript (spec 0001) and a vault note (feature 5). It has to turn one to two hours of speech into the same structured sections every time, through a cloud model, for about 30 meetings a month (basis: [PRD](../../prd.md) G7, NFR-09: under $5 a month).

The forces:
- **Shape must be checkable.** ADR-014 makes the model return JSON for declared sections, so the reply must be validated and repaired, not trusted (FR-SUM-02). Models wrap JSON in code fences, drop empty keys, and some providers ignore schema hints.
- **Two safety rules are already decided.** Keys only in the Keychain (NFR-05) and confidential meetings never reach a cloud provider (ADR-009, R3). The confidential feature itself (16) comes later, so this feature must not open a gap in the meantime.
- **Pluggable providers.** ADR-008 and R2 put every provider behind one protocol and one router, with health checks and fallback in feature 15 and the local model in feature 14. Feature 4 must fit that shape without building those features early (R13).
- **Testable without the network** (R9) and stages free of hidden config, clock or I/O (R1).
- **The model is undecided** (ADR-016 reserved), and the OpenRouter catalog changes every few months.

Scope: single user, personal project, Python 3.12 backend (`AGENTS.md`). Client meetings that are not confidential still contain client details, so data handling at the provider matters.

## Options considered

### Option 1: Thin OpenRouter provider on httpx, our own templates and validation (chosen)

A small `httpx` call to `/api/v1/chat/completions`, our retry rules, and pydantic models built from the template's sections (basis: SDD §7.1, §7.5; R12 approves httpx).

**Pros**: matches the SDD and ADR-008 shape exactly; retry rules are exactly FR-PRV-05; every error is mapped to a named reason; easy to fake with `httpx.MockTransport`.
**Cons**: we write and test the retry, error mapping and repair code ourselves (roughly 150 lines).

### Option 2: OpenAI Python SDK pointed at OpenRouter's base URL

The `openai` package speaks the same chat completions format and has retries and timeouts built in.

**Pros**: less HTTP code; typed responses.
**Cons**: a package the SDD does not name (R12); its retry rules differ from FR-PRV-05 and are harder to pin in tests; it does not model OpenRouter's extras (`provider`, `usage.cost`, a 200 reply carrying an `error` object), so those need workarounds anyway.

### Option 3: A structured output or multi provider LLM library

A library that wraps many providers and retries until the output fits a pydantic model.

**Pros**: schema retries and provider switching in one package.
**Cons**: duplicates the router ADR-008 already defines; hides how many paid calls happen; a heavy dependency for one HTTP call; the confidential guarantee would then depend on a third party's routing.

## Rationale

Option 1 wins because the hard parts are policy, not plumbing: which errors retry, what counts as valid, and when to refuse a confidential meeting. Those must be exact and unit tested (R3, R9, FR-PRV-05), and a library would either hide them or force workarounds. httpx is already approved, and the code stays small enough to explain to a lead in five minutes.

Sub decisions, with the runner up:
- **Thin router that refuses 🔒** (Ashley). Keeps R2 and ADR-009 true today without pulling feature 15 forward. Runner up: no router, which leaves no place to enforce ADR-009.
- **`json_schema` sent as a hint, not required** (Ashley). Whether Haiku 5.5's endpoints enforce `json_schema` could not be verified; requiring it could turn every call into a 503. Our validation is the real check either way. Runner up: `require_parameters: true`.
- **`strict: false`, schema inlined** (cross check, applied by Ashley). Strict mode needs every field required and no `$ref`, which pydantic's schema does not give by default, so some endpoints would reject it with a 400. Runner up: no `response_format` at all (simplest), not chosen because Ashley wanted the schema sent as a hint.
- **`data_collection: "deny"`** (Ashley). Client text should not be stored or used for training by an upstream provider; Anthropic serves Haiku directly, so routing should not narrow much. Runner up: also `zdr: true`, not chosen because ZDR support for this model is unverified.
- **No `reasoning` parameter** (Ashley chose the model default over turning it off explicitly). Accepted risk: if the default includes thinking, it consumes output tokens; the 8000 token cap is the buffer.
- **`complete()` takes messages and returns `Completion`** (my call). The corrective turn needs the bad reply as an assistant message, and `summary.json` needs usage numbers. Runner up: SDD's `system, user -> str`, which cannot carry either.
- **Whole rendered template as one user message** (my call). Keeps the template file the single source of the prompt, as SDD §7.3 writes it. Runner up: split instructions into a system message, which would need a second template field.
- **`truncated` is not retried** (my call). The same request would be cut off the same way. Runner up: retry with a larger cap, which hides a config problem.
- **Both raw replies saved on `invalid_json`** (my call). The first reply usually shows the real problem. Runner up: last reply only.

### ADR-016: the OpenRouter default model

Ashley picked Claude Haiku 5.5. It leaves at least four times headroom under the $5 budget for retries, long meetings and summarizing again, and FR-PRV-02 makes switching one config line. Sonnet 5.5 is the upgrade path if summaries feel thin.

Landscape check, 2026-11-22 (one researcher pass; prices partly from search snippets, confirm on the live page in build task 1). Cost is per meeting at 30k input plus 1.5k output tokens.

| Model | Slug | In / out per 1M tokens | Per meeting | Per month (30) | Note |
|---|---|---|---|---|---|
| Claude Haiku 5.5 | `anthropic/claude-haiku-5.5` | $0.10 / $0.50 (blog) or $1 / $5 (alias page) | $0.004 to $0.04 | $0.11 to $1.13 | **chosen**; sources conflict |
| Claude Sonnet 5.5 | `anthropic/claude-sonnet-5.5` | $2 / $10 | about $0.075 | about $2.25 | best quality, near the per meeting limit at 50k input |
| Gemini 3.8 Flash | `google/gemini-3.8-flash` | $0.75 / $3.75 | about $0.028 | about $0.84 | context and JSON support unverified |
| DeepSeek V4 Flash | `deepseek/deepseek-v4-flash` | about $0.05 / $0.25 (conflicting) | under $0.003 | under $0.10 | cheapest; provider data policy unchecked |
| Qwen3.8 Flash | `qwen/qwen3.8-flash` | $0.15 / $0.47 | about $0.005 | about $0.16 | unverified details |

`json_schema` support per model: not verified for any candidate.

## References

**Project sources**:
- [PRD](../../prd.md) G7 and [SRS](../../srs.md) FR-SUM-01/02/04, FR-PRV-01/02/05, NFR-04/05/08/09
- [SDD](../../sdd.md) §7.1 to §7.5, §9, §10
- [ADR](../../adr.md) ADR-008, ADR-009, ADR-014, ADR-016
- [Coding standards](../../coding-standards.md) R1 to R13
- Spec [0001](../0001-transcription/index.md): `Transcript`, `render_markdown`, the atomic write and `extra="forbid"` patterns
- `backend/src/murmur/config.py`: `ProviderConfig`, `ProvidersConfig.get`, `RetryConfig`

**Practices & standards**:
- Validate model output against a schema and repair once, never trust it raw
- Retry only transient failures, with exponential backoff and server `Retry-After`
- Secrets in the OS keychain, never in config or logs
- Fail closed for privacy rules (refuse before any side effect)

**Links** (from the 2026-11-22 researcher check):
- OpenRouter structured outputs: https://openrouter.ai/docs/guides/features/structured-outputs
- OpenRouter provider selection (`require_parameters`, `data_collection`, `zdr`): https://openrouter.ai/docs/guides/routing/provider-selection
- OpenRouter usage accounting (`usage.cost` by default): https://openrouter.ai/docs/guides/guides/usage-accounting
- OpenRouter errors (status codes, 200 with `error`, `finish_reason`): https://openrouter.ai/docs/api-reference/errors
- OpenRouter reasoning tokens: https://openrouter.ai/docs/use-cases/reasoning-tokens
- Haiku 5.5 price (blog, Oct 2026): https://openrouter.ai/blog/insights/claude-opus-vs-sonnet-vs-haiku/
- keyring on PyPI (`get_password` returns `None` when missing): https://pypi.org/project/keyring/
