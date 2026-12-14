# 0003. Inbox watcher: rationale

_The decision record for [index.md](index.md). `/develop` builds from index.md and skips this file. Code references as of 2f13dde, 2026-12-13._

## Context

Murmur's backend only knows that audio files show up in an inbox (SDD §1). There are three inboxes: `~/Murmur-Data/inbox/`, `~/Murmur-Data/inbox/confidential/` and the Google Drive synced inbox (FR-ING-01). Windows recordings and phone memos arrive through the synced one (ADR-005). A job must start within 10 s of a drop (FR-ING-01), but never on a file that is still being written or synced (FR-ING-03).

The repo disagrees with itself on how to notice files. SDD §2, §4.1 and §4.2 say watchdog events (file system notifications). `WorkerConfig.poll_interval_s = 3` in `config.py`, and the old vault task, say polling. `watchdog` is a pre approved package (coding standards R12) but is not installed yet (`backend/pyproject.toml`).

Google Drive for Desktop on macOS 12.1 and later streams files through Apple's File Provider framework under `~/Library/CloudStorage` (Google support, see References). File Provider can leave a file "dataless": the name and metadata are there, but the content is not on disk until something opens it, and opening it starts the download (Apple, see References). macOS marks such a file with the `SF_DATALESS` flag (macOS SDK `sys/stat.h:359`, `0x40000000`). Apple's page says a dataless item keeps metadata "such as its name, file size". So a file can look complete by size alone before any bytes have arrived. Observed on Ashley's Mac on 2026-12-13 (Drive for Desktop in Stream mode): all 4 files sampled in `My Drive` were placeholders with flags `0x40000060` (`SF_DATALESS` set), 0 allocated blocks, and their full sizes (174 and 193996 bytes) reported by `stat`. A size only check would have passed them. No source found confirms whether FSEvents (the macOS notification system that watchdog uses on a Mac) reliably reports files a File Provider adds; that is unknown.

Scale is tiny: one user, a few files a day, three folders. The real risk is correctness: a meeting picked up half downloaded, or one that sits unnoticed. If nothing is decided, `/develop` would have to pick between the SDD and the config on its own.

## Options considered

### Option 1: Our own poll loop with `os.scandir` (chosen)

Every `poll_interval_s`, list each inbox, `stat` each file, and track size, modified time and the placeholder flag per file in memory.

**Pros**:
- The same code path for local folders and Drive, so it doesn't depend on FSEvents behaviour nobody has confirmed (basis: Google support on File Provider streaming; no source on FSEvents in CloudStorage).
- No new package. The stability rule needs a periodic check anyway, and the scan is that check (basis: coding standards R12, `config.py` `WorkerConfig`).
- Deterministic tests with an injected clock and `stat` (basis: coding standards R9).

**Cons**:
- Latency is up to `poll_interval_s * (1 + ceil(5 / poll_interval_s))`: 8 s at 2 s, 9 s at 3 s.
- A wakeup every poll, even when nothing changes.

### Option 2: watchdog `PollingObserver`

watchdog's polling backend compares directory snapshots every `timeout` seconds and emits events (basis: python-watchdog docs).

**Pros**:
- Matches the SDD's wording, and swapping in the FSEvents observer later is one line.
- A maintained library handles snapshot diffing.

**Cons**:
- A new dependency, but the stability timer and placeholder check still have to be written by hand, because events say "something changed", not "it's ready".
- Events arrive on watchdog's thread, so tests need a real observer or more mocking.

### Option 3: watchdog FSEvents observer (SDD §4.2 as written)

Native macOS notifications through watchdog's default observer on a Mac.

**Pros**:
- Near instant on local folders, and no idle wakeups.
- What the SDD already describes.

**Cons**:
- No source confirms that events fire for files File Provider adds to `~/Library/CloudStorage`. A missed event means a Windows recording silently never processes.
- A stability timer is still needed, so a periodic check exists anyway.
- Harder to test without real file system events and real sleeps.

### Option 4: Hybrid (FSEvents for the local inboxes, polling for Drive)

**Pros**:
- Fastest local pickup, with safe Drive pickup.

**Cons**:
- Two detection paths to build, test and debug for a few files a day, and the stability timer still polls.

## Rationale

The force that decides it is the Drive inbox. Nobody can confirm that FSEvents reports File Provider changes, and a missed event fails silently: the meeting just never appears. Polling reads the folder as it actually is on every scan, so it can't miss a file, only notice it up to one poll late. Option 4 would fix that for Drive but keep two paths, for a load of a few files a day. Option 2 keeps the SDD's word "watchdog" but still leaves the hard part (deciding "ready") to our code, and it adds a package and a thread to test around.

The ready rule is stricter than FR-ING-03's "size stable for 5 s". Modified time catches a rewrite in place that keeps the same size. `SF_DATALESS` catches a placeholder whose size is already final but whose content isn't on disk. Because a placeholder never downloads in Stream mode unless something opens it, Ashley chose (Q5) to keep the watcher passive and make the Inbox folder available offline during setup. A watcher that reads a file to force the download would block its thread for the length of a large download and couple detection to Drive's mode.

The poll interval drops from 3 s to 2 s (Q6) so the worst case is 8 s, not 9 s, which leaves 2 s of the 10 s budget for feature 7 to create the job. State stays in memory (Q11), because rescanning at startup (Q10) already makes a restart safe, and feature 7's SHA-256 dedupe (FR-ING-06) guards against a file being handed off twice across restarts.

## References

**Project sources**:
- `docs/srs.md` FR-ING-01 to FR-ING-06, NFR-07, NFR-08
- `docs/sdd.md` §1, §2, §4.1, §4.2 (the watchdog wording this spec replaces)
- `docs/adr.md` ADR-005 (synced inbox for Windows drops), ADR-009 (confidential is local only)
- `docs/coding-standards.md` R3, R5, R9, R11, R12, R13
- `backend/src/murmur/config.py` `PathsConfig.synced_inbox`, `WorkerConfig.poll_interval_s`, `WorkerConfig.stable_seconds`
- macOS SDK `usr/include/sys/stat.h`, `SF_DATALESS 0x40000000 /* file is dataless object */` (read on this Mac, Xcode 27.1 SDK)
- Ashley's answers Q1 to Q12, this session, 2026-12-13
- Observation on Ashley's Mac, 2026-12-13: `stat -f '%z %b %Xf'` on Drive placeholders gave full size, 0 blocks, flags `40000060`; the AC-14 (a) Python one liner printed `True` for each

**Practices & standards**:
- Poll and settle: treat a file as complete only after its metadata stops changing for a quiet period (the usual pattern for folders fed by sync tools)
- Inject the clock and the file system call to make time based logic testable

**Links** (web verified 2026-12-13):
- Google Drive Help, Drive for desktop on macOS uses File Provider (macOS 12.1+, `~/Library/CloudStorage`): https://support.google.com/drive/answer/12178485?hl=en
- Google Drive Help, stream vs mirror files and "available offline": https://support.google.com/drive/answer/13401938?hl=en
- Apple Developer, Synchronizing the File Provider extension (dataless items keep name and size; opening fetches contents): https://developer.apple.com/documentation/fileprovider/synchronizing-the-file-provider-extension.md
- python-watchdog, polling observer API: https://python-watchdog.readthedocs.io/en/latest/api/observers_polling.html
- watchdog on PyPI: https://pypi.org/project/watchdog/
- FSEvents behaviour for File Provider folders: none verified (⚠ unsourced; AC-14 checks it on the real Mac)
