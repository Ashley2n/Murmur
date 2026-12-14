import re
from datetime import UTC, datetime, timedelta, timezone

import pytest

from murmur.meeting import new_meeting_id


def test_spec0006_ac2_meeting_id_is_local_minute_plus_token():
    recorded_at = datetime(2026, 10, 12, 14, 30, 59, tzinfo=timezone(timedelta(hours=-4)))

    assert new_meeting_id(recorded_at, token=lambda: "a1b2") == "2026-10-12_1430_a1b2"


def test_spec0006_ac2_default_token_is_four_lowercase_hex_characters():
    meeting_id = new_meeting_id(datetime(2026, 10, 12, 14, 30, tzinfo=UTC))

    assert re.fullmatch(r"2026-10-12_1430_[0-9a-f]{4}", meeting_id)


def test_spec0006_ac2_naive_datetime_raises_value_error():
    with pytest.raises(ValueError):
        new_meeting_id(datetime(2026, 10, 12, 14, 30), token=lambda: "a1b2")
