"""The `murmur` command line. Feature 4 adds `set-key`; feature 6 adds `process`."""

import argparse
import getpass as getpass_module
import sys
from collections.abc import Callable

import keyring
import keyring.errors

from murmur.config import KEYCHAIN_SERVICE

# Spec 0002 AC-10: only providers that need a cloud key are accepted.
KEY_PROVIDERS = ["openrouter"]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="murmur")
    commands = parser.add_subparsers(dest="command", required=True)

    set_key = commands.add_parser("set-key", help="Save a provider API key in the macOS Keychain.")
    set_key.add_argument("provider", choices=KEY_PROVIDERS)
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


def main(argv: list[str] | None = None, getpass: Callable[[str], str] = getpass_module.getpass) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "set-key":
        return set_key(args.provider, getpass)
    raise AssertionError(f"Unhandled command {args.command!r}")  # argparse rejects unknown commands first
