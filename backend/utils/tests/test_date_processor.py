from datetime import UTC, datetime

import pytest
from django.utils import timezone

from utils.date import DateTimeProcessor


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2024-12-01T09:00:00+05:30", "2024-12-01T11:00:00+05:30"),
        ("2024-11-30T23:30:00-04:00", "2024-12-01T01:30:00-04:00"),
        ("2024-12-01T03:30:00Z", "2024-12-01T05:30:00Z"),
    ],
)
def test_process_date_range_preserves_instants(start, end):
    span = DateTimeProcessor.process_date_range(start, end)

    assert span.start_date == datetime(2024, 12, 1, 3, 30, tzinfo=UTC)
    assert span.end_date == datetime(2024, 12, 1, 5, 30, tzinfo=UTC)


def test_offset_free_input_still_uses_the_current_timezone():
    with timezone.override("Asia/Kolkata"):
        span = DateTimeProcessor.process_date_range(
            "2024-12-01T09:00:00", "2024-12-01T11:00:00"
        )

    assert span.start_date == datetime(2024, 12, 1, 3, 30, tzinfo=UTC)
    assert span.end_date == datetime(2024, 12, 1, 5, 30, tzinfo=UTC)
