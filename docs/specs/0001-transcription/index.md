# 0001. Single track transcription with mlx-whisper

**Date**: 2026-11-22
**Status**: In Progress

_Decision history (context, options, rationale, references) is in [rationale.md](rationale.md); verify steps are in [verify.md](verify.md)._

## Summary

This spec covers how Murmur turns one recording (a voice memo, a dropped audio file, or a video) into a timestamped transcript on the Mac. It uses mlx-whisper (Apple's on device version of OpenAI's Whisper speech model). Before Whisper runs, a loudness gate (a check of how much of the audio is louder than a quiet floor) fails the recording with `no_speech` when it holds less than 2 seconds of real sound, because Whisper invents a line like "Thank you." for silence and gives no signal that it did. The result is saved as `transcript.json` (for the code) and `transcript.md` (for you to read). Two track Me/Them labels come later (feature 13), but the file format already has room for them.

## Requirements

**User stories**:
- As Ashley, I want any recording I drop in (voice memo, Zoom audio, a Zoom cloud video) turned into a timestamped transcript on my Mac, so that the summary step has accurate text and nothing leaves the machine.
- As Ashley, I want silent or empty recordings to fail clearly, so that I don't pay for an LLM call that summarizes nothing.

**Acceptance criteria**:
- **AC-1**: Given an `.m4a` voice recording with speech, `transcribe_audio_file` returns a `Transcript` with at least one segment, segments ordered by `start`, every `text` stripped and non-empty, every `speaker` null, `speaker_labels` false, and `transcription_model` equal to the configured model (FR-TRN-01, FR-TRN-04).
- **AC-2**: The configured `transcription.model` and `transcription.language` are always passed to mlx-whisper (never its `whisper-tiny` default). When language is `auto` (stored as `None`), Whisper detects it and the detected code is recorded in `Transcript.language` (NFR-07).
- **AC-3**: Video files (`.mp4`, `.mov`, `.webm`) go through the same call as audio, with no separate extraction step. A `.mp4` with speech produces a transcript (FR-ING-02).
- **AC-4**: Before Whisper runs, if the decoded audio holds less than 2.0 seconds of 30 ms frames louder than -45 dBFS, it raises `TranscriptionFailed(reason="no_speech")` and Whisper is never called. After Whisper, segments with `no_speech_prob > 0.6` or text that is empty after stripping are dropped, and if none remain it also raises `no_speech`. Either way no file is written. A 30 second silent file, a faint noise file and a room noise file (-48 dBFS) all fail this way, and a very quiet speech file (-45 dBFS, about 6.5 s long) still transcribes (FR-TRN-06).
- **AC-5**: A missing or unreadable file raises `TranscriptionFailed(reason="audio_unreadable")`. `ffmpeg` not on `PATH` raises `reason="ffmpeg_missing"`. A failed model download raises `reason="model_unavailable"`. `detail` carries the cause (file path, last line of ffmpeg's error, the download error, at most 500 characters) and never transcript text (R7, NFR-08). Any other exception is re-raised unchanged.
- **AC-6**: `write_transcript_files` writes `transcript.json` and `transcript.md` into the given folder, each through a `.tmp` file plus rename, and leaves no `.tmp` behind. If writing fails, both `.tmp` files are removed and the error is re-raised. In `transcript.md`, each segment is one line, `**[HH:MM:SS]** text` (or `**[HH:MM:SS] <speaker>:** text` when `speaker` is set) (FR-TRN-05, R6).
- **AC-7**: `transcript.json` round trips: reading it back with `Transcript.model_validate_json` gives an equal object, and a file with an unknown key is rejected (R5, R8).
- **AC-8**: The default `uv run pytest` loads no model and makes no network call (an autouse fixture blocks `socket.socket.connect`). Real model tests are marked `real_model`, are deselected by default (`addopts = "-m 'not real_model'"`), and run with `uv run pytest -m real_model` (R9).
- **AC-9**: Once the model is cached, a real model transcription run in a fresh subprocess with `HF_HUB_OFFLINE=1` succeeds, proving no network is needed (FR-TRN-01).

## Decision

**Chosen option**: Option 1: Thin wrapper over mlx-whisper, filter its segments, our own models.

`transcribe.py` exposes `transcribe_audio_file` (pure, injectable Whisper call) and `write_transcript_files` (atomic writes), raises one `TranscriptionFailed` error with a reason code, and lets mlx-whisper decode every format and download the model on first use.

**Silence rule**: A, a NumPy loudness gate on the decoded audio before Whisper (fewer than 2.0 s of frames above -45 dBFS means `no_speech`). The `no_speech_prob > 0.6` filter stays as a second line for other configurable models. Ashley chose A over C on 2026-11-22: NumPy reuses the one decode and stays unit testable; `numpy` is declared directly (R12, approved by Ashley 2026-11-22).

## Feature design

**Data model sketch** (pydantic models in `murmur/transcribe.py`, both `extra="forbid"`, R8):

| Entity | Field | Type | Required | Rule |
|---|---|---|---|---|
| `Transcript` (one per meeting, saved as `transcript.json`) | `transcription_model` | `str` | yes | the HF repo actually used |
| | `language` | `str` | yes | detected or configured code, e.g. `en` |
| | `speaker_labels` | `bool` | yes | `False` for single track |
| | `segments` | `list[Segment]` | yes | at least one, ordered by `start` |
| `Segment` (N per transcript) | `start` | `float` seconds | yes | `>= 0` |
| | `end` | `float` seconds | yes | `>= start` |
| | `text` | `str` | yes | stripped, non-empty |
| | `speaker` | `Literal["Me", "Them"] \| None` | yes, nullable | `None` when `speaker_labels` is false |

**State transitions**: none in this module. The job state machine (`transcribing` → `summarizing` or `failed`) is feature 7.

**API surface** (Python functions, called by `murmur process` in feature 6 and the job runner in feature 7; no HTTP):

| Function | Kind | Key inputs | Key outputs | Auth | Key errors |
|---|---|---|---|---|---|
| `transcribe_audio_file(audio_path, transcription_settings, run_whisper=mlx_whisper.transcribe, decode_audio=mlx_whisper.audio.load_audio)` | query, no output writes | `audio_path: Path` (req), `transcription_settings: TranscriptionConfig` (req), `run_whisper` and `decode_audio` (opt, tests inject fakes) | `Transcript` | none (local process) | `TranscriptionFailed`: `no_speech`, `audio_unreadable`, `ffmpeg_missing`, `model_unavailable` |
| `write_transcript_files(transcript, output_folder)` | command | `transcript: Transcript` (req), `output_folder: Path` (req, must exist) | `None`; writes `transcript.json`, `transcript.md` | none | `OSError` passes through (fail loudly) |
| `TranscriptionFailed(reason, detail)` | exception | `reason: Literal[...]`, `detail: str` | `.reason`, `.detail` | | |

**Value sourcing**:

| Action | Value produced | Source |
|---|---|---|
| transcribe | `transcription_model` | `transcription_settings.model` (config.toml `[transcription] model`) |
| transcribe | language passed to Whisper | `transcription_settings.language` (`None` means auto detect, `config.py` `auto_means_none`) |
| transcribe | `Transcript.language` | the `language` key of mlx-whisper's returned dict (detected, or the one passed in) |
| transcribe | `speaker_labels` | constant `False` in this single track function; feature 13 sets `True` |
| transcribe | `Segment.start`, `end`, `text` | each item of the returned `segments` list (`start`, `end`, `text`, stripped) |
| transcribe | loud seconds (the gate) | the decoded samples from `decode_audio(str(audio_path))` (16 kHz mono), split into 30 ms frames; count of frames with RMS above `LOUD_FRAME_DBFS = -45.0` times 0.03 s |
| transcribe | gate verdict | loud seconds vs the module constant `MIN_LOUD_SECONDS = 2.0` |
| transcribe | which segments are dropped | segment's `no_speech_prob` vs the module constant `NO_SPEECH_PROBABILITY_LIMIT = 0.6` (Whisper's default `no_speech_threshold`), plus blank text |
| transcribe | `speaker` | `None` (single track) |
| transcribe | failure reason | `shutil.which("ffmpeg")` is None → `ffmpeg_missing`; file missing or `decode_audio` raising `RuntimeError("Failed to load audio…")` → `audio_unreadable`; gate under 2.0 s, or nothing left after filtering → `no_speech`; `huggingface_hub` download/cache errors → `model_unavailable` |
| transcribe | `detail` | the file path plus the last line of ffmpeg's stderr, the download exception's message, for the gate `only <x.xx> s above -45 dBFS`, or after Whisper `no speech left after filtering` |
| write | `HH:MM:SS` timestamp | `Segment.start` rounded down to whole seconds |
| write | label after the timestamp | `Segment.speaker` when not `None` |

**Build details** (settled by the cross check, 2026-11-22; /develop builds exactly these):
- *Mapping Whisper segments*: keep a segment unless `segment.get("no_speech_prob", 0.0) > 0.6` or `text.strip() == ""`. Set `end = max(end, start)` so bad timings never raise. Drop first, then a stable sort by `start`. `Transcript.language` is `result["language"]`; a missing key is a bug and raises `KeyError`.
- *Decode*: `samples = decode_audio(str(audio_path))` once (mlx-whisper's own ffmpeg decode, 16 kHz mono, returns an MLX array). Convert with `np.asarray(samples)` for the gate only.
- *Loudness gate*: `FRAME_SAMPLES = 480` (30 ms at `mlx_whisper.audio.SAMPLE_RATE` 16000). Drop the trailing partial frame, reshape to frames, `frame_rms = sqrt(np.einsum("ij,ij->i", frames, frames) / FRAME_SAMPLES)` (one pass, no squared copy of the whole file), loud when `frame_rms > 10 ** (LOUD_FRAME_DBFS / 20)` (strictly greater). `loud_seconds = loud_count * FRAME_SAMPLES / SAMPLE_RATE`. Fewer than `MIN_LOUD_SECONDS` (strictly less) raises `no_speech` with detail `f"{audio_path}: only {loud_seconds:.2f} s above -45 dBFS"` (two decimals, so 1.98 s never prints as "2.0"). Audio shorter than one frame counts as 0 s. Keep it a separate pure function `count_loud_seconds(samples) -> float` so tests feed it arrays.
- *No speech after Whisper*: when the filter leaves no segment, `detail` is `f"{audio_path}: no speech left after filtering"`. A `RuntimeError` from `run_whisper` is always re-raised unchanged (Whisper no longer decodes, so "Failed to load audio" can only come from `decode_audio`).
- *Whisper call*: exactly `run_whisper(samples, path_or_hf_repo=settings.model, language=settings.language)`, passing the already decoded `samples` (mlx-whisper accepts an array and skips its own decode, so the file is decoded once). `language=None` is passed explicitly for auto. No other keyword arguments (library defaults for `condition_on_previous_text`, temperature and so on). The default `run_whisper=mlx_whisper.transcribe` is fine, since importing takes about 1 s and does not load torch (measured 2026-11-22).
- *Error classification, in this order*: (1) `not audio_path.is_file()` → `audio_unreadable`; (2) `shutil.which("ffmpeg") is None` → `ffmpeg_missing`; (3) around `decode_audio`, a `RuntimeError` whose text starts with `"Failed to load audio"` → `audio_unreadable` (zero byte files, non audio files and videos with no audio track land here); (4) the loudness gate → `no_speech`; (5) around `run_whisper`, catch `huggingface_hub.errors.LocalEntryNotFoundError`, `OfflineModeIsEnabled`, `RepositoryNotFoundError`, `HfHubHTTPError` → `model_unavailable` (`LocalEntryNotFoundError` subclasses `FileNotFoundError`, huggingface_hub 2.4.0, so never classify Whisper errors as file errors); (6) anything else from either call is re-raised unchanged. No extension check: ffmpeg decides what it can read.
- *`detail`*: path plus the last non-empty line of the error text, cut to 500 characters.
- *`TranscriptionFailed(Exception)`*: `__init__(reason, detail)` stores both and calls `super().__init__(f"{reason}: {detail}")`.
- *Model validators* (so a hand edited bad file fails on read): `segments` has `min_length=1` and must be sorted by `start`; `end >= start`; `start >= 0`; `text` is stripped and non-empty; every `speaker` is `None` when `speaker_labels` is false.
- *Markdown*: no header. One line per segment, `f"**[{h:02d}:{m:02d}:{s:02d}]** {text}"` from `int(start)` (hours not capped), or `**[..] {speaker}:** {text}`. Newlines inside text become spaces, no Markdown escaping. Lines are joined with `\n` plus a trailing newline, UTF-8.
- *JSON*: `transcript.model_dump_json(indent=2)`, UTF-8.
- *Writing*: write `transcript.json.tmp` and `transcript.md.tmp`, then `os.replace` the JSON, then the MD. On any exception, delete any `.tmp` and re-raise. A missing `output_folder` raises `OSError`. Existing files are overwritten (a retry after failure).
- *`transcription_model`*: the configured string, recorded verbatim.

**Key invariants**:
- A returned `Transcript` always has at least one segment; an empty one is impossible (AC-4 raises first).
- Whisper is never called on audio with under 2.0 s above -45 dBFS, and the file is decoded exactly once.
- Segments are sorted by `start`.
- `speaker` is `None` for every segment when `speaker_labels` is `False`.
- No transcript text appears in an exception `detail` or a log line.
- `transcribe_audio_file` never writes to the output folder (only the Hugging Face cache, on first download); `write_transcript_files` never calls Whisper (R1).

**Security model**: everything is local. Audio and transcript text stay on the Mac. The only network use is the one time model download from Hugging Face into `~/.cache/huggingface`. Transcript text is personal and sometimes confidential client data, so it is never logged or put in error messages (NFR-08, R7). Confidential enforcement itself is feature 16.

**Configuration required**: no new keys or secrets. It uses the existing `[transcription] model` and `language`. `HF_HUB_OFFLINE` (a Hugging Face environment variable) is only used in the opt in AC-9 test.

**Critical test scenarios**:
- Happy path: a fake `run_whisper` returns three segments, and the result has three ordered segments with null speakers and the configured model, verifies **AC-1**.
- Settings passed through: the fake records its arguments; the model and language (including `None` for auto) are passed; the detected language is returned, verifies **AC-2**.
- Loudness gate (all sine levels are RMS dBFS, the same measure the gate uses): `count_loud_seconds` on zeros, on a -60 dBFS sine and on 1.9 s of -20 dBFS sine gives under 2.0; 2.1 s of a -20 dBFS sine passes; a fake `decode_audio` returning silence makes `transcribe_audio_file` raise `no_speech` with the fake `run_whisper` never called, verifies **AC-4**.
- Silence after Whisper: a loud fake decode plus a fake Whisper returning only `no_speech_prob = 0.9` "Thank you." segments raises `no_speech`, verifies **AC-4**.
- Single decode: the fake `run_whisper` receives the exact object `decode_audio` returned, not the path, verifies **AC-3**.
- Failure mapping: a missing path, a fake `decode_audio` raising `RuntimeError("Failed to load audio: …")`, `ffmpeg` hidden from `PATH`, and a fake raising each listed Hugging Face error (including `LocalEntryNotFoundError`, which must not become `ffmpeg_missing`) each give the right reason with no transcript text in `detail`. An unrelated `RuntimeError` from either fake, and any `RuntimeError` from the fake `run_whisper`, is re-raised, verifies **AC-5**.
- Messy Whisper output: `end < start`, whitespace only text, a missing `no_speech_prob`, and unsorted segments are clamped, dropped, kept and sorted, verifies **AC-1**, **AC-4**.
- Writing: files exist, `.md` lines match the format with and without a speaker, no `.tmp` remains (also when the MD write is forced to fail), and JSON round trips while an unknown key or unsorted segments are rejected, verifies **AC-6**, **AC-7**.
- Real model (opt in): `say -v Samantha` (pinned so a macOS default voice change cannot move the numbers) speaks "The quarterly budget meeting starts at nine tomorrow morning."; its `.m4a` and a `.mp4` made from it both transcribe. The noise sources use `seed=1` on purpose, so every run gets the same noise (room noise seed 1 measured 1.17 s, 0.83 s under the cutoff). Thirty seconds each of `anullsrc=r=16000:cl=mono`, `anoisesrc=r=16000:c=pink:seed=1:a=0.002` (faint) and `anoisesrc=r=16000:c=pink:seed=1:a=0.02` (room noise, about -48 dBFS), all with `-t 30`, fail `no_speech`. The sentence said twice (one `say -v Samantha -o quiet.aiff` call with `f"{SPOKEN_SENTENCE} {SPOKEN_SENTENCE}"`, about 6.5 s), then `ffmpeg -af volume=-30dB -c:a aac` to `.m4a`, still transcribes; the single sentence is too short for the gate when quiet (see *Silence rule* in [rationale.md](rationale.md)). A subprocess rerun with `HF_HUB_OFFLINE=1` succeeds. Text checks are structure plus the keyword `budget`, because model output varies, verifies **AC-1**, **AC-3**, **AC-4**, **AC-9**.
- Default suite: `uv run pytest` reports the real model tests as deselected, verifies **AC-8**.

## Build plan

Skateboard: the smallest usable whole first, a function that turns a file into a `Transcript`, then the file output, then real world proof.

1. Add `mlx-whisper` with `uv add mlx-whisper` (pre-approved by R12; pulls in torch, scipy, numba). Register the `real_model` pytest marker and set `addopts = "--strict-markers -m 'not real_model'"` in `pyproject.toml` `[tool.pytest.ini_options]`. Add an autouse `conftest.py` fixture that blocks `socket.socket.connect` except in `real_model` tests, satisfies **AC-8**.
2. Create `murmur/transcribe.py` with the `Segment` and `Transcript` models and `TranscriptionFailed`, plus round trip and unknown key tests, satisfies **AC-1**, **AC-7**.
3. Implement `transcribe_audio_file` per *Build details*: the pre checks, the exact Whisper call, error classification in the stated order, clamp, drop, sort, build the `Transcript`. Unit tests use a fake `run_whisper`, satisfies **AC-1**, **AC-2**, **AC-4**, **AC-5**.
4. Implement `write_transcript_files` per *Build details* (both `.tmp` files, then replace, clean up on failure) and the Markdown line format, satisfies **AC-6**, **AC-7**.
5. Add `numpy` with `uv add numpy` (approved 2026-11-22). Add `count_loud_seconds` and the gate per *Build details*, inject `decode_audio`, and pass the decoded samples to `run_whisper`. Update the unit tests (fake decoder), satisfies **AC-3**, **AC-4**, **AC-5**.
6. Add the opt in `real_model` tests that generate fixtures in `tmp_path` (`say` → `.aiff` → `ffmpeg` → `.m4a` and `.mp4`; `ffmpeg -f lavfi -i anullsrc` for 30 s of silence and `anoisesrc` at low amplitude for noise), including the `HF_HUB_OFFLINE=1` rerun in a subprocess. Run them once by hand (this does the first model download), satisfies **AC-1**, **AC-3**, **AC-4**, **AC-9**. Include the room noise and quiet speech clips from *Critical test scenarios*.
7. Update [SDD](../../sdd.md) §4.2 (no separate video extraction), §6.1 (loudness gate, segment filter, `Transcript` shape) and §2 (`numpy` declared), satisfies **AC-3**, **AC-4**.

## Consequences

**Positive**:
- One code path for every audio and video format, with no extra file handling.
- A small, stable `transcript.json` contract that feature 13 extends without breaking readers.
- The default test run stays fast (no model) while real behavior is still provable on demand.

**Negative / tradeoffs**:
- `mlx-whisper` pulls in torch (about 130 MB download), scipy and numba, which makes `uv sync` heavier.
- The gate's -45 dBFS and 2.0 s are measured on generated clips, not tuned on your recordings. A loud empty room passes and costs one LLM call on "Thank you."; a memo with under 2 s of loud speech fails `no_speech`, which for quiet speech means anything under about 3.6 s (accepted, Ashley 2026-11-22). Watch the first real meetings.
- Whisper still makes up lines inside silent stretches of a real recording, and can put the first line at 0.0 s when speech starts later (measured: speech starting at 20 s was stamped 0.0 s). The gate only judges the whole file, so this stays until the follow-up below.
- `no_speech_prob` is 0.0 on `large-v3-turbo`, so the 0.6 filter is a backstop for other configurable models only.
- Mapping `audio_unreadable` depends on mlx-whisper's `"Failed to load audio"` message, so a library upgrade could change it. The unit test pins it, so an upgrade shows up as a failing test, not a silent change.
- Videos are kept whole until retention exists (M4). Disk only, since video is rare for you.
- Known limits, not handled in M1.2: Whisper repetition loops ("Thank you. Thank you. …") are not filtered (high `compression_ratio` is dropped from the contract). A stalled first model download has no timeout. The whole audio is held in memory: decode plus the float32 array plus the gate peak at roughly 600 to 700 MB per hour of audio before Whisper's own working memory, which is fine on 16 GB. An ffmpeg error message that is not valid UTF-8 makes mlx-whisper's `load_audio` raise `UnicodeDecodeError`, which is re-raised raw instead of `audio_unreadable`; rare, accepted.

**Neutral**:
- The first real transcription downloads about 1.6 GB, so do it on Wi‑Fi. Feature 9's install script can prefetch it later.
- mlx-whisper keeps the loaded model in memory per process (`ModelHolder`), so the background service (feature 9) pays the load cost once.

## Follow-up

- [ ] After the first five or so real meetings, check the gate: note each meeting's loud seconds, whether any real recording came near 2.0 s, and whether an empty room got through. If so, revisit with Silero VAD (B).
- [ ] Feature 9 (background service): consider prefetching the model in `scripts/install.sh`.
- [ ] If real meetings show repetition loops, consider `condition_on_previous_text=False` or a `compression_ratio` filter (a quality decision, revisit then).
- [ ] Made up lines and wrong timestamps around silence inside a recording: measured 2026-11-22, `word_timestamps=True, hallucination_silence_threshold=2.0` fixed the start time (19.3 s instead of 0.0 s) and cut made up lines from 2 to 1, at the cost of a slower run. Decide after the first five real meetings (Ashley, 2026-11-22: follow up, not in this update).
- [ ] Feature 9: a timeout or progress message for the first model download.
- [ ] Feature 16 (confidential mode): decide whether to force `HF_HUB_OFFLINE=1` at runtime once the model is cached.
- [ ] If a real quiet meeting ever fails the gate, move `LOUD_FRAME_DBFS` and `MIN_LOUD_SECONDS` into `TranscriptionConfig` so it can be rerun with a lower floor (no override exists today).

