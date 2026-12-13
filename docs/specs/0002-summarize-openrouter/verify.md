# Verify: summarize with OpenRouter · spec 0002 · updated 2026-11-22
_Steps derived from spec 0002 acceptance criteria. `/check verify` runs these; `/test` locks the durable ones. Run commands in `backend/`. Milestone 1 (build tasks 1 and 2) so far; later milestones append below._

## Commands
- [ ] `uv run pytest` → all unit tests pass, `real_model` and `real_network` tests show as deselected, no network and no Keychain prompt → AC-13
- [ ] `uv run pytest tests/test_guards.py -v` → 3 passed: a socket connect, `keyring.get_password` and `keyring.set_password` each raise in a unit test → AC-13
- [ ] `uv run murmur set-key nope` → argparse error naming `openrouter` as the only choice, exit 2, Keychain untouched → AC-10

## Keychain (manual, real Mac)
- [ ] `uv run murmur set-key openrouter`, paste the real key with spaces around it → the key is not echoed while typing; prints `Saved the openrouter key in the Keychain.`; exit 0 → AC-10
- [ ] Keychain Access app, search `murmur` → one item, account `openrouter`, and its value (Show password) has no leading or trailing spaces → AC-10
- [ ] `uv run murmur set-key openrouter`, press Return with nothing typed → `No key entered; nothing was saved.`, `echo $?` prints 1, the existing item is unchanged → AC-10
- [ ] Shell history (`history | tail -5`) and the terminal scrollback hold no key text → AC-10

## Value sourcing
- [ ] Copy `config.example.toml` to a temp file, point `MURMUR_CONFIG` at it, run `uv run python -c "from murmur.config import load_settings; print(load_settings().providers.get('openrouter'))"` → `model='openrouter/free'` (ADR-018), `timeout_s=120.0`, `max_output_tokens=8000` → AC-6
- [ ] In that temp file change `model` to `anthropic/claude-sonnet-5.5` and rerun → the new model prints, with no code change (the request body check comes with milestone 2) → AC-6
- [ ] Delete the `timeout_s` and `max_output_tokens` lines and rerun → defaults `120.0` and `8000`; set `timeout_s = 0` → validation error naming `timeout_s` → AC-6
- [ ] `grep -rn "claude-haiku" src/` → no match (the model id lives only in config) → AC-6

## Acceptance-criteria coverage
- AC-6: all four value sourcing steps (the request `model` field check is pending milestone 2) · AC-10: unknown provider step and all four Keychain steps (the `repr(provider)`, exception, `summary.json` and `raw_response.txt` checks are pending milestones 2 and 3) · AC-13: default `pytest` and guard tests (the `real_network` gate test is pending milestone 2)
- Not yet covered: AC-1 to AC-5, AC-7 to AC-9, AC-11, AC-12 (later milestones)

---

# Milestone 2 (build tasks 3 and 4) · added 2026-11-23
_Template, provider, router and one real summary. Run commands in `backend/`. Hardening (repair, retries, `too_long`) is milestone 3._

## Commands
- [ ] `uv run pytest tests/test_summarize.py tests/test_openrouter.py tests/test_router.py -q` → all pass, no network, no Keychain prompt → AC-1, AC-2, AC-4, AC-5, AC-7, AC-9, AC-10, AC-12
- [ ] Set `[providers.openrouter] model` in `~/Murmur-Data/config.toml` to `openrouter/free` (ADR-018), then `uv run pytest -m real_network -q` → `1 passed` (free models can take minutes) → AC-13, AC-1
- [ ] In a temp copy of the config set `model = "anthropic/claude-haiku-nope"`, point `MURMUR_CONFIG` at it, rerun `uv run pytest -m real_network` → fails with `provider_error` and `model_not_found` or `bad_request` in the detail, no key in the output → AC-13, AC-10
- [ ] `grep -n "murmur.providers" src/murmur/summarize.py` → only `murmur.providers.base` → AC-5
- [ ] `uv run python -c "from murmur.summarize import load_prompt_template as l; print(l('general').prompt_version)"` → `general@1` (loaded from the package, not a repo path) → AC-2
- [ ] Same command with `l('lecture')` and `l('../general')` → `SummarizationFailed: unknown_meeting_type: ... available: general` → AC-2
- [ ] `uv run python -c "from murmur.config import load_settings; from murmur.providers.router import build_provider; build_provider(load_settings(), confidential=True)"` → `ProviderError: confidential_refused`, and macOS shows no Keychain prompt → AC-9

## Real summary (manual, real Mac)
- [ ] With the real config fixed, run a one off summary of the milestone 1 fixture into a temp folder (`summarize_transcript` then `write_summary_file`), open `summary.json` → `content` has `title` plus all 7 `general` keys, `my_actions` items are `{task, due}`, `prompt_version` is `general@1`, `created_at` ends in a timezone offset, no `summary.json.tmp` left → AC-1, AC-12
- [ ] `grep -c "sk-or-" summary.json` → `0` → AC-10

## Value sourcing
- [ ] Render the prompt with `meeting_date=date(2026, 1, 5)` → `Date: 2026-01-05.`; change it to `2026-12-31` → the line follows (from `meeting.meeting_date`, not the clock) → AC-2
- [ ] Render with `client=None` → `Client: n/a.`; with `client="Acme"` → `Client: Acme.` → AC-2
- [ ] Render a transcript with `speaker_labels=False`, then `True` → the "no speaker labels" note appears only in the first → AC-2
- [ ] Rendered transcript lines equal the lines of `write_transcript_files`' `transcript.md` for the same transcript, including a segment past one hour (`[01:02:05]`) → AC-2
- [ ] Section keys line lists `title, summary, key_points, decisions, my_actions, their_actions, open_questions, people_mentioned` in template order → AC-2
- [ ] Request `model`, `max_tokens` and read timeout follow `[providers.openrouter]` `model`, `max_output_tokens`, `timeout_s`: change each in a temp config and capture the request (`tests/test_openrouter.py` `test_ac7_*`, `test_ac6_*`) → AC-6, AC-7
- [ ] `build_provider` copies `retry.max_attempts` and `retry.base_delay_s` onto the provider (`test_ac9_non_confidential_returns_the_default_provider_from_config`) → AC-9
- [ ] Key comes from Keychain service `murmur`, account `openrouter`: rename the item in Keychain Access → `api_key_missing` naming `murmur set-key openrouter`; rename back → works → AC-10
- [ ] `Summary.model` is the model the response names, not the config value (in the real run it may carry a date suffix); with no `model` in the response it falls back to config (`test_missing_usage_and_model_fall_back_to_defaults`) → AC-1
- [ ] `input_tokens`, `output_tokens`, `cost_usd` come from `usage`; with no `usage` → `0, 0, None` → AC-1
- [ ] `created_at` is the value passed in; a naive datetime is rejected → AC-12

## Acceptance-criteria coverage (milestone 2)
- AC-1: test suite, real network gate, real summary · AC-2: package load, unknown type, all render rows · AC-4: `test_ac4_*` · AC-5: grep plus `test_ac5_*` · AC-6: request model row · AC-7: request shape rows · AC-9: confidential command, retry row · AC-10: wrong slug, key grep, Keychain rename · AC-12: real summary, created_at row · AC-13: real network gate
- Still open for milestone 3: AC-3 (repair, corrective turn, `write_raw_response`), AC-8 (retries, `Retry-After`, 200 with `error`, `finish_reason`), AC-11 (`too_long`)
