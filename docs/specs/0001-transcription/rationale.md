# 0001. Single track transcription with mlx-whisper: rationale

_Decision record for [spec 0001](index.md). Build input lives in index.md._

## Context

M1 needs any audio file to become a vault note with no manual steps ([PRD](../../prd.md) §8). Transcription is the first stage, and everything after it (summarize, render, the job runner) reads its output. So its file format is a contract: features 4, 5, 7 and 13 all depend on it, and changing it later means changing all of them.

The forces: it must run on device with no network once the model is downloaded (FR-TRN-01, and later the confidential guarantee, ADR-009). It must accept the SRS formats, including video (FR-ING-02). Silent recordings must not reach the paid LLM (FR-TRN-06). Your rules want stages that take their inputs as parameters and can be unit tested without loading a 1.6 GB model (R1, R9 in [coding standards](../../coding-standards.md)), files written atomically (R6), and errors that say exactly what went wrong (R5).

Whisper has a known failure on silence: it can produce a confident sounding line like "Thank you." for empty audio. Its own skip rule only drops a window when the no speech probability is high **and** the decoding confidence is low (basis: mlx-whisper 0.4.3 source, `transcribe.py`, the `no_speech_threshold` / `logprob_threshold` check), so silence can slip through.

Measured on the real model (`whisper-large-v3-turbo`, 2026-11-22): every segment comes back with `no_speech_prob` 0.0, for 30 s of digital silence, faint noise and room noise (all transcribed as "Thank you.") and for real speech alike. The library reads the model's `<|nospeech|>` token correctly, so the model itself gives no silence signal. Whisper's `hallucination_silence_threshold` option still returns "Thank you." on a fully silent file (basis: measurement script run 2026-11-22, six generated clips, numbers in *Silence rule* below).

## Options considered

### Option 1: Thin wrapper over mlx-whisper, filter its segments, our own models

Call `mlx_whisper.transcribe` in process with the configured model and language. Pass any file straight in, because its `load_audio` already runs `ffmpeg` to decode to 16 kHz mono and ignores a picture track. Then drop segments Whisper marks as probably silence, and map the result into our own pydantic `Transcript` / `Segment` models. Writing files is a separate function.

**Pros**:
- Least code: video support and resampling come free from the library (basis: mlx-whisper 0.4.3 source, `audio.load_audio`).
- Our file format is independent of Whisper's internal fields, so a later engine swap stays local.
- Unit tests swap in a fake `run_whisper`, no model load.

**Cons**:
- Its silence handling (the `0.6` `no_speech_prob` filter) turned out not to work on this model; the loudness gate now does the job and the filter stays only as a backstop, see *Silence rule*.
- A failure inside `ffmpeg` arrives as a `RuntimeError` text we have to map, so the mapping is tied to that message.

### Option 2: The SDD as written: explicit ffmpeg extraction, pass Whisper output through

First run `ffmpeg -vn -ac 1 -ar 16000` to make `audio.m4a`, then transcribe that, and store Whisper's segments as they come (SDD §4.2, §6.1).

**Pros**:
- Keeps a small audio file next to big videos, so a video can be deleted and audio kept.
- Matches the existing design document word for word.

**Cons**:
- Repeats work mlx-whisper already does, which breaks reuse before you build (global rule 7).
- Storing Whisper's raw segments makes `no_speech_prob` and other engine details part of our contract.
- No answer to the silence hallucination problem.

### Option 3: Voice activity detection before Whisper

Run a voice activity detector (a small model that finds where someone is speaking, for example Silero VAD) and only send speech regions to Whisper.

**Pros**:
- Most accurate silence handling and fewer hallucinations on long pauses.

**Cons**:
- A new dependency and a second model to download and keep offline, for a problem the simple rule may already solve (YAGNI, P-STD-1).
- More moving parts to test and to keep in sync with timestamps.

### Silence rule (added 2026-11-22, after the real model run)

The filter above never fires on `whisper-large-v3-turbo`. Measured on six generated clips ("loud" = a 30 ms frame louder than -45 dBFS):

| Clip | Loudness (RMS) | Loud seconds | Whisper output |
|---|---|---|---|
| 30 s digital silence | none | 0.0 s | "Thank you." |
| 30 s faint pink noise | -68 dBFS | 0.0 s | "Thank you." |
| 30 s room noise | -48 dBFS | 0.96 to 1.41 s (remeasured, see below) | "Thank you." |
| 6 s speech | -15 dBFS | 5.6 s | correct |
| 6 s very quiet speech (an earlier clip, not the AC-4 fixture) | -45 dBFS | 3.3 s | correct |
| speech with 20 s silence each side | -24 dBFS | 5.7 s | correct plus 2 made up lines |

Remeasured on the real ffmpeg decode during `/develop`, 2026-11-22 (gate only, no model run):

| Clip | Length | Loud seconds |
|---|---|---|
| room noise, `anoisesrc` `a=0.02`, seeds 1 to 5 plus unseeded | 30 s | 0.96 to 1.41 s (seed 1: 1.17 s) |
| test sentence once, `volume=-30dB` (about -45 dBFS) | 3.26 s | 1.80 s, fails the gate |
| test sentence twice, `volume=-30dB` | 6.56 s | 3.66 s, passes |

Both speech rows used `say -v Samantha` (identical to this Mac's default voice, checked 2026-11-22), then `ffmpeg -af volume=-30dB -c:a aac` to `.m4a`.

About 55% of quiet speech clears the floor, so the gate needs roughly 3.6 s of quiet speech, or about 2 s of normal speech. The first table's 0.6 s for room noise came from a different noise clip; the remeasured 1.41 s peak still sits 0.59 s under the cutoff. Lowering the cutoff to 1.5 s would pass the short quiet clip but leave only 0.09 s of margin over the noisiest room, and lowering the floor to -48 dBFS lets room noise reach 9.93 s, so neither threshold changes.

- **A. Loudness gate before Whisper (NumPy)**: decode once, count loud seconds, fail `no_speech` under 2 s. *Pros*: separates every clip above with margin; no new download (NumPy is already installed through mlx-whisper); about five lines; a pure function unit tested with synthetic arrays; skips the Whisper run on silent files. *Cons*: a loud but empty room passes and costs one LLM call on "Thank you."; thresholds measured on generated clips, not your recordings; a voice memo with under 2 s of loud speech fails (about 3.6 s if spoken quietly).
- **B. Silero VAD** (Option 3 above): *Pros*: built to tell speech from noise, so it handles noisy rooms. *Cons*: a new package not in SDD §2 and a second model to keep offline, for a gap A already closes (YAGNI).
- **C. ffmpeg `silencedetect` filter**: reuses a tool we already require. *Cons*: parses ffmpeg's stderr log text, decodes the file a second time, and its unit tests need a real ffmpeg.
- **D. Known phrase blocklist** ("Thank you." alone means silence): *Cons*: misses new phrases and fails a real short "thank you" memo.
- **E. Whisper's `hallucination_silence_threshold`**: *Cons*: measured, still returns "Thank you." on a fully silent file, so it cannot meet AC-4 alone.

## Rationale

The file format is the load bearing part, because four later features read it. Owning the `Transcript` model (Option 1) keeps that contract small and stable: start, end, text and a nullable speaker, plus the model, language and whether labels exist. Adding `speaker` now (null for single track) means feature 13 fills a field instead of changing the format and every reader (basis: you chose this, 2026-11-22). Option 2 would have tied the contract to Whisper's internal fields.

Video support is a good example of reuse before you build. Reading the 0.4.3 source shows `load_audio` already shells out to `ffmpeg` and keeps only one mono audio channel, so an extraction step would be duplicate code (basis: mlx-whisper 0.4.3 source, `audio.load_audio`). Keeping a separate audio copy of videos only matters for retention (FR-RET-01, M4), and video is rare for you, so it waits (YAGNI). Voice recordings (`.m4a`) are audio and were never in question.

For silence, the first version of this spec dropped segments above Whisper's own `no_speech_threshold` (0.6). The real model run proved that wrong: `large-v3-turbo` reports `no_speech_prob` 0.0 on everything (see *Silence rule*). Loudness is a signal the model cannot fake, and on the measured clips every no speech file had at most 1.41 s of loud audio while every speech clip of 6 s or more had over 3.3 s. A short quiet clip (3.26 s, 1.80 s loud) fails; you confirmed short quiet memos are not a use case, so the AC-4 fixture is the sentence said twice rather than a lower cutoff (basis: Ashley, 2026-11-22). The 2 s cutoff sits on the safe side on purpose: wrongly failing a real meeting loses it, while letting a noisy empty room through only wastes one LLM call (FR-TRN-06 is a cost guard). Gating before Whisper also saves the transcription run on silent files. If real meetings show a noisy room getting through or quiet speech failing, Silero VAD (B) is the upgrade path. One error type with a reason code fits M1.6, which stores `error {stage, message, attempts}` (SDD §9, FR-JOB-03): the reason becomes the message, with no class hierarchy to import.

## References

**Project sources**:
- [SRS](../../srs.md): FR-TRN-01, FR-TRN-04, FR-TRN-05, FR-TRN-06, FR-ING-02, NFR-07, NFR-08
- [SDD](../../sdd.md) §4.2, §6.1, §6.4, §9, §11
- [Coding standards](../../coding-standards.md) R1, R5 to R9, R12; [ADR-007](../../adr.md#adr-007-on-device-transcription-with-mlx-whisper) (mlx-whisper), [ADR-009](../../adr.md#adr-009-confidential-mode-is-enforced-local-only-processing)
- `backend/src/murmur/config.py` `TranscriptionConfig`, `auto_means_none`
- huggingface_hub 2.4.0 installed `errors` module, read 2026-11-22: `LocalEntryNotFoundError` subclasses `FileNotFoundError`; `HfHubHTTPError` subclasses `OSError`
- Cross check by a second model (Sonnet), 2026-11-22, gaps applied by Ashley's choice
- Real model run and measurement script, 2026-11-22 (/develop, then /architect): six `say` / `ffmpeg` generated clips through `whisper-large-v3-turbo`; mlx-whisper 0.4.3 `decoding.py` reads `<|nospeech|>` correctly
- Silence rule answers from Ashley, 2026-11-22 (loudness gate, NumPy over ffmpeg `silencedetect`, timestamps as a follow-up)
- Gate remeasurement on the real ffmpeg decode, 2026-11-22 (/develop, then /architect): room noise over six seeds, quiet sentence once and twice; Ashley chose the longer fixture over a lower cutoff, 2026-11-22; cross check by a second model (Sonnet) the same day, fixture details applied by Ashley's choice
- mlx-whisper 0.4.3 installed package source, read 2026-11-22: `transcribe()` signature and defaults, `audio.load_audio` (ffmpeg decode), segment fields `no_speech_prob` / `avg_logprob`, `ModelHolder`
- Design answers from Ashley, 2026-11-22 (video path, silence rule, segment fields, transcript fields, Markdown format, interface, errors, lazy download, opt in tests)

**Practices & standards**:
- Dependency injection for testable stages (P-SOLID-2); atomic write by temp file plus rename (P-ARCH-6); fail fast with explicit reasons (P-STD-3); YAGNI (P-STD-1); reuse before you build (global rule 7); measure before you decide (the real model run)

**Links**:
- mlx-whisper on PyPI (latest 0.4.3; setup lists installing ffmpeg first): https://pypi.org/project/mlx-whisper/
- mlx-examples Whisper README (`mlx_whisper.transcribe(..., path_or_hf_repo=...)`, default model `mlx-community/whisper-tiny`; models come from the MLX Community Hugging Face collection it links): https://github.com/ml-explore/mlx-examples/tree/main/whisper
- pytest, working with custom markers (register custom marks or they warn; select with `-m`): https://docs.pytest.org/en/stable/how-to/mark.html
- pytest marker examples (`-m "not webtest"` runs everything except the marked tests): https://docs.pytest.org/en/stable/example/markers.html
