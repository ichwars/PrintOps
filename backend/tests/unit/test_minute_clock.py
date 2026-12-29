"""Minute sampling for schedulers that must not lose a scheduled minute."""

from datetime import datetime

import pytest

from backend.app.utils.minute_clock import MAX_CATCH_UP_MINUTES, minutes_since_last_check, seconds_to_next_minute


def _labels(minutes):
    return [minute.strftime("%H:%M") for minute in minutes]


def test_sleep_reaches_shortly_after_the_next_minute():
    assert 29.5 < seconds_to_next_minute(datetime(2026, 12, 28, 12, 0, 30)) <= 31.0
    assert 0.0 < seconds_to_next_minute(datetime(2026, 12, 28, 12, 0, 59, 400000)) <= 1.5


def test_first_check_claims_only_the_current_minute():
    assert minutes_since_last_check(None, datetime(2026, 12, 28, 12, 0, 30)) == [datetime(2026, 12, 28, 12, 0)]


def test_drift_across_a_boundary_loses_no_minute():
    assert _labels(minutes_since_last_check(datetime(2026, 12, 28, 12, 0, 30), datetime(2026, 12, 28, 12, 1, 5))) == [
        "12:01"
    ]


def test_a_three_minute_stall_is_caught_up_in_order():
    assert _labels(minutes_since_last_check(datetime(2026, 12, 28, 12, 0, 10), datetime(2026, 12, 28, 12, 3, 20))) == [
        "12:01",
        "12:02",
        "12:03",
    ]


def test_a_minute_before_midnight_keeps_its_own_date():
    minutes = minutes_since_last_check(datetime(2026, 12, 28, 23, 58, 30), datetime(2026, 12, 29, 0, 0, 20))

    assert [(minute.day, label) for minute, label in zip(minutes, _labels(minutes), strict=True)] == [
        (28, "23:59"),
        (29, "00:00"),
    ]


def test_same_minute_repeats_nothing():
    assert minutes_since_last_check(datetime(2026, 12, 28, 12, 0, 10), datetime(2026, 12, 28, 12, 0, 50)) == []


def test_a_long_standby_replays_only_the_last_minutes():
    minutes = minutes_since_last_check(datetime(2026, 12, 28, 12, 0, 10), datetime(2026, 12, 28, 14, 0, 20))
    labels = _labels(minutes)

    assert len(minutes) == MAX_CATCH_UP_MINUTES
    assert labels[0] == "13:51"
    assert labels[-1] == "14:00"
    assert "12:01" not in labels


def test_a_clock_jumping_backwards_fires_nothing():
    assert minutes_since_last_check(datetime(2026, 12, 28, 12, 5), datetime(2026, 12, 28, 12, 0)) == []


@pytest.mark.parametrize("start", ["00:00", "23:59"])
def test_midnight_and_day_end_are_kept(start):
    hour, minute = (int(part) for part in start.split(":"))
    now = datetime(2026, 12, 28, hour, minute, 5)
    assert _labels(minutes_since_last_check(None, now)) == [start]
