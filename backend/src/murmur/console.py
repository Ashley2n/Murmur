"""Output shared by the CLI and `murmur process`; light on imports, so `cli.py` can load it eagerly."""

import sys

# spec 0006 AC-8: the one wording for the confidential refusal, from the CLI check and from process_file.
CONFIDENTIAL_REFUSED = "--confidential is not available yet (feature 16); nothing was processed."


def print_to_stderr(line: str) -> None:
    print(line, file=sys.stderr)
