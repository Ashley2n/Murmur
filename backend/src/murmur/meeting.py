"""Meeting identity (spec 0004 AC-2). Feature 6 needs only the id; feature 7 builds the rest here."""

import secrets
from collections.abc import Callable
from datetime import datetime


def new_meeting_token() -> str:
    return secrets.token_hex(2)


def new_meeting_id(recorded_at: datetime, token: Callable[[], str] = new_meeting_token) -> str:
    """`YYYY-MM-DD_HHMM_xxxx` from the local recording time plus a random token (spec 0006 AC-2)."""
    # spec 0006 AC-2: a naive time has no zone, so its minute could be off by hours; refuse it.
    if recorded_at.tzinfo is None or recorded_at.utcoffset() is None:
        raise ValueError("recorded_at must be timezone aware")
    return f"{recorded_at:%Y-%m-%d_%H%M}_{token()}"
