"""Local timezone helpers for calendar-day calculations."""

from __future__ import annotations

import logging
import os
import time
from datetime import date, datetime, time as clock_time, timedelta, timezone, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

logger = logging.getLogger(__name__)

_ZONEINFO_MARKER = "/zoneinfo/"


# Errors a platform conversion raises for a date it cannot handle: the Windows
# C runtime refuses dates before 1970, and no platform converts the first and
# last years of the datetime range.
PLATFORM_CONVERSION_ERRORS = (OSError, OverflowError, ValueError)


class SystemLocalZone(tzinfo):
    """The operating system's local zone, including its daylight saving rules.

    Native installs (the Windows service, bare-metal Linux) usually set no
    ``TZ``; ``datetime.now()`` there already runs in the OS zone, so the backup
    schedule and calendar days have to use the same zone instead of UTC.
    ``datetime.astimezone()`` without an argument converts with the platform's
    own rules and honours ``fold`` for a wall time that occurs twice, which
    keeps the class right for both DST changes as long as the OS rules change
    with them. A date the platform cannot convert falls back to its standard
    offset, so an old ``date_from`` filter does not fail the request.
    """

    def utcoffset(self, dt: datetime | None) -> timedelta | None:
        if dt is None:
            return None
        try:
            return _system_localize(dt.replace(tzinfo=None)).utcoffset()
        except PLATFORM_CONVERSION_ERRORS:
            return _standard_zone_offset()

    def dst(self, dt: datetime | None) -> timedelta | None:
        offset = self.utcoffset(dt)
        if offset is None or dt is None:
            return None
        return offset - _standard_offset(dt.replace(tzinfo=None))

    def tzname(self, dt: datetime | None) -> str | None:
        if dt is None:
            return None
        try:
            return _system_localize(dt.replace(tzinfo=None)).tzname()
        except PLATFORM_CONVERSION_ERRORS:
            return _standard_zone_name()

    def fromutc(self, dt: datetime) -> datetime:
        try:
            converted = _system_local_time(dt.replace(tzinfo=None))
        except PLATFORM_CONVERSION_ERRORS:
            # No DST rules for this date: the standard offset at least keeps the
            # result inside the representable range instead of raising.
            return _shift(dt.replace(tzinfo=None), _standard_zone_offset()).replace(tzinfo=self)
        local = converted.replace(tzinfo=None)
        # The platform resolved the instant; keep the fold that matches it so
        # ``utcoffset`` answers the same way for an hour that occurs twice.
        fold = 0 if local.replace(tzinfo=self, fold=0).utcoffset() == converted.utcoffset() else 1
        return local.replace(tzinfo=self, fold=fold)

    def __str__(self) -> str:
        name = os_zone_name()
        if name:
            return name
        # Stable across a DST change: the schedule signature must not move the
        # stored weekly deadline when the offset shifts.
        return f"local time (UTC{_format_offset(_standard_zone_offset())})"


def _system_localize(moment: datetime) -> datetime:
    """Interpret a naive wall time in the operating system's zone, with DST."""
    return moment.astimezone()


def _system_local_time(instant: datetime) -> datetime:
    """Convert a UTC instant to the operating system's local time."""
    return instant.replace(tzinfo=timezone.utc).astimezone()


def _standard_zone_offset() -> timedelta:
    """The offset the platform reports outside daylight saving time."""
    return timedelta(seconds=-time.timezone)


def _standard_zone_name() -> str | None:
    return time.tzname[0] or None


def _shift(moment: datetime, offset: timedelta) -> datetime:
    """Add an offset without leaving the representable datetime range."""
    try:
        return moment + offset
    except OverflowError:
        return datetime.max if offset > timedelta(0) else datetime.min


def _standard_offset(naive: datetime) -> timedelta:
    """The offset the C library uses for this wall time outside DST."""
    try:
        stamp = time.mktime((naive.year, naive.month, naive.day, naive.hour, naive.minute, naive.second, 0, 0, 0))
        return naive - datetime.fromtimestamp(stamp, timezone.utc).replace(tzinfo=None)
    except PLATFORM_CONVERSION_ERRORS:
        return _standard_zone_offset()


def _format_offset(offset: timedelta) -> str:
    total = int(offset.total_seconds())
    sign = "-" if total < 0 else "+"
    hours, minutes = divmod(abs(total) // 60, 60)
    return f"{sign}{hours:02d}:{minutes:02d}"


def os_zone_name() -> str | None:
    """Best-effort IANA name of the operating system's zone, for display only."""
    name = ""
    try:
        name = Path("/etc/timezone").read_text(encoding="utf-8").strip()
    except OSError:
        target = os.path.realpath("/etc/localtime")
        index = target.find(_ZONEINFO_MARKER)
        name = target[index + len(_ZONEINFO_MARKER) :] if index >= 0 else ""
    if not name:
        return None
    try:
        ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError):
        return None
    return name


def system_local_zone() -> tzinfo | None:
    """The operating system's zone, or None when the platform cannot report one."""
    try:
        _system_localize(datetime.now())
    except PLATFORM_CONVERSION_ERRORS:
        logger.warning("Operating system timezone unavailable, falling back to UTC", exc_info=True)
        return None
    return SystemLocalZone()


def _tz_setting() -> str:
    """The TZ override from the environment; the OS zone applies when it is empty."""
    return os.environ.get("TZ", "").strip()


def local_zone() -> tzinfo:
    """Resolve the local zone from TZ, else the operating system's own zone."""
    tz_name = _tz_setting()
    if tz_name:
        try:
            return ZoneInfo(tz_name)
        except (ValueError, ZoneInfoNotFoundError):
            logger.warning("Unrecognised TZ env value %r, using the operating system zone", tz_name)
    zone = system_local_zone()
    if zone is not None:
        return zone
    try:
        return ZoneInfo("UTC")
    except ZoneInfoNotFoundError:
        return timezone.utc


def day_zone(name: str | None = None) -> tzinfo:
    """Resolve a caller's IANA zone or use the appliance zone."""
    if name:
        try:
            return ZoneInfo(name)
        except (ValueError, ZoneInfoNotFoundError):
            pass
    return local_zone()


def local_date_start(day: date, zone: tzinfo) -> datetime:
    """Convert local midnight to the naive UTC used by persisted timestamps."""
    if day == date.min:
        return datetime.min
    return datetime.combine(day, clock_time.min, zone).astimezone(timezone.utc).replace(tzinfo=None)


def local_date_end(day: date, zone: tzinfo) -> datetime:
    if day == date.max:
        return datetime.max
    return local_date_start(day + timedelta(days=1), zone) - timedelta(microseconds=1)


def calendar_bounds(
    date_from: date | None, date_to: date | None, tz: str | None = None
) -> tuple[datetime | None, datetime | None]:
    if not (date_from or date_to):
        return None, None
    zone = day_zone(tz)
    return local_date_start(date_from, zone) if date_from else None, local_date_end(date_to, zone) if date_to else None


def parse_calendar_bound(value: str, tz: str | None = None, *, end: bool = False) -> datetime:
    """Date-only filters span local days. Explicit timestamps retain their offset."""
    if len(value) == 10:
        day = date.fromisoformat(value)
        return (local_date_end if end else local_date_start)(day, day_zone(tz))
    return datetime.fromisoformat(value)


def utcnow_naive() -> datetime:
    """Return the current UTC instant without tzinfo for naive DateTime columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_naive_utc(dt: datetime | None) -> datetime | None:
    """Normalise an aware or naive datetime to naive UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def local_day_start(now_utc: datetime, *, days_ago: int = 0) -> datetime:
    """Return local midnight days_ago as a UTC instant."""
    tz = local_zone()
    local_now = now_utc.astimezone(tz)
    local_midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
    if days_ago:
        local_midnight = (local_midnight - timedelta(days=days_ago)).replace(
            hour=0,
            minute=0,
            second=0,
            microsecond=0,
            fold=0,
        )
    return local_midnight.astimezone(timezone.utc)


def next_local_hour(now_utc: datetime) -> datetime:
    """Return the next top-of-the-hour local time as a UTC instant."""
    tz = local_zone()
    local_now = now_utc.astimezone(tz)
    local_next = (local_now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0, fold=0)
    return local_next.astimezone(timezone.utc)
