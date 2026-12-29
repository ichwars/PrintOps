"""Sample wall-clock minutes without losing one to drift or a slow pass."""

from __future__ import annotations

from datetime import datetime, timedelta

# A long gap (standby, clock jumping forward) only replays the last minutes: an
# older scheduled minute was missed while nothing was running and must not fire
# hours late. A repeated hour in autumn therefore acts once, at most.
MAX_CATCH_UP_MINUTES = 10
# Wake shortly after the boundary so truncating the clock never lands on the
# minute that was just handled.
_MINUTE_MARGIN_SECONDS = 0.5


def seconds_to_next_minute(now: datetime) -> float:
    """Return how long to sleep from *now* until shortly after the next minute."""
    return 60.0 - now.second - now.microsecond / 1_000_000 + _MINUTE_MARGIN_SECONDS


def minutes_since_last_check(last_check: datetime | None, now: datetime) -> list[datetime]:
    """Return the minutes to handle as their start instants, oldest first.

    Each entry keeps its own date, so a minute caught up after midnight still
    belongs to the day it was scheduled on. The first check after start claims
    only its own minute. Later checks return every minute after the last one,
    so a stall of a few minutes is caught up instead of silently skipping the
    scheduled minute. A clock that stands still or jumps backwards returns
    nothing instead of repeating minutes.
    """
    current = now.replace(second=0, microsecond=0)
    if last_check is None:
        return [current]
    previous = last_check.replace(second=0, microsecond=0)
    if current <= previous:
        return []
    missed = min(int((current - previous).total_seconds() // 60), MAX_CATCH_UP_MINUTES)
    first = current - timedelta(minutes=missed - 1)
    return [first + timedelta(minutes=offset) for offset in range(missed)]
