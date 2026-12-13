# Verify: summarize with OpenRouter · spec 0002 · updated 2026-11-22
_Steps derived from spec 0002 acceptance criteria. `/check verify` runs these; `/test` locks the durable ones. Run commands in `backend/`. Milestone 1 (build tasks 1 and 2) so far; later milestones append below._

## Commands
- [x] `uv run pytest` → all unit tests pass, `real_model` and `real_network` tests show as deselected, no network and no Keychain prompt → AC-13
- [x] `uv run pytest tests/test_guards.py -v` → 3 passed: a socket connect, `keyring.get_password` and `keyring.set_password` each raise in a unit test → AC-13
- [x] `uv run murmur set-key nope` → argparse error naming `openrouter` as the only choice, exit 2, Keychain untouched → AC-10

## Keychain (manual, real Mac)
- [x] **⚠ CRITICAL (needs Ashley at the Mac)** `uv run murmur set-key openrouter`, paste the real key with spaces around it → the key is not echoed while typing; prints `Saved the openrouter key in the Keychain.`; exit 0 → AC-10 (Ashley, 2026-12-13, new key after rotating the old one: saved message shown, exit 0. Pasted without the extra spaces, so trimming rests on `test_ac10_set_key_stores_stripped_key_in_keychain`)
- [x] **⚠ CRITICAL (needs Ashley at the Mac)** Keychain Access app, search `murmur` → one item, account `openrouter`, and its value (Show password) has no leading or trailing spaces → AC-10 (Ashley, 2026-12-13: one item, account `openrouter`, no spaces at the ends; the field shows only part of a long key, which is normal)
- [x] **⚠ CRITICAL (needs Ashley at the Mac)** `uv run murmur set-key openrouter`, press Return with nothing typed → `No key entered; nothing was saved.`, `echo $?` prints 1, the existing item is unchanged → AC-10 (Ashley, 2026-12-13: message shown and exit 1, key unchanged)
- [x] **⚠ CRITICAL (needs Ashley at the Mac)** Shell history (`history | tail -5`) and the terminal scrollback hold no key text → AC-10 (Ashley, 2026-12-13: no key text in `history | tail -5` or scrollback)

## Value sourcing
- [x] Copy `config.example.toml` to a temp file, point `MURMUR_CONFIG` at it, run `uv run python -c "from murmur.config import load_settings; print(load_settings().providers.get('openrouter'))"` → `model='openrouter/free'` (ADR-018), `timeout_s=120.0`, `max_output_tokens=8000` → AC-6
- [x] In that temp file change `model` to `anthropic/claude-sonnet-5.5` and rerun → the new model prints, with no code change (the request body check comes with milestone 2) → AC-6
- [x] Delete the `timeout_s` and `max_output_tokens` lines and rerun → defaults `120.0` and `8000`; set `timeout_s = 0` → validation error naming `timeout_s` → AC-6
- [x] `grep -rn "claude-haiku" src/` → no match (the model id lives only in config) → AC-6

## Acceptance-criteria coverage
- AC-6: all four value sourcing steps (the request `model` field check is pending milestone 2) · AC-10: unknown provider step and all four Keychain steps (the `repr(provider)`, exception, `summary.json` and `raw_response.txt` checks are pending milestones 2 and 3) · AC-13: default `pytest` and guard tests (the `real_network` gate test is pending milestone 2)
- Not yet covered: AC-1 to AC-5, AC-7 to AC-9, AC-11, AC-12 (later milestones)

---

# Milestone 2 (build tasks 3 and 4) · added 2026-11-23
_Template, provider, router and one real summary. Run commands in `backend/`. Hardening (repair, retries, `too_long`) is milestone 3._

## Commands
- [x] `uv run pytest tests/test_summarize.py tests/test_openrouter.py tests/test_router.py -q` → all pass, no network, no Keychain prompt → AC-1, AC-2, AC-4, AC-5, AC-7, AC-9, AC-10, AC-12
- [x] Set `[providers.openrouter] model` in `~/Murmur-Data/config.toml` to `openrouter/free` (ADR-018), then `uv run pytest -m real_network -q` → `1 passed` (free models can take minutes) → AC-13, AC-1
- [x] In a temp copy of the config set `model = "anthropic/claude-haiku-nope"`, point `MURMUR_CONFIG` at it, rerun `uv run pytest -m real_network` → fails with `provider_error` and `model_not_found` or `bad_request` in the detail, no key in the output → AC-13, AC-10
- [x] `grep -n "murmur.providers" src/murmur/summarize.py` → only `murmur.providers.base` → AC-5
- [x] `uv run python -c "from murmur.summarize import load_prompt_template as l; print(l('general').prompt_version)"` → `general@1` (loaded from the package, not a repo path) → AC-2
- [x] Same command with `l('lecture')` and `l('../general')` → `SummarizationFailed: unknown_meeting_type: ... available: general` → AC-2
- [x] `uv run python -c "from murmur.config import load_settings; from murmur.providers.router import build_provider; build_provider(load_settings(), confidential=True)"` → `ProviderError: confidential_refused`, and macOS shows no Keychain prompt → AC-9

## Real summary (manual, real Mac)
- [x] With the real config fixed, run a one off summary of the milestone 1 fixture into a temp folder (`summarize_transcript` then `write_summary_file`), open `summary.json` → `content` has `title` plus all 7 `general` keys, `my_actions` items are `{task, due}`, `prompt_version` is `general@1`, `created_at` ends in a timezone offset, no `summary.json.tmp` left → AC-1, AC-12
- [x] `grep -c "sk-or-" summary.json` → `0` → AC-10

## Value sourcing
- [x] Render the prompt with `meeting_date=date(2026, 1, 5)` → `Date: 2026-01-05.`; change it to `2026-12-31` → the line follows (from `meeting.meeting_date`, not the clock) → AC-2
- [x] Render with `client=None` → `Client: n/a.`; with `client="Acme"` → `Client: Acme.` → AC-2
- [x] Render a transcript with `speaker_labels=False`, then `True` → the "no speaker labels" note appears only in the first → AC-2
- [x] Rendered transcript lines equal the lines of `write_transcript_files`' `transcript.md` for the same transcript, including a segment past one hour (`[01:02:05]`) → AC-2
- [x] Section keys line lists `title, summary, key_points, decisions, my_actions, their_actions, open_questions, people_mentioned` in template order → AC-2
- [x] Request `model`, `max_tokens` and read timeout follow `[providers.openrouter]` `model`, `max_output_tokens`, `timeout_s`: change each in a temp config and capture the request (`tests/test_openrouter.py` `test_ac7_*`, `test_ac6_*`) → AC-6, AC-7
- [x] `build_provider` copies `retry.max_attempts` and `retry.base_delay_s` onto the provider (`test_ac9_non_confidential_returns_the_default_provider_from_config`) → AC-9
- [x] **⚠ CRITICAL (needs Ashley at the Mac)** Key comes from Keychain service `murmur`, account `openrouter`: rename the item in Keychain Access → `api_key_missing` naming `murmur set-key openrouter`; rename back → works → AC-10 (2026-12-13, `build_provider` check run by Claude: key present → `OpenRouterProvider`; Account changed to `openrouterx` → `api_key_missing: no openrouter key in the Keychain; run murmur set-key openrouter`; changed back → `OpenRouterProvider`)
- [x] `Summary.model` is the model the response names, not the config value (in the real run it may carry a date suffix); with no `model` in the response it falls back to config (`test_missing_usage_and_model_fall_back_to_defaults`) → AC-1
- [x] `input_tokens`, `output_tokens`, `cost_usd` come from `usage`; with no `usage` → `0, 0, None` → AC-1
- [x] `created_at` is the value passed in; a naive datetime is rejected → AC-12

## Acceptance-criteria coverage (milestone 2)
- AC-1: test suite, real network gate, real summary · AC-2: package load, unknown type, all render rows · AC-4: `test_ac4_*` · AC-5: grep plus `test_ac5_*` · AC-6: request model row · AC-7: request shape rows · AC-9: confidential command, retry row · AC-10: wrong slug, key grep, Keychain rename · AC-12: real summary, created_at row · AC-13: real network gate
- Still open for milestone 3: AC-3 (repair, corrective turn, `write_raw_response`), AC-8 (retries, `Retry-After`, 200 with `error`, `finish_reason`), AC-11 (`too_long`)

---

# Milestone 3 (build tasks 5 to 7) · added 2026-12-13
_Hardening. Run from `backend/`. The scripted checks run the real `OpenRouterProvider` and real `httpx` against a local HTTP server that plays OpenRouter's replies, with real waits (`base_delay_s = 0.2`)._

## Commands
- [x] `uv run python verify_0002.py` (scratch script, 2026-12-13) → 39 of 39 checks pass → AC-1 to AC-4, AC-7, AC-8, AC-10 to AC-12
- [x] `printf '\n' | uv run murmur set-key openrouter` → `No key entered; nothing was saved.`, exit 1 → AC-10

## Repair and corrective turn
- [x] A reply inside a code fence with chatter around it → parsed in one call → AC-3
- [x] `not json at all`, then a good reply → 2 calls, messages `user, assistant (the bad reply), user (the corrective text)`, `Summary.model` is the second reply's model → AC-3
- [x] Bad twice → `invalid_json`, detail names only the problems (no reply text), `raw_replies` holds both → AC-3
- [x] `write_raw_response` → `bad one\n--- reply 2 ---\n{"title": ""}`, no key in the file → AC-3, AC-10

## Retries and error mapping
- [x] 503, 503, 200 → success, gaps 0.2 s then 0.4 s; 503 three times → `unavailable`, no wait after the last → AC-8
- [x] 429 with `Retry-After: 1` → waits 1.0 s → AC-8
- [x] 400, 401, 402, 403, 404, 418 → `bad_request`, `auth_failed`, `no_credits`, `refused`, `model_not_found`, `bad_request`, one call each → AC-8
- [x] 200 with `error.code` 502 → retried; body not JSON → `bad_response`; `finish_reason` `length` → `truncated`, `content_filter` → `refused`; `content: null` → corrective turn → AC-8
- [x] A real read timeout (server sleeps past `timeout_s`) → retried; connection refused three times → `unavailable` → AC-8
- [x] Bad reply, then 503, 503, 200 on the corrective call → success after 4 requests (its own retry budget) → AC-8
- [x] Real OpenRouter with a fake key → `auth_failed: HTTP 401: User not found.`, key absent from `repr` and the error → AC-8, AC-10

## Too long
- [x] `context_tokens = 3000`, `max_output_tokens = 500`, long transcript → `too_long: estimated 7844 tokens, budget 1500`, no request reached the server → AC-11

## Acceptance-criteria coverage (milestone 3)
- AC-3, AC-8, AC-11: all rows above
- Still manual for Ashley (unticked above): the four Keychain steps in milestone 1 and the Keychain rename step in milestone 2 → AC-10

