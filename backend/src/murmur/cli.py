"""The `murmur` command line. Feature 4 adds `set-key`; feature 6 adds `process`."""

import argparse
import getpass as getpass_module
import logging
import sys
from collections.abc import Callable
from pathlib import Path

import keyring
import keyring.errors

from murmur.config import KEYCHAIN_SERVICE, load_settings

# Spec 0002 AC-10: only providers that need a cloud key are accepted.
KEY_PROVIDERS = ["openrouter"]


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


def run_process(args: argparse.Namespace, process: Callable[..., Path]) -> int:
    """spec 0006 AC-1: stage lines go to stderr (from `process`), only the note path to stdout."""
    # spec 0006 AC-9: WARNING and up to stderr; the stage loggers keep meeting text out (NFR-08).
    logging.basicConfig(level=logging.WARNING)
    settings = load_settings()
    note_path = process(
        args.path,
        meeting_type=args.meeting_type,
        client=args.client,
        confidential=args.confidential,
        settings=settings,
    )
    print(note_path)
    return 0


def main(
    argv: list[str] | None = None,
    getpass: Callable[[str], str] = getpass_module.getpass,
    process: Callable[..., Path] | None = None,
) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "set-key":
        return set_key(args.provider, getpass)
    if args.command == "process":
        if process is None:
            # Imported here so `set-key` never loads mlx-whisper (spec 0006 API surface).
            from murmur.process import process_file

            process = process_file
        return run_process(args, process)
    raise AssertionError(f"Unhandled command {args.command!r}")  # argparse rejects unknown commands first
