"""Normalisation of clock times entered by users."""

import re

_TIME_PATTERN = re.compile(r"^(?P<hour>\d{1,2}):(?P<minute>\d{2})\s*(?P<meridiem>[ap]m)?$", re.IGNORECASE)
_MESSAGE = "Time must be in HH:MM format (e.g., 22:00)"


def normalize_clock_time(value: str) -> str:
    """Return *value* as ``HH:MM``.

    Accepts ``8:05``, ``08:05`` and 12-hour input with AM/PM (``8:05 PM``,
    ``8:05pm``); everything else raises ValueError.
    """
    match = _TIME_PATTERN.match(value.strip())
    if match is None:
        raise ValueError(_MESSAGE)
    hour = int(match.group("hour"))
    minute = int(match.group("minute"))
    meridiem = match.group("meridiem")
    if meridiem is not None:
        if not 1 <= hour <= 12 or minute > 59:
            raise ValueError(_MESSAGE)
        hour = hour % 12 + (12 if meridiem.lower() == "pm" else 0)
    elif not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(_MESSAGE)
    return f"{hour:02d}:{minute:02d}"


def clock_minutes(value: str) -> int:
    """Return the minutes since midnight for a time accepted by normalize_clock_time."""
    hour, minute = normalize_clock_time(value).split(":")
    return int(hour) * 60 + int(minute)
