# Verify: transcription · spec 0001 · updated 2026-11-22
_Steps derived from spec 0001 acceptance criteria. `/check verify` runs these; `/test` locks the durable ones. Run commands in `backend/`._

## Commands
- [x] `uv run pytest` → all unit tests pass, the 7 real model tests show as deselected, about 1 s, no network → AC-8
- [x] `uv run pytest -m real_model` → 7 passed (m4a, mp4, silence, faint noise, room noise, quiet speech, offline rerun) → AC-1, AC-3, AC-4, AC-9

## Real recordings (manual)
- [x] A real Voice Memos `.m4a` through `transcribe_audio_file(path, TranscriptionConfig())` → at least one segment, ordered by `start`, every `speaker` null, `speaker_labels` false, `language` `en`, `transcription_model` equals the configured model → AC-1, AC-2 (run 2026-11-22 on a generated stand-in, Ashley's call: 47 s two voice conversation, AAC mono 48 kHz, room noise; 8 segments, en)
- [x] A Zoom cloud `.mp4` (or a `.mov` screen recording) → transcribes through the same call, no extraction step → AC-3 (run 2026-11-22 on a generated stand-in, Ashley's call: 145 s, H.264 640x360, AAC stereo 32 kHz; also .mov and .webm; 24 segments)
- [x] 30 s recorded with the mic muted → `TranscriptionFailed` `no_speech`, `detail` reads `<path>: only x.xx s above -45 dBFS`, nothing written → AC-4 (run 2026-11-22 on a generated stand-in, Ashley's call: noise floor 0.00 s loud, plus keyboard clicks 1.29 s; both no_speech)
- [x] A `.txt` renamed to `.m4a`, and a path that does not exist → `audio_unreadable`; `detail` holds the path and the cause, no transcript text → AC-5
- [x] `write_transcript_files` into a temp folder → `transcript.json` and `transcript.md` exist, no `.tmp` left, each Markdown line is `**[HH:MM:SS]** text`; `Transcript.model_validate_json` on the JSON gives an equal object → AC-6, AC-7

## Value sourcing
- [x] `transcription.language = "auto"` in a temp config (`MURMUR_CONFIG`) → Whisper gets `language=None`, and `Transcript.language` is the detected code; set `"en"` and it is passed through → AC-2
- [x] Change `transcription.model` in a temp config → that exact string is passed to Whisper and recorded in `transcription_model` → AC-1, AC-2
- [x] Loud seconds edge: the room noise clip (seed 1) reports about 1.17 s and fails; the quiet sentence said twice reports about 3.66 s and passes → AC-4
- [x] A recording where speech starts late: the first segment's `HH:MM:SS` comes from `Segment.start` rounded down (known limit: Whisper may stamp it 0.0 s, spec 0001 Consequences) → AC-6

## Acceptance-criteria coverage
- AC-1: real model run, Voice Memos step, model value step · AC-2: Voice Memos step, both value sourcing config steps · AC-3: real model run, Zoom mp4 step · AC-4: real model run, muted mic step, loud seconds edge · AC-5: unreadable file step · AC-6: write step, late speech step · AC-7: write step · AC-8: default `pytest` · AC-9: real model run (offline rerun)
