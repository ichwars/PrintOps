"""Without TZ, calendar and schedule times use the operating system's zone."""

import time
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest

from backend.app.services.local_backup import LocalBackupService
from backend.app.utils import local_time

needs_system_zone = pytest.mark.skipif(
    not hasattr(time, "tzset"), reason="needs a C library that can switch the process zone"
)


@pytest.fixture
def os_zone_berlin(monkeypatch):
    """The operating system runs in Europe/Berlin while TZ stays unset.

    ``TZ`` is read by the C library and by ``local_zone``; the reader is patched
    so the resolver takes its operating-system branch while the process zone is
    really Berlin.
    """
    if not hasattr(time, "tzset"):
        yield
        return
    try:
        with monkeypatch.context() as zone:
            zone.setenv("TZ", "Europe/Berlin")
            time.tzset()
            zone.setattr(local_time, "_tz_setting", lambda: "")
            yield
    finally:
        time.tzset()


@needs_system_zone
def test_no_tz_uses_the_operating_system_zone_with_its_dst_rules(os_zone_berlin):
    zone = local_time.local_zone()

    assert zone.utcoffset(datetime(2026, 7, 1, 12)) == timedelta(hours=2)
    assert zone.dst(datetime(2026, 7, 1, 12)) == timedelta(hours=1)
    assert zone.utcoffset(datetime(2026, 1, 15, 12)) == timedelta(hours=1)
    assert zone.dst(datetime(2026, 1, 15, 12)) == timedelta(0)


@needs_system_zone
def test_fromutc_keeps_both_occurrences_of_a_repeated_hour(os_zone_berlin):
    zone = local_time.local_zone()

    first = zone.fromutc(datetime(2026, 10, 25, 0, 30, tzinfo=zone))
    second = zone.fromutc(datetime(2026, 10, 25, 1, 30, tzinfo=zone))

    assert (first.hour, first.fold) == (2, 0)
    assert (second.hour, second.fold) == (2, 1)
    assert first.utcoffset() == timedelta(hours=2)
    assert second.utcoffset() == timedelta(hours=1)


@needs_system_zone
def test_a_backup_at_0300_stays_at_0300_local_across_the_clock_change(os_zone_berlin):
    service = LocalBackupService()
    planned = (
        # 2026-10-20 is still summer time, 2026-10-28 already winter time.
        (datetime(2026, 10, 20, 12, 0, tzinfo=timezone.utc), datetime(2026, 10, 21, 1, 0, tzinfo=timezone.utc)),
        (datetime(2026, 10, 28, 12, 0, tzinfo=timezone.utc), datetime(2026, 10, 29, 2, 0, tzinfo=timezone.utc)),
    )

    for now, expected in planned:
        with patch("backend.app.services.local_backup.datetime") as mock_datetime:
            mock_datetime.now.return_value = now
            mock_datetime.side_effect = lambda *args, **kwargs: datetime(*args, **kwargs)
            result = service._calculate_next_run("daily", "03:00")

        assert result == expected
        assert result.astimezone(ZoneInfo("Europe/Berlin")).hour == 3


def test_tz_set_still_wins(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Istanbul")

    assert str(local_time.local_zone()) == "Europe/Istanbul"


def test_an_unknown_tz_uses_the_operating_system_zone(monkeypatch):
    monkeypatch.setenv("TZ", "Not/A_Real_Zone")
    os_zone = ZoneInfo("Europe/Berlin")
    monkeypatch.setattr(local_time, "system_local_zone", lambda: os_zone)

    assert local_time.local_zone() is os_zone


def test_the_zone_name_falls_back_to_its_standard_offset(monkeypatch):
    monkeypatch.setattr(local_time, "os_zone_name", lambda: None)
    monkeypatch.setattr(local_time.time, "timezone", -3600)

    assert str(local_time.SystemLocalZone()) == "local time (UTC+01:00)"


def test_a_platform_without_any_zone_still_falls_back_to_utc(monkeypatch):
    monkeypatch.delenv("TZ", raising=False)
    monkeypatch.setattr(local_time, "system_local_zone", lambda: None)

    assert str(local_time.local_zone()) == "UTC"


def test_a_platform_without_an_iana_database_still_schedules(monkeypatch):
    """The Windows installer's embedded Python carries no IANA tz database."""
    monkeypatch.delenv("TZ", raising=False)

    def _no_database(key):
        raise ZoneInfoNotFoundError(key)

    monkeypatch.setattr(local_time, "ZoneInfo", _no_database)

    zone = local_time.local_zone()

    assert zone.utcoffset(datetime(2026, 6, 15, 12)) is not None
    assert str(zone).startswith("local time (UTC")


def _raise_for_old_dates(convert):
    """The Windows C runtime cannot convert dates before 1970."""
    return lambda moment: convert(moment) if moment.year >= 1970 else _raise_os_error()


def _raise_os_error():
    raise OSError("timestamp out of range")


@pytest.fixture
def windows_like_platform(monkeypatch):
    """Every platform conversion raises OSError for dates before 1970."""
    monkeypatch.setattr(local_time, "_system_localize", _raise_for_old_dates(local_time._system_localize))
    monkeypatch.setattr(local_time, "_system_local_time", _raise_for_old_dates(local_time._system_local_time))


def test_an_old_date_falls_back_to_the_standard_offset(windows_like_platform):
    zone = local_time.SystemLocalZone()

    assert zone.utcoffset(datetime(1900, 1, 1, 12)) == timedelta(seconds=-time.timezone)
    assert zone.tzname(datetime(1900, 1, 1, 12)) == time.tzname[0]
    assert isinstance(zone.dst(datetime(1900, 1, 1, 12)), timedelta)


def test_a_calendar_day_before_1970_is_still_convertible(windows_like_platform, monkeypatch):
    """An old date_from must not turn a calendar filter into a 500."""
    monkeypatch.setattr(local_time.time, "timezone", -3600)
    zone = local_time.SystemLocalZone()

    assert local_time.local_date_start(date(1900, 1, 1), zone) == datetime(1899, 12, 31, 23, 0)
    assert local_time.local_date_start(date(1, 1, 2), zone) == datetime(1, 1, 1, 23, 0)


def test_fromutc_falls_back_and_stays_inside_the_datetime_range(windows_like_platform):
    zone = local_time.SystemLocalZone()
    standard = timedelta(seconds=-time.timezone)

    converted = zone.fromutc(datetime(1900, 1, 1, 12, tzinfo=zone)).replace(tzinfo=None)
    assert converted == datetime(1900, 1, 1, 12) + standard
    assert zone.fromutc(datetime.max.replace(tzinfo=zone)).year == 9999
    assert zone.fromutc(datetime.min.replace(tzinfo=zone)).year == 1


def test_the_end_of_the_datetime_range_does_not_raise():
    """datetime.max cannot be converted on any platform; the fallback carries it."""
    zone = local_time.SystemLocalZone()

    assert zone.utcoffset(datetime.max) is not None
    assert zone.fromutc(datetime.max.replace(tzinfo=zone)).year == 9999


def test_a_platform_that_cannot_convert_the_current_time_reports_no_zone(monkeypatch):
    monkeypatch.delenv("TZ", raising=False)
    monkeypatch.setattr(local_time, "_system_localize", lambda moment: _raise_os_error())

    assert local_time.system_local_zone() is None
    assert str(local_time.local_zone()) == "UTC"
