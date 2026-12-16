# Verify: `murmur process` end to end · spec 0006 · updated 2026-12-15
_Steps derived from spec 0006 acceptance criteria. `/check verify` runs these; `/test` locks the durable ones. Run commands in `backend/`. Test recordings only, never a client meeting (ADR-018): the transcript goes to OpenRouter._

## Commands
- [x] `uv run pytest` → all unit tests pass, `real_model` and `real_network` tests show as deselected → AC-1 to AC-10
- [x] `uv run murmur process <recording> --confidential; echo $?` → the "not available yet (feature 16); nothing was processed" message, exit 2, no new folder in `~/Murmur-Data/meetings` → AC-8
- [x] `uv run murmur process missing.m4a; echo $?` → `No such file: missing.m4a`, exit 2, no new folder → AC-5
- [x] `uv run murmur process <recording> --type nope; echo $?` → one line that lists the available types, exit 2, no new folder → AC-5

## Failure paths and reruns (scratch config: copy of the real one with `vault` and `data_root` in a temp folder, through `MURMUR_CONFIG`)
- [x] Broken TOML → `Could not load the config: TOMLDecodeError: …`, exit 2; a two line `--client` → `--client must be one line`, exit 2; no folder made → AC-5
- [x] `default = "claude_cli"` → `Failed at summarizing: unknown_provider`, exit 1, no folder made, no transcription → AC-6
- [x] A text file named `.m4a` → `Failed at transcribing: audio_unreadable`, its detail and the meeting folder, exit 1 → AC-7
- [x] Ctrl+C (SIGINT) during the summary → `Interrupted.` and the meeting folder, exit 130, transcript files kept → AC-7
- [x] Run the same file twice with a client not in the config → the "not in config.toml clients" note, two meeting ids, two notes → AC-5, AC-10

## Test recording (real config, real vault)
- [x] Make a test recording of about a minute (a made up meeting with one decision and one task; a generated mock recording is accepted, Ashley, 2026-12-15), then run:
  ```zsh
  uv run murmur process <recording> --client "Acme" > out.txt; echo $?; wc -l < out.txt; cat out.txt
  ```
  → exit 0; `out.txt` holds exactly one line, the note's absolute path; the three progress lines show in the terminal, not in `out.txt` → AC-1, AC-11
- [x] The new folder in `~/Murmur-Data/meetings/` is named after the recording's modified time in local time (`stat -f %Sm <recording>`) and holds exactly `transcript.json`, `transcript.md` and `summary.json`; the recording is still in place and unchanged → AC-2, AC-3
- [x] The note's frontmatter has that same `meeting_id`, `created` equal to the recording's date, `meeting_type: general`, `client: Acme`, `confidential: false` and `consent: null` → AC-4
- [x] Open the note in Obsidian → it opens cleanly, frontmatter shown as Properties (`evidence/01-note-properties.jpg`) → AC-4, AC-11
- [ ] **⚠ CRITICAL (needs Ashley at the Mac)** Click the note's transcript link → `transcript.md` in the meeting folder opens → AC-4, AC-11
- [ ] Afterwards, delete `out.txt`, the test note and its meeting folder

_Rehearsal, 2026-12-15, during `/develop`, with a 17 second clip made by `say -v Samantha` (a stand in, not a real recording, so no box is ticked): exit 0; `out.txt` had one line; the folder was `2026-12-15_2035_4507` for a file modified at 20:35, with the three expected files; the clip's checksum did not change; the frontmatter was right with no client given. The run took 5 min 3 s, nearly all of it in the summary call to `openrouter/free`. mlx-whisper's "Fetching 4 files" bar went to stderr. The note was not opened in Obsidian._

_`/check verify`, 2026-12-15: 452 unit tests pass. Mock meeting of 46 seconds (two `say` voices), `--client "Acme"`: exit 0 in 45 s, one line in `out.txt`, folder `2026-12-15_2043_6c50` for a file modified at 20:43, three files, checksum unchanged, frontmatter right. The link's target file exists, but nobody has clicked the link yet._

_Finding: of 7 runs that day that reached the summary and were left to finish, 3 failed with `provider_error`, `truncated: HTTP 200 with finish_reason length`. `openrouter/free` picks a different model per call, and the same recording passed on other tries, so spec 0002's reason for not retrying `truncated` ("the same request would be cut off the same way") does not hold for this model setting. The failure handling itself met AC-7: clear message, transcript kept._
