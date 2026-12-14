# Verify: render the vault note · spec 0005 · updated 2026-12-13
_Steps derived from spec 0005 acceptance criteria. `/check verify` runs these; `/test` locks the durable ones. Run commands in `backend/`. AC-15 is the manual "done when": a scratch vault first, then once in the real vault. The vault housekeeping at the end is yours, not a code tick._

## Commands
- [x] `uv run pytest` → all unit tests pass, `real_model` and `real_network` tests show as deselected, no network and no Keychain prompt → AC-1 to AC-14, AC-16
- [x] `grep -rn "02-Areas" src/murmur/render.py src/murmur/templates/` → no match (the meetings folder comes from `paths.vault_meetings_subdir`) → AC-1, AC-12

## Setup (scratch vault and render command)
- [x] Make a scratch vault, two meeting folders with a `transcript.md` each, and a temp config pointing at the scratch vault:
  ```zsh
  export V=/tmp/murmur-verify-0005
  mkdir -p "$V/vault" "$V/meetings/2026-10-12_1430_a1b2" "$V/meetings/2026-10-12_1500_c0de"
  for m in 2026-10-12_1430_a1b2 2026-10-12_1500_c0de; do printf '# Transcript\n\n[00:00:05] Test line.\n' > "$V/meetings/$m/transcript.md"; done
  sed "s|^vault = .*|vault = \"$V/vault\"|" config.example.toml > "$V/config.toml"
  export MURMUR_CONFIG="$V/config.toml"
  ```
- [x] Render one note per run with the public API (`render_note(summary, transcript, details, paths)`). The first argument is the meeting id, the second `confidential` or `normal`; the summary is the golden example's, plus one key point holding Obsidian syntax to prove it stays text:
  ```zsh
  uv run python -c '
  import sys
  from datetime import datetime, timezone
  from pathlib import Path
  from murmur.config import load_settings
  from murmur.render import NoteDetails, render_note
  from murmur.summarize import Summary
  from murmur.transcribe import Transcript

  meeting_id, mode = sys.argv[1], sys.argv[2]
  summary = Summary(
      content={
          "title": "Acme Q4 Scope Review",
          "summary": "We agreed the Q4 scope and moved the launch to November.",
          "key_points": ["Scope cut to three features", "Budget #budget moved, see [[Q1 plan]] and `$= dv.el(\"b\", \"x\")`"],
          "decisions": [],
          "my_actions": [{"task": "Send revised scope", "due": "Thursday"}, {"task": "Book the review room", "due": None}],
          "their_actions": [],
          "open_questions": [],
          "people_mentioned": ["Dana"],
      },
      provider="openrouter", model="openrouter/free", prompt_version="general@1",
      input_tokens=0, output_tokens=0, cost_usd=None,
      created_at=datetime(2026, 10, 12, 15, 0, tzinfo=timezone.utc),
  )
  transcript = Transcript(
      transcription_model="mlx-community/whisper-large-v3-turbo", language="en", speaker_labels=False,
      segments=[{"start": 0.0, "end": 2534.9, "text": "Test line.", "speaker": None}],
  )
  details = NoteDetails(
      meeting_id=meeting_id, meeting_date="2026-10-12", meeting_type="general", client="Acme",
      confidential=(mode == "confidential"), consent=None,
      meeting_folder=Path("/tmp/murmur-verify-0005/meetings") / meeting_id,
  )
  print(render_note(summary, transcript, details, load_settings().paths))
  ' 2026-10-12_1430_a1b2 normal
  ```
  → prints `$V/vault/02-Areas/Meetings/2026-10-12-acme-q4-scope-review.md`; `README.md` is beside it → AC-1, AC-8
- [x] Run it again with `2026-10-12_1500_c0de confidential` → prints `…/2026-10-12-acme-q4-scope-review-2.md` (same title, another meeting) → AC-2, AC-7
- [x] Run the first command again unchanged → prints the first path again, no `-3` file appears → AC-10

_Commands and setup above ran 2026-12-13 by `/check verify` (scratch vault in the session scratchpad instead of `/tmp`, plus one extra key point with a bare URL and `|`): 383 passed; renders gave the plain name, `-2`, then the plain name again; link count 1, no `.tmp` left._

## Scratch vault in Obsidian (manual, real Mac)
- [ ] **⚠ CRITICAL (needs Ashley at the Mac)** Obsidian, Open folder as vault, `/tmp/murmur-verify-0005/vault`; Settings, Community plugins, install and enable Dataview → the vault opens with no errors
- [ ] **⚠ CRITICAL (needs Ashley at the Mac)** Open the first note → it opens cleanly; the frontmatter shows as Properties (`title`, `tags` as two tags, `created` as a date, `duration` `42m`, `client` `Acme`, `confidential` unticked, `consent` empty); sections in order Summary … People mentioned; empty sections say `None.` → AC-3, AC-4, AC-15
- [ ] **⚠ CRITICAL (needs Ashley at the Mac)** In reading view the second key point reads literally `Budget #budget moved, see [[Q1 plan]] and` followed by the backtick text: no tag, no link, no code span, nothing Dataview ran → AC-16, AC-15
- [ ] **⚠ CRITICAL (needs Ashley at the Mac)** In a scratch note, paste the escaped lines `See https\://example.com and www\.example.com` and `\| a \| b \|` then `\| --- \| --- \|` (what the renderer writes for a bare URL and a table attempt) → in reading view the first reads `See https://example.com and www.example.com` as plain text that is not clickable, the next two show as text with their `|` characters and not as a table. If either is clickable or a table, note it here and in the spec's Follow-up (⚠ unsourced until this check) → AC-16, AC-15
- [ ] **⚠ CRITICAL (needs Ashley at the Mac)** Open the `-2` note → a `Confidential` warning callout sits above `## Summary`; the first note has none → AC-7, AC-15
- [ ] **⚠ CRITICAL (needs Ashley at the Mac)** In a new note in the scratch vault, add a `dataview` code block with `TABLE meeting_type, duration, client FROM "02-Areas/Meetings" WHERE meeting_id` → two rows, `general`, `Acme`, and `duration` shown as a duration (for example `42 minutes`), not as the text `42m`. If it shows as text, note it here and in the spec's Follow-up (the ⚠ unsourced Dataview duration item) → AC-13, AC-15
- [ ] **⚠ CRITICAL (needs Ashley at the Mac)** In the same note, a `dataview` block with `TASK FROM "02-Areas/Meetings"` → the four tasks appear (`Send revised scope (due: Thursday) #meeting` and `Book the review room #meeting`, once per note); ticking one in the query ticks it in the note → AC-5, AC-15
- [ ] **⚠ CRITICAL (needs Ashley at the Mac)** Click the `transcript.md` link at the bottom of a note → the matching `/tmp/murmur-verify-0005/meetings/<meeting_id>/transcript.md` opens; the note itself holds no transcript text and has an empty line before the `---` above the link → AC-6, AC-15
- [ ] **⚠ CRITICAL (needs Ashley at the Mac)** Settings, Dataview, "Enable inline JavaScript queries": write down whether it is on or off here (escaping blocks `$=` either way; off is the safer setting) → AC-15

## Real vault (manual, real Mac, once)
_Do the vault housekeeping below first, so the vault's git never picks up the test note._
- [ ] Point a temp config at the real vault: `cp config.example.toml "$V/config-real.toml"`, check its `vault` line is `/Users/aa/Documents/03-Resources/MyVault`, then `export MURMUR_CONFIG="$V/config-real.toml"`
- [ ] Rerun the render command with `2026-10-12_1430_a1b2 normal` → prints `/Users/aa/Documents/03-Resources/MyVault/02-Areas/Meetings/2026-10-12-acme-q4-scope-review.md` (or a `-2` name if one already exists); `README.md` is created only if the folder had none → AC-1, AC-8, AC-12
- [ ] `ls -la "/Users/aa/Documents/03-Resources/MyVault/02-Areas/Meetings/" | grep -e acme -e '\.tmp'` → the note is there and no `.2026-10-12_1430_a1b2.md.tmp` is left; `stat -f %l <note>` → `1` (the hard link worked and the `.tmp` name was removed) → AC-9, AC-15
- [ ] **⚠ CRITICAL (needs Ashley at the Mac)** In the real vault, the note opens cleanly with its Properties, shows up in the same Dataview `TABLE` and `TASK` queries, and its transcript link opens → AC-15
- [ ] Delete the test note from the real vault afterwards (keep `README.md`) and `rm -rf /tmp/murmur-verify-0005`

## Vault housekeeping (manual, yours, not a code tick)
- [ ] Add these two lines to `/Users/aa/Documents/03-Resources/MyVault/.gitignore`, then `git -C /Users/aa/Documents/03-Resources/MyVault check-ignore -v 02-Areas/Meetings/2026-10-12-acme-q4-scope-review.md` → names the first line, and `git -C /Users/aa/Documents/03-Resources/MyVault check-ignore 02-Areas/Meetings/README.md` → prints nothing (the README stays tracked) → spec 0005 Security model
  ```gitignore
  02-Areas/Meetings/*
  !02-Areas/Meetings/README.md
  ```
- [ ] **⚠ CRITICAL (needs Ashley at the Mac)** System Settings, your Apple Account, iCloud, iCloud Drive: is "Desktop & Documents Folders" on? Write the answer here with the date. If on, the vault and its meeting notes (client names, confidential flags) sync to iCloud; decide whether that is acceptable before the first real meeting → spec 0005 Security model, Follow-up (⚠ unsourced iCloud item)

## Acceptance-criteria coverage
- AC-1, AC-8, AC-12: render command (scratch and real) · AC-2: second render · AC-3, AC-4: Properties and section check · AC-5: `TASK` query · AC-6: transcript link · AC-7: confidential render and callout · AC-9: `.tmp` and link count check · AC-10: rerun of the first command · AC-13: Dataview `duration` column · AC-14: unit tests only · AC-15: every manual step above · AC-16: key point read literally in reading view
