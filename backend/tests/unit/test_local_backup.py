"""Unit tests for scheduled local backup service (#884)."""

import errno
import json
import os
import shutil
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from backend.app.schemas.settings import AppSettingsUpdate
from backend.app.services import local_backup
from backend.app.services.full_backup_files import (
    INCOMPLETE_BACKUP_MANIFEST,
    extract_backup_zip,
    write_backup_zip,
)
from backend.app.services.local_backup import LocalBackupService


class TestCalculateNextRun:
    """Tests for _calculate_next_run scheduling logic.

    The HH:MM picker is interpreted in the container's local timezone (TZ env
    var, UTC fallback). Each test pins TZ so the assertions don't depend on
    the test runner's environment.
    """

    def test_hourly_returns_next_full_hour(self, monkeypatch):
        monkeypatch.setenv("TZ", "UTC")
        service = LocalBackupService()
        now = datetime(2026, 4, 12, 14, 30, 0, tzinfo=timezone.utc)
        with patch("backend.app.services.local_backup.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            result = service._calculate_next_run("hourly", "03:00")
        assert result.hour == 15
        assert result.minute == 0

    def test_daily_before_target_time_schedules_today_utc(self, monkeypatch):
        monkeypatch.setenv("TZ", "UTC")
        service = LocalBackupService()
        now = datetime(2026, 4, 12, 2, 0, 0, tzinfo=timezone.utc)
        with patch("backend.app.services.local_backup.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            result = service._calculate_next_run("daily", "03:00")
        assert result == datetime(2026, 4, 12, 3, 0, 0, tzinfo=timezone.utc)

    def test_daily_after_target_time_schedules_tomorrow_utc(self, monkeypatch):
        monkeypatch.setenv("TZ", "UTC")
        service = LocalBackupService()
        now = datetime(2026, 4, 12, 4, 0, 0, tzinfo=timezone.utc)
        with patch("backend.app.services.local_backup.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            result = service._calculate_next_run("daily", "03:00")
        assert result == datetime(2026, 4, 13, 3, 0, 0, tzinfo=timezone.utc)

    def test_weekly_adds_full_week_utc(self, monkeypatch):
        monkeypatch.setenv("TZ", "UTC")
        service = LocalBackupService()
        now = datetime(2026, 4, 12, 2, 0, 0, tzinfo=timezone.utc)
        with patch("backend.app.services.local_backup.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            result = service._calculate_next_run("weekly", "03:00")
        assert result == datetime(2026, 4, 19, 3, 0, 0, tzinfo=timezone.utc)

    def test_weekly_after_target_time_stays_on_same_weekday(self, monkeypatch):
        monkeypatch.setenv("TZ", "UTC")
        service = LocalBackupService()
        now = datetime(2026, 4, 12, 4, 0, 0, tzinfo=timezone.utc)
        with patch("backend.app.services.local_backup.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            result = service._calculate_next_run("weekly", "03:00")
        assert result == datetime(2026, 4, 19, 3, 0, 0, tzinfo=timezone.utc)

    def test_twelve_hour_stored_time_is_honoured(self, monkeypatch):
        """A stored "8:00 PM" must schedule at 20:00 instead of silently at 03:00."""
        monkeypatch.setenv("TZ", "UTC")
        service = LocalBackupService()
        now = datetime(2026, 4, 12, 10, 0, 0, tzinfo=timezone.utc)
        with patch("backend.app.services.local_backup.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            result = service._calculate_next_run("daily", "8:00 PM")
        assert result == datetime(2026, 4, 12, 20, 0, 0, tzinfo=timezone.utc)

    def test_out_of_range_stored_time_falls_back_to_0300(self, monkeypatch):
        """A stored "25:00" must not raise on every scheduler pass."""
        monkeypatch.setenv("TZ", "UTC")
        service = LocalBackupService()
        now = datetime(2026, 4, 12, 2, 0, 0, tzinfo=timezone.utc)
        with patch("backend.app.services.local_backup.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            result = service._calculate_next_run("daily", "25:00")
        assert result == datetime(2026, 4, 12, 3, 0, 0, tzinfo=timezone.utc)

    def test_invalid_time_defaults_to_0300(self, monkeypatch):
        monkeypatch.setenv("TZ", "UTC")
        service = LocalBackupService()
        now = datetime(2026, 4, 12, 2, 0, 0, tzinfo=timezone.utc)
        with patch("backend.app.services.local_backup.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            result = service._calculate_next_run("daily", "invalid")
        assert result.hour == 3
        assert result.minute == 0

    def test_unknown_schedule_type_defaults_to_daily(self, monkeypatch):
        monkeypatch.setenv("TZ", "UTC")
        service = LocalBackupService()
        now = datetime(2026, 4, 12, 2, 0, 0, tzinfo=timezone.utc)
        with patch("backend.app.services.local_backup.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            result = service._calculate_next_run("every_5_min", "03:00")
        # Should fall through to daily behavior (time-based)
        assert result.hour == 3

    def test_daily_berlin_local_time_converts_to_utc(self, monkeypatch):
        """User in Europe/Berlin entering 21:00 should run at 19:00 UTC (CEST/UTC+2)."""
        monkeypatch.setenv("TZ", "Europe/Berlin")
        service = LocalBackupService()
        # Mid-June: Europe/Berlin is CEST (+02:00)
        now = datetime(2026, 6, 15, 10, 0, 0, tzinfo=timezone.utc)  # 12:00 Berlin
        with patch("backend.app.services.local_backup.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            result = service._calculate_next_run("daily", "21:00")
        # 21:00 Berlin (CEST, +02:00) on 2026-06-15 == 19:00 UTC same day
        assert result == datetime(2026, 6, 15, 19, 0, 0, tzinfo=timezone.utc)

    def test_daily_istanbul_local_time_converts_to_utc(self, monkeypatch):
        """The #1602 reporter: UTC+3 user entering 21:00 should run at 18:00 UTC."""
        monkeypatch.setenv("TZ", "Europe/Istanbul")
        service = LocalBackupService()
        now = datetime(2026, 6, 15, 10, 0, 0, tzinfo=timezone.utc)  # 13:00 Istanbul
        with patch("backend.app.services.local_backup.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            result = service._calculate_next_run("daily", "21:00")
        assert result == datetime(2026, 6, 15, 18, 0, 0, tzinfo=timezone.utc)

    def test_no_tz_env_uses_the_operating_system_zone(self, monkeypatch):
        """Without TZ the shared resolver supplies the zone, not UTC."""
        from zoneinfo import ZoneInfo

        monkeypatch.delenv("TZ", raising=False)
        monkeypatch.setattr(local_backup, "local_zone", lambda: ZoneInfo("Europe/Berlin"))
        service = LocalBackupService()
        now = datetime(2026, 6, 15, 10, 0, 0, tzinfo=timezone.utc)
        with patch("backend.app.services.local_backup.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            result = service._calculate_next_run("daily", "21:00")
        # 21:00 Berlin (CEST) is 19:00 UTC, so today's slot is still ahead.
        assert result == datetime(2026, 6, 15, 19, 0, 0, tzinfo=timezone.utc)

    def test_unrecognised_tz_uses_the_operating_system_zone(self, monkeypatch):
        from zoneinfo import ZoneInfo

        monkeypatch.setenv("TZ", "Not/A_Real_Zone")
        monkeypatch.setattr(local_backup, "local_zone", lambda: ZoneInfo("Europe/Istanbul"))
        service = LocalBackupService()
        now = datetime(2026, 6, 15, 10, 0, 0, tzinfo=timezone.utc)
        with patch("backend.app.services.local_backup.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            result = service._calculate_next_run("daily", "21:00")
        assert result == datetime(2026, 6, 15, 18, 0, 0, tzinfo=timezone.utc)

    def test_zoneinfo_unavailable_still_schedules_in_the_system_zone(self, monkeypatch):
        """Windows installer ships an embedded Python without the IANA tz DB
        (no system tzdata, no ``tzdata`` PyPI package). Scheduling must not need
        it: the operating system's own zone answers the offsets, and the status
        route still gets a display string instead of a 500.
        """
        from zoneinfo import ZoneInfoNotFoundError

        from backend.app.services import local_backup as lb_module
        from backend.app.utils import local_time as lt

        def _always_missing(_key):
            raise ZoneInfoNotFoundError("no tz database on this platform")

        monkeypatch.delenv("TZ", raising=False)
        monkeypatch.setattr(lt, "ZoneInfo", _always_missing)

        zone = lb_module._local_zone()

        assert zone.utcoffset(datetime(2026, 6, 15, 12)) is not None
        assert str(zone).startswith("local time (UTC")

    def test_dst_spring_forward_gap_does_not_crash(self, monkeypatch):
        """Europe/Berlin spring-forward 2026-03-29 jumps 02:00 → 03:00 local;
        02:30 wall-clock does not exist. ``replace(hour=2, minute=30)`` should
        still normalise to a valid UTC instant via astimezone, not raise.
        """
        monkeypatch.setenv("TZ", "Europe/Berlin")
        service = LocalBackupService()
        # 2026-03-29 00:30 UTC == 01:30 Berlin (CET, just before the gap)
        now = datetime(2026, 3, 29, 0, 30, 0, tzinfo=timezone.utc)
        with patch("backend.app.services.local_backup.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            # 02:30 local is in the non-existent gap on that day.
            result = service._calculate_next_run("daily", "02:30")
        # Result must be a UTC-aware datetime — exact value depends on
        # zoneinfo's gap normalisation; we just guarantee no crash and that
        # the run is in the future of ``now``.
        assert result.tzinfo == timezone.utc
        assert result > now


@pytest.fixture
async def backup_schedule_settings(db_session, test_engine, monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from backend.app.core.db_dialect import upsert_setting
    from backend.app.models.settings import Settings

    monkeypatch.setattr("backend.app.services.local_backup.async_session", async_sessionmaker(test_engine))

    async def save(**settings):
        for key, value in settings.items():
            await upsert_setting(db_session, Settings, f"local_backup_{key}", value)
        await db_session.commit()

    return save


@pytest.mark.asyncio
class TestWeeklyBackupSchedule:
    @pytest.mark.parametrize(
        ("start", "reboot", "due", "delayed", "following"),
        [
            (
                "2026-03-22T00:00+00:00",
                "2026-03-26T08:00+00:00",
                "2026-03-29T01:30+00:00",
                "2026-04-13T09:00+00:00",
                "2026-04-19T00:30+00:00",
            ),
            (
                "2026-10-18T00:00+00:00",
                "2026-10-22T08:00+00:00",
                "2026-10-25T00:30+00:00",
                "2026-10-25T01:31+00:00",
                "2026-11-01T01:30+00:00",
            ),
        ],
    )
    async def test_weekly_keeps_local_slot_through_restart_and_dst(
        self, backup_schedule_settings, monkeypatch, start, reboot, due, delayed, following
    ):
        monkeypatch.setenv("TZ", "Europe/Berlin")
        await backup_schedule_settings(enabled="true", schedule="weekly", time="02:30")
        with patch("backend.app.services.local_backup.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime.fromisoformat(start)
            original = LocalBackupService()
            await original._seed_next_run()
            assert original.get_status()["next_run"] == datetime.fromisoformat(due).isoformat()

            clock.now.return_value = datetime.fromisoformat(reboot)
            restarted = LocalBackupService()
            await restarted._seed_next_run()
            assert restarted.get_status()["next_run"] == original.get_status()["next_run"]

            clock.now.return_value = datetime.fromisoformat(delayed)
            late = LocalBackupService()
            backup = AsyncMock(return_value={"success": True})
            monkeypatch.setattr(late, "run_backup", backup)
            await late._seed_next_run()
            await late._check_scheduled_backup()
            await late._check_scheduled_backup()
            backup.assert_awaited_once()
            assert late.get_status()["next_run"] == datetime.fromisoformat(following).isoformat()

            reloaded = LocalBackupService()
            await reloaded._seed_next_run()
            assert reloaded.get_status()["next_run"] == late.get_status()["next_run"]

    async def test_weekly_uses_new_configuration_after_time_edit_and_disable(
        self, backup_schedule_settings, monkeypatch
    ):
        monkeypatch.setenv("TZ", "UTC")
        await backup_schedule_settings(enabled="true", schedule="weekly", time="03:00")
        service = LocalBackupService()
        with patch("backend.app.services.local_backup.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 4, 6, 1, tzinfo=timezone.utc)
            await service._seed_next_run()
            assert service.get_status()["next_run"] == "2026-04-13T03:00:00+00:00"

            clock.now.return_value = datetime(2026, 4, 8, 8, tzinfo=timezone.utc)
            await backup_schedule_settings(time="09:00")
            await service._check_scheduled_backup()
            assert service.get_status()["next_run"] == "2026-04-15T09:00:00+00:00"

            await backup_schedule_settings(enabled="false")
            await service._check_scheduled_backup()
            assert service.get_status()["next_run"] is None

            await backup_schedule_settings(enabled="true")
            clock.now.return_value = datetime(2026, 4, 9, 8, tzinfo=timezone.utc)
            restarted = LocalBackupService()
            await restarted._seed_next_run()
            assert restarted.get_status()["next_run"] == "2026-04-16T09:00:00+00:00"

    async def test_weekly_recovers_from_corrupt_saved_deadline(self, backup_schedule_settings, monkeypatch):
        monkeypatch.setenv("TZ", "UTC")
        await backup_schedule_settings(enabled="true", schedule="weekly", time="03:00", weekly_next_run="{")
        with patch("backend.app.services.local_backup.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 4, 6, 4, tzinfo=timezone.utc)
            service = LocalBackupService()
            await service._seed_next_run()
            assert service.get_status()["next_run"] == "2026-04-13T03:00:00+00:00"

    async def test_weekly_retries_saving_the_advanced_deadline_after_storage_error(
        self, backup_schedule_settings, monkeypatch
    ):
        from backend.app.services import local_backup

        monkeypatch.setenv("TZ", "UTC")
        await backup_schedule_settings(enabled="true", schedule="weekly", time="03:00")
        service = LocalBackupService()
        backup = AsyncMock(return_value={"success": True})
        monkeypatch.setattr(service, "run_backup", backup)
        with patch("backend.app.services.local_backup.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 4, 6, 1, tzinfo=timezone.utc)
            await service._seed_next_run()

            clock.now.return_value = datetime(2026, 4, 13, 3, tzinfo=timezone.utc)
            with (
                patch.object(local_backup, "upsert_setting", side_effect=RuntimeError("database unavailable")),
                pytest.raises(RuntimeError, match="database unavailable"),
            ):
                await service._check_scheduled_backup()

            await service._check_scheduled_backup()
            backup.assert_awaited_once()
            restarted = LocalBackupService()
            await restarted._seed_next_run()
            assert restarted.get_status()["next_run"] == "2026-04-20T03:00:00+00:00"


class TestPruneBackups:
    """Tests for backup retention pruning."""

    def test_prune_keeps_retention_count(self, tmp_path):
        service = LocalBackupService()
        # Create 5 backup files
        for i in range(5):
            f = tmp_path / f"printops-backup-20260412-{i:06d}.zip"
            f.write_text(f"backup{i}")
        service._prune_backups(tmp_path, retention=3)
        remaining = list(tmp_path.glob("printops-backup-*.zip"))
        assert len(remaining) == 3

    def test_prune_noop_when_under_retention(self, tmp_path):
        service = LocalBackupService()
        for i in range(2):
            f = tmp_path / f"printops-backup-20260412-{i:06d}.zip"
            f.write_text(f"backup{i}")
        service._prune_backups(tmp_path, retention=5)
        remaining = list(tmp_path.glob("printops-backup-*.zip"))
        assert len(remaining) == 2

    def test_prune_only_touches_matching_files(self, tmp_path):
        service = LocalBackupService()
        # Create backup files and a non-backup file
        for i in range(3):
            f = tmp_path / f"printops-backup-20260412-{i:06d}.zip"
            f.write_text(f"backup{i}")
        other = tmp_path / "other_file.txt"
        other.write_text("keep me")
        service._prune_backups(tmp_path, retention=1)
        assert other.exists()
        remaining = list(tmp_path.glob("printops-backup-*.zip"))
        assert len(remaining) == 1


class TestResolveBackupFile:
    """Tests for backup file resolution with path traversal protection."""

    def test_valid_filename(self, tmp_path):
        service = LocalBackupService()
        f = tmp_path / "printops-backup-20260412-120000.zip"
        f.write_text("data")
        result = service.resolve_backup_file(str(tmp_path), "printops-backup-20260412-120000.zip")
        assert result == f

    def test_path_traversal_blocked(self, tmp_path):
        service = LocalBackupService()
        result = service.resolve_backup_file(str(tmp_path), "../etc/passwd")
        assert result is None

    def test_backslash_blocked(self, tmp_path):
        service = LocalBackupService()
        result = service.resolve_backup_file(str(tmp_path), "..\\etc\\passwd")
        assert result is None

    def test_dotdot_blocked(self, tmp_path):
        service = LocalBackupService()
        result = service.resolve_backup_file(str(tmp_path), "..printops-backup.zip")
        assert result is None

    def test_wrong_prefix_blocked(self, tmp_path):
        service = LocalBackupService()
        f = tmp_path / "evil-file.zip"
        f.write_text("data")
        result = service.resolve_backup_file(str(tmp_path), "evil-file.zip")
        assert result is None

    def test_nonexistent_file(self, tmp_path):
        service = LocalBackupService()
        result = service.resolve_backup_file(str(tmp_path), "printops-backup-20260412-120000.zip")
        assert result is None


class TestDeleteBackup:
    """Tests for backup deletion."""

    def test_delete_valid_backup(self, tmp_path):
        service = LocalBackupService()
        f = tmp_path / "printops-backup-20260412-120000.zip"
        f.write_text("data")
        result = service.delete_backup(str(tmp_path), "printops-backup-20260412-120000.zip")
        assert result["success"] is True
        assert not f.exists()

    def test_delete_nonexistent_backup(self, tmp_path):
        service = LocalBackupService()
        result = service.delete_backup(str(tmp_path), "printops-backup-20260412-120000.zip")
        assert result["success"] is False

    def test_delete_path_traversal_blocked(self, tmp_path):
        service = LocalBackupService()
        result = service.delete_backup(str(tmp_path), "../important.zip")
        assert result["success"] is False


class TestListBackups:
    """Tests for backup listing."""

    def test_list_empty_dir(self, tmp_path):
        service = LocalBackupService()
        result = service.list_backups(str(tmp_path))
        assert result == []

    def test_list_nonexistent_dir(self):
        service = LocalBackupService()
        result = service.list_backups("/nonexistent/path/12345")
        assert result == []

    def test_list_only_matching_files(self, tmp_path):
        service = LocalBackupService()
        (tmp_path / "printops-backup-20260412-120000.zip").write_text("a")
        (tmp_path / "printops-backup-20260412-130000.zip").write_text("bb")
        (tmp_path / "other-file.txt").write_text("ccc")
        result = service.list_backups(str(tmp_path))
        assert len(result) == 2
        assert all(r["filename"].startswith("printops-backup-") for r in result)

    def test_list_sorted_newest_first(self, tmp_path):
        import time

        service = LocalBackupService()
        f1 = tmp_path / "printops-backup-20260412-120000.zip"
        f1.write_text("a")
        time.sleep(0.05)
        f2 = tmp_path / "printops-backup-20260412-130000.zip"
        f2.write_text("b")
        result = service.list_backups(str(tmp_path))
        assert result[0]["filename"] == "printops-backup-20260412-130000.zip"

    def test_list_includes_size(self, tmp_path):
        service = LocalBackupService()
        (tmp_path / "printops-backup-20260412-120000.zip").write_bytes(b"x" * 1024)
        result = service.list_backups(str(tmp_path))
        assert result[0]["size"] == 1024


class TestGetStatus:
    """Tests for status reporting."""

    def test_initial_status(self):
        service = LocalBackupService()
        status = service.get_status()
        assert status["is_running"] is False
        assert status["last_backup_at"] is None
        assert status["last_status"] is None
        assert status["next_run"] is None


def _backup_source(tmp_path: Path) -> Path:
    source = tmp_path / "archive"
    source.mkdir()
    (source / "ok.gcode").write_text("ok")
    return source


class TestIncompleteBackupGaps:
    """A backup with gaps must be recognisable and must not abort the whole copy."""

    @pytest.mark.skipif(os.name != "posix", reason="POSIX mode bits required")
    def test_unreadable_file_is_reported_and_recorded_in_zip(self, tmp_path):
        if os.geteuid() == 0:
            pytest.skip("root can read every file")
        source = _backup_source(tmp_path)
        unreadable = source / "secret.gcode"
        unreadable.write_text("secret")
        unreadable.chmod(0)
        staging = tmp_path / "staging"
        staging.mkdir()
        output_dir = tmp_path / "backups"
        output_dir.mkdir()
        previous = output_dir / "printops-backup-20260101-000000.zip"
        previous.write_bytes(b"complete backup")
        try:
            zip_path, missing = write_backup_zip(staging, tmp_path, [("archive", source)], output_dir, previous.name)
        finally:
            unreadable.chmod(0o600)

        assert missing == ["archive/secret.gcode"]
        assert zip_path.name == "printops-backup-incomplete-20260101-000000.zip"
        assert previous.read_bytes() == b"complete backup"
        with zipfile.ZipFile(zip_path) as archive:
            manifest = json.loads(archive.read(INCOMPLETE_BACKUP_MANIFEST))
            assert archive.read("archive/ok.gcode") == b"ok"
        assert manifest["missing_paths"] == ["archive/secret.gcode"]
        assert manifest["incomplete"] is True

        restored = tmp_path / "restored"
        restored.mkdir()
        with zip_path.open("rb") as source_file, pytest.raises(HTTPException) as error:
            extract_backup_zip(source_file, restored)
        assert error.value.status_code == 400
        assert "incomplete" in error.value.detail
        assert not list(restored.iterdir())

    def test_vanished_file_is_not_a_gap(self, tmp_path, monkeypatch):
        source = _backup_source(tmp_path)
        vanished = source / "gone.gcode"
        vanished.write_text("x")
        original_copy2 = shutil.copy2

        def copy2(src, dst, *args, **kwargs):
            if Path(src).name == "gone.gcode":
                raise FileNotFoundError(errno.ENOENT, "No such file or directory", str(src))
            return original_copy2(src, dst, *args, **kwargs)

        monkeypatch.setattr(shutil, "copy2", copy2)
        staging = tmp_path / "staging"
        staging.mkdir()
        zip_path, missing = write_backup_zip(staging, tmp_path, [("archive", source)], None, "backup.zip")

        assert missing == []
        with zipfile.ZipFile(zip_path) as archive:
            assert INCOMPLETE_BACKUP_MANIFEST not in archive.namelist()

    def test_full_target_aborts_the_backup(self, tmp_path, monkeypatch):
        source = _backup_source(tmp_path)

        def copy2(src, dst, *args, **kwargs):
            raise OSError(errno.ENOSPC, "No space left on device", str(dst))

        monkeypatch.setattr(shutil, "copy2", copy2)
        staging = tmp_path / "staging"
        staging.mkdir()
        output_dir = tmp_path / "out"
        output_dir.mkdir()
        with pytest.raises(OSError) as error:
            write_backup_zip(staging, tmp_path, [("archive", source)], output_dir, "backup.zip")
        assert error.value.errno == errno.ENOSPC
        assert list(output_dir.iterdir()) == []

    def test_vanished_folder_is_not_a_gap(self, tmp_path, monkeypatch):
        source = _backup_source(tmp_path)
        vanished = source / "sub"
        vanished.mkdir()
        (vanished / "old.gcode").write_text("x")
        original_scandir = os.scandir

        def scandir(path="."):
            if isinstance(path, (str, os.PathLike)) and Path(path) == vanished:
                shutil.rmtree(vanished)
            return original_scandir(path)

        monkeypatch.setattr(os, "scandir", scandir)
        staging = tmp_path / "staging"
        staging.mkdir()
        zip_path, missing = write_backup_zip(staging, tmp_path, [("archive", source)], None, "backup.zip")

        assert missing == []
        with zipfile.ZipFile(zip_path) as archive:
            assert INCOMPLETE_BACKUP_MANIFEST not in archive.namelist()

    def test_full_target_while_creating_directories_aborts(self, tmp_path, monkeypatch):
        source = _backup_source(tmp_path)
        (source / "sub").mkdir()
        (source / "sub" / "file.gcode").write_text("x")
        original_mkdir = os.mkdir

        def mkdir(path, *args, **kwargs):
            if Path(path).name == "sub":
                raise OSError(errno.ENOSPC, "No space left on device", str(path))
            return original_mkdir(path, *args, **kwargs)

        monkeypatch.setattr(os, "mkdir", mkdir)
        staging = tmp_path / "staging"
        staging.mkdir()
        with pytest.raises(OSError) as error:
            write_backup_zip(staging, tmp_path, [("archive", source)], None, "backup.zip")

        assert error.value.errno == errno.ENOSPC


class TestRunBackupWithGaps:
    """An incomplete local backup fails visibly and keeps complete backups."""

    @staticmethod
    def _patch_create_backup_zip(monkeypatch, missing: list[str], filename: str):
        async def fake_create_backup_zip(output_path=None):
            path = output_path / filename
            path.write_text("zip")
            return path, filename, missing

        monkeypatch.setattr("backend.app.api.routes.settings.create_backup_zip", fake_create_backup_zip)

    @pytest.mark.asyncio
    async def test_gaps_fail_and_do_not_prune_complete_backups(self, tmp_path, monkeypatch):
        complete = tmp_path / "printops-backup-20260101-000000.zip"
        complete.write_text("complete")
        os.utime(complete, (1_000_000_000, 1_000_000_000))
        filename = "printops-backup-incomplete-20260102-000000.zip"
        self._patch_create_backup_zip(monkeypatch, ["archive/secret.gcode"], filename)

        service = LocalBackupService()
        result = await service.run_backup({"path": str(tmp_path), "retention": 1})

        assert result["success"] is False
        assert result["filename"] == filename
        assert "1 file(s) could not be copied" in result["message"]
        assert "archive/secret.gcode" in result["message"]
        assert service.get_status()["last_status"] == "failed"
        assert complete.exists()
        assert (tmp_path / filename).exists()

    @pytest.mark.asyncio
    async def test_only_the_newest_incomplete_backup_is_kept(self, tmp_path, monkeypatch):
        older = tmp_path / "printops-backup-incomplete-20260101-000000.zip"
        older.write_text("old incomplete")
        os.utime(older, (1_000_000_000, 1_000_000_000))
        filename = "printops-backup-incomplete-20260102-000000.zip"
        self._patch_create_backup_zip(monkeypatch, ["icons/logo.png"], filename)

        service = LocalBackupService()
        await service.run_backup({"path": str(tmp_path), "retention": 5})

        assert not older.exists()
        assert (tmp_path / filename).exists()

    @pytest.mark.asyncio
    async def test_clean_backup_prunes_as_before_and_ignores_incomplete_files(self, tmp_path, monkeypatch):
        for index in range(3):
            old = tmp_path / f"printops-backup-2026010{index + 1}-000000.zip"
            old.write_text("complete")
            os.utime(old, (1_000_000_000 + index, 1_000_000_000 + index))
        leftover = tmp_path / "printops-backup-incomplete-20251201-000000.zip"
        leftover.write_text("incomplete")
        os.utime(leftover, (900_000_000, 900_000_000))
        self._patch_create_backup_zip(monkeypatch, [], "printops-backup-20260109-000000.zip")

        service = LocalBackupService()
        result = await service.run_backup({"path": str(tmp_path), "retention": 2})

        assert result["success"] is True
        assert service.get_status()["last_status"] == "success"
        remaining = sorted(
            path.name for path in tmp_path.glob("printops-backup-*.zip") if "-incomplete-" not in path.name
        )
        assert remaining == ["printops-backup-20260103-000000.zip", "printops-backup-20260109-000000.zip"]
        assert leftover.exists()


class TestLocalBackupSettingsValidation:
    """The settings schema normalises and bounds the local backup configuration."""

    def test_time_is_normalised(self):
        update = AppSettingsUpdate.model_validate({"local_backup_time": "8:00 PM"})
        assert update.local_backup_time == "20:00"

    @pytest.mark.parametrize("value", ["25:00", "abc", "", "8:00 PMX"])
    def test_invalid_time_is_rejected(self, value):
        with pytest.raises(ValidationError):
            AppSettingsUpdate.model_validate({"local_backup_time": value})

    @pytest.mark.parametrize("schedule", ["hourly", "daily", "weekly"])
    def test_known_schedule_is_accepted(self, schedule):
        update = AppSettingsUpdate.model_validate({"local_backup_schedule": schedule})
        assert update.local_backup_schedule == schedule

    @pytest.mark.parametrize("schedule", ["monthly", "every_5_min", ""])
    def test_unknown_schedule_is_rejected(self, schedule):
        with pytest.raises(ValidationError):
            AppSettingsUpdate.model_validate({"local_backup_schedule": schedule})

    @pytest.mark.parametrize("retention", [1, 100])
    def test_retention_bounds_are_inclusive(self, retention):
        update = AppSettingsUpdate.model_validate({"local_backup_retention": retention})
        assert update.local_backup_retention == retention

    @pytest.mark.parametrize("retention", [0, -1, 101])
    def test_retention_outside_bounds_is_rejected(self, retention):
        with pytest.raises(ValidationError):
            AppSettingsUpdate.model_validate({"local_backup_retention": retention})
