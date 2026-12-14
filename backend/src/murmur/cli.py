"""The `murmur` command line. Feature 4 adds `set-key`; feature 6 adds `process`."""

import argparse
import getpass as getpass_module
import logging
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import keyring
import keyring.errors
from pydantic import ValidationError

from murmur.config import KEYCHAIN_SERVICE, load_settings
from murmur.console import CONFIDENTIAL_REFUSED
from murmur.console import print_to_stderr as print_error

if TYPE_CHECKING:
    # Types only: importing murmur.process at run time loads mlx-whisper (spec 0006 API surface).
    from murmur.process import ProcessFailed, ProcessFile, SetupStep

# Spec 0002 AC-10: only providers that need a cloud key are accepted.
KEY_PROVIDERS = ["openrouter"]

# spec 0006: 2 = a check failed and nothing was done; 1 = a stage failed; 130 = Ctrl+C (128 + SIGINT).
EXIT_CHECK_FAILED = 2
EXIT_STAGE_FAILED = 1
EXIT_INTERRUPTED = 130

# spec 0006 AC-6: what each setup step was doing when it failed.
SETUP_STEP_MESSAGES: dict["SetupStep", str] = {
    "reading_recording": "Could not read the recording",
    "creating_meeting_folder": "Could not create the meeting folder",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="murmur")
    commands = parser.add_subparsers(dest="command", required=True)

    set_key = commands.add_parser("set-key", help="Save a provider API key in the macOS Keychain.")
    set_key.add_argument("provider", choices=KEY_PROVIDERS)

    process = commands.add_parser("process", help="Turn one recording into a note in the vault.")
    process.add_argument("path", type=Path, help="The recording to transcribe and summarize.")
    # FR-ING-05: the meeting type picks the prompt template.
    process.add_argument("--type", dest="meeting_type", default="general", help="Meeting type (default: general).")
    process.add_argument("--client", default=None, help="Client name for the note.")
    process.add_argument("--confidential", action="store_true", help="Confidential meeting (not available yet).")
    return parser


def set_key(provider: str, getpass: Callable[[str], str]) -> int:
    """NFR-05, R7: the key goes straight from a hidden prompt into the Keychain, never to disk or output."""
    key = getpass(f"Paste your {provider} API key (input is hidden): ").strip()
    if not key:
        print("No key entered; nothing was saved.", file=sys.stderr)
        return 1

    try:
        keyring.set_password(KEYCHAIN_SERVICE, provider, key)
    except keyring.errors.KeyringError as error:
        # The backend's message is useful (e.g. a locked Keychain) but must never echo the key.
        reason = str(error).replace(key, "***")
        print(f"Could not save the key in the Keychain: {type(error).__name__}: {reason}", file=sys.stderr)
        return 1

    print(f"Saved the {provider} key in the Keychain.")
    return 0


def first_line(text: str) -> str:
    """spec 0006 AC-5, AC-7: detail text is printed as its first line only."""
    lines = text.splitlines()
    return lines[0] if lines else ""


def check_client(client: str | None) -> str | None:
    """spec 0006 AC-5: blank means no client; otherwise the stripped name, which must be one line."""
    if client is None or not client.strip():
        return None
    client = client.strip()
    if "\n" in client or "\r" in client:
        raise ValueError("--client must be one line")
    return client


def run_process(args: argparse.Namespace, process: "ProcessFile | None") -> int:
    """spec 0006 AC-1, AC-5 to AC-8: checks first (exit 2), then the stages (exit 1 on failure)."""
    # ADR-009, spec 0006 AC-8: refused before the config is read or the pipeline is imported.
    if args.confidential:
        print_error(CONFIDENTIAL_REFUSED)
        return EXIT_CHECK_FAILED
    # spec 0006 AC-9: WARNING and up to stderr; the stage loggers keep meeting text out (NFR-08).
    logging.basicConfig(level=logging.WARNING)
    if not args.path.is_file():
        print_error(f"No such file: {args.path}")
        return EXIT_CHECK_FAILED

    # Imported here so `set-key` and the `--confidential` refusal never load mlx-whisper (spec 0006 API surface).
    from murmur.summarize import SummarizationFailed, load_prompt_template

    try:
        load_prompt_template(args.meeting_type)
    except SummarizationFailed as error:
        print_error(first_line(error.detail))
        return EXIT_CHECK_FAILED
    try:
        settings = load_settings()
    except (OSError, tomllib.TOMLDecodeError, ValidationError) as error:
        print_error(f"Could not load the config: {type(error).__name__}: {first_line(str(error))}")
        return EXIT_CHECK_FAILED
    try:
        client = check_client(args.client)
    except ValueError as error:
        print_error(str(error))
        return EXIT_CHECK_FAILED
    if client is not None and client not in settings.clients:
        print_error(f"Note: client {client} is not in config.toml clients.")

    if process is None:
        from murmur.process import process_file

        process = process_file
    from murmur.process import ConfidentialRefused, ProcessFailed, ProcessInterrupted, SetupFailed

    try:
        note_path = process(
            args.path,
            meeting_type=args.meeting_type,
            client=client,
            confidential=args.confidential,
            settings=settings,
        )
    except ConfidentialRefused:
        print_error(CONFIDENTIAL_REFUSED)
        return EXIT_CHECK_FAILED
    except SetupFailed as failure:
        print_error(f"{SETUP_STEP_MESSAGES[failure.step]}: {failure.reason}")
        return EXIT_STAGE_FAILED
    except ProcessFailed as failure:
        return report_stage_failure(failure)
    except ProcessInterrupted as interrupt:
        return report_interrupted(interrupt.meeting_folder)
    print(note_path)
    return 0


def report_stage_failure(failure: "ProcessFailed") -> int:
    """spec 0006 AC-6, AC-7: stage and reason, the detail's first line, then where the kept files are."""
    print_error(f"Failed at {failure.stage}: {failure.reason}")
    if first_line(failure.detail):
        print_error(first_line(failure.detail))
    if failure.raw_response_error is not None:
        print_error(f"Could not save raw_response.txt: {failure.raw_response_error}")
    if failure.meeting_folder is not None:
        print_error(f"Meeting folder: {failure.meeting_folder}")
    return EXIT_STAGE_FAILED


def report_interrupted(meeting_folder: Path | None = None) -> int:
    """spec 0006 AC-7: Ctrl+C, naming the meeting folder once one was made."""
    print_error("Interrupted.")
    if meeting_folder is not None:
        print_error(f"Meeting folder: {meeting_folder}")
    return EXIT_INTERRUPTED


def main(
    argv: list[str] | None = None,
    getpass: Callable[[str], str] = getpass_module.getpass,
    process: "ProcessFile | None" = None,
) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "set-key":
        return set_key(args.provider, getpass)
    if args.command == "process":
        try:
            return run_process(args, process)
        except KeyboardInterrupt:
            # spec 0006 AC-7: Ctrl+C during the checks or before the folder; nothing was made yet.
            return report_interrupted()
    raise AssertionError(f"Unhandled command {args.command!r}")  # argparse rejects unknown commands first
