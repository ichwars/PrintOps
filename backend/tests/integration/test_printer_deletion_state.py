"""Printer removal preserves history while discarding that printer's live state."""

import asyncio
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from backend.app.api.routes import camera, printers
from backend.app.core.config import settings
from backend.app.models.active_print_session import ActivePrintSession
from backend.app.models.active_print_spoolman import ActivePrintSpoolman
from backend.app.models.archive import PrintArchive
from backend.app.models.library import LibraryFile
from backend.app.models.pipeline_run import PipelineJob, PipelineRun
from backend.app.models.print_queue import PrintQueueItem, PrintQueueVariant
from backend.app.models.slicer_pipeline import SlicerPipeline
from backend.app.services import kprofile_drift, usage_tracker
from backend.app.services.print_scheduler import scheduler

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_delete_printer_releases_only_its_live_state_and_keeps_archives(
    async_client, db_session, printer_factory, monkeypatch, tmp_path
):
    from backend.app import main

    removed = await printer_factory()
    other = await printer_factory()
    archive = PrintArchive(printer_id=removed.id, filename="fixture.3mf", file_path="/unused", file_size=1)
    db_session.add(archive)
    await db_session.flush()
    pipeline = SlicerPipeline(
        name="Targeted pipeline",
        printer_preset_source="local",
        printer_preset_id="printer",
        process_preset_source="local",
        process_preset_id="process",
        filament_presets_json="[]",
        target_kind="specific_printer",
        target_printer_id=removed.id,
    )
    db_session.add(pipeline)
    await db_session.flush()
    run = PipelineRun(pipeline_id=pipeline.id, status="completed")
    db_session.add(run)
    await db_session.flush()
    job = PipelineJob(pipeline_run_id=run.id, assigned_printer_id=removed.id, status="completed")
    db_session.add_all(
        [
            ActivePrintSession(printer_id=removed.id, started_at=datetime.now(timezone.utc).replace(tzinfo=None)),
            ActivePrintSession(printer_id=other.id, started_at=datetime.now(timezone.utc).replace(tzinfo=None)),
            ActivePrintSpoolman(printer_id=removed.id, archive_id=archive.id, ams_trays={}),
            ActivePrintSpoolman(printer_id=other.id, archive_id=archive.id, ams_trays={}),
            # A queue row that outlives its printer can never be dispatched.
            PrintQueueItem(printer_id=removed.id, archive_id=archive.id, status="pending"),
            PrintQueueItem(printer_id=other.id, archive_id=archive.id, status="pending"),
            job,
        ]
    )
    await db_session.flush()
    queued = list(await db_session.scalars(select(PrintQueueItem).order_by(PrintQueueItem.id)))
    assert len(queued) == 2
    library_file = LibraryFile(
        filename="fixture.gcode.3mf", file_path="/library/fixture.gcode.3mf", file_size=1, file_type="gcode.3mf"
    )
    db_session.add(library_file)
    await db_session.flush()
    db_session.add_all(
        [
            PrintQueueVariant(queue_item_id=row.id, position=0, library_file_id=library_file.id, target_model="X1C")
            for row in queued
        ]
    )
    await db_session.commit()
    removed_id, other_id = removed.id, other.id

    monkeypatch.setattr(
        main, "_active_prints", {(removed_id, "fixture"): archive.id, (other_id, "fixture"): archive.id}
    )
    monkeypatch.setattr(main, "_print_ams_mappings", {(removed_id, archive.id): [2], (other_id, archive.id): [4]})
    monkeypatch.setattr(main, "_last_progress_milestone", {removed_id: 40, other_id: 60})
    monkeypatch.setattr(
        printers.printer_manager, "_current_print_user", {removed_id: {"user_id": 7}, other_id: {"user_id": 8}}
    )
    monkeypatch.setattr(printers.printer_manager, "_awaiting_plate_clear", {removed_id, other_id})
    monkeypatch.setattr(usage_tracker, "_active_sessions", {removed_id: object(), other_id: object()})
    monkeypatch.setattr(camera, "_last_frames", {removed_id: b"old", other_id: b"other"})
    monkeypatch.setattr(scheduler, "_upload_backoff", {removed_id: 42, other_id: 43})
    monkeypatch.setattr(kprofile_drift, "_default_chosen", {(removed_id, 0, 0), (other_id, 0, 0)})
    offline = asyncio.create_task(asyncio.Event().wait())
    monkeypatch.setattr(main, "_printer_offline_notify_tasks", {removed_id: offline})
    monkeypatch.setattr(settings, "plate_calibration_dir", tmp_path)
    removed_image = tmp_path / f"printer_{removed_id}_ref_0.jpg"
    removed_meta = tmp_path / f"printer_{removed_id}_metadata.json"
    other_image = tmp_path / f"printer_{other_id}_ref_0.jpg"
    for path in (removed_image, removed_meta, other_image):
        path.write_bytes(b"fixture")

    try:
        response = await async_client.delete(f"/api/v1/printers/{removed_id}", params={"delete_archives": "false"})
        assert response.status_code == 200
        await db_session.refresh(archive)
        await db_session.refresh(pipeline)
        await db_session.refresh(job)
        assert archive.printer_id is None
        assert pipeline.target_printer_id is None
        assert job.assigned_printer_id is None
        assert job.status == "completed"
        assert list(await db_session.scalars(select(ActivePrintSession.printer_id))) == [other_id]
        assert list(await db_session.scalars(select(ActivePrintSpoolman.printer_id))) == [other_id]
        assert list(await db_session.scalars(select(PrintQueueItem.printer_id))) == [other_id]
        assert list(await db_session.scalars(select(PrintQueueVariant.queue_item_id))) == [queued[1].id]
        assert main._active_prints == {(other_id, "fixture"): archive.id}
        assert main._print_ams_mappings == {(other_id, archive.id): [4]}
        assert main._last_progress_milestone == {other_id: 60}
        assert printers.printer_manager.get_current_print_user(removed_id) is None
        assert not printers.printer_manager.is_awaiting_plate_clear(removed_id)
        assert printers.printer_manager.is_awaiting_plate_clear(other_id)
        assert set(usage_tracker._active_sessions) == {other_id}
        assert camera._last_frames == {other_id: b"other"}
        assert scheduler._upload_backoff == {other_id: 43}
        assert kprofile_drift._default_chosen == {(other_id, 0, 0)}
        assert offline.cancelled()
        assert not removed_image.exists() and not removed_meta.exists()
        assert other_image.read_bytes() == b"fixture"
    finally:
        if not offline.done():
            offline.cancel()
            await asyncio.gather(offline, return_exceptions=True)


async def test_create_printer_removes_preexisting_plate_files_for_its_id(async_client, monkeypatch, tmp_path):
    from unittest.mock import AsyncMock

    monkeypatch.setattr(settings, "plate_calibration_dir", tmp_path)
    monkeypatch.setattr(printers.printer_manager, "test_connection", AsyncMock(return_value={"success": True}))
    stale = tmp_path / "printer_1_ref_0.jpg"
    unrelated = tmp_path / "printer_2_ref_0.jpg"
    stale.write_bytes(b"stale")
    unrelated.write_bytes(b"other")

    response = await async_client.post(
        "/api/v1/printers/",
        json={
            "name": "New printer",
            "serial_number": "TEST0001",
            "ip_address": "192.0.2.21",
            "access_code": "test-fixture",
            "model": "X1C",
            "is_active": False,
        },
    )
    assert response.status_code == 200
    assert response.json()["id"] == 1
    assert not stale.exists()
    assert unrelated.read_bytes() == b"other"


def _archive_folder(root, name: str, filename: str):
    folder = root / "archive" / name
    folder.mkdir(parents=True)
    (folder / filename).write_bytes(b"3mf")
    return folder


@pytest.mark.parametrize("shared_reference", ["relative", "absolute", "windows", "run-media"])
async def test_delete_printer_with_archives_removes_files_and_keeps_runs(
    async_client, db_session, printer_factory, monkeypatch, tmp_path, shared_reference
):
    """Deleting a printer with its archives must remove their files (but never
    a folder another row uses) and keep finished runs without a dangling link."""
    from backend.app.models.print_log import PrintLogEntry

    monkeypatch.setattr(settings, "base_dir", tmp_path)
    monkeypatch.setattr(settings, "archive_dir", tmp_path / "archive")
    removed = await printer_factory()
    other = await printer_factory()

    shared_folder = _archive_folder(tmp_path, "shared", "shared.3mf")
    own_folder = _archive_folder(tmp_path, "own", "own.3mf")
    kept_folder = _archive_folder(tmp_path, "kept", "kept.3mf")

    doomed_shared = PrintArchive(
        printer_id=removed.id, filename="shared.3mf", file_path="archive/shared/shared.3mf", file_size=1
    )
    doomed_own = PrintArchive(printer_id=removed.id, filename="own.3mf", file_path="archive/own/own.3mf", file_size=1)
    survivor_paths = {
        "relative": "archive/shared/survivor.3mf",
        "absolute": str(shared_folder / "survivor.3mf"),
        "windows": r"archive\shared\survivor.3mf",
        "run-media": "archive/unrelated/survivor.3mf",
    }
    survivor = PrintArchive(
        printer_id=other.id, filename="survivor.3mf", file_path=survivor_paths[shared_reference], file_size=1
    )
    kept = PrintArchive(printer_id=removed.id, filename="kept.3mf", file_path="archive/kept/kept.3mf", file_size=1)
    db_session.add_all([doomed_shared, doomed_own, survivor, kept])
    await db_session.flush()
    finished = PrintLogEntry(
        archive_id=doomed_own.id, printer_id=removed.id, status="completed", print_name="Own print"
    )
    keeps_archive = PrintLogEntry(archive_id=kept.id, printer_id=other.id, status="completed", print_name="Elsewhere")
    if shared_reference == "run-media":
        db_session.add(
            PrintLogEntry(
                archive_id=survivor.id,
                printer_id=other.id,
                status="completed",
                print_name="Surviving print",
                thumbnail_path="archive/shared/frame.jpg",
            )
        )
    db_session.add_all([finished, keeps_archive])
    await db_session.commit()

    response = await async_client.delete(f"/api/v1/printers/{removed.id}")
    assert response.status_code == 200
    assert response.json()["archives_deleted"] is True

    assert not own_folder.exists(), "the deleted archive's folder must be gone"
    assert shared_folder.exists(), "a folder still used by another archive row must stay"
    assert kept_folder.exists(), "an archive kept on another printer must keep its files"

    await db_session.refresh(finished)
    assert finished.archive_id is None, "a finished run is kept but detached from the deleted archive"
    assert finished.printer_id == removed.id
    await db_session.refresh(kept)
    assert kept.printer_id is None


async def test_delete_printer_logs_but_survives_a_failing_folder_removal(
    async_client, db_session, printer_factory, monkeypatch, tmp_path, caplog
):
    import logging

    from backend.app.services import printer_deletion

    monkeypatch.setattr(settings, "base_dir", tmp_path)
    monkeypatch.setattr(settings, "archive_dir", tmp_path / "archive")
    folder = _archive_folder(tmp_path, "own", "own.3mf")

    def failing_rmtree(*_args, **_kwargs):
        raise OSError("disk is busy")

    monkeypatch.setattr(printer_deletion.shutil, "rmtree", failing_rmtree)
    caplog.set_level(logging.WARNING, logger="backend.app.services.printer_deletion")

    printer = await printer_factory()
    db_session.add(
        PrintArchive(printer_id=printer.id, filename="own.3mf", file_path="archive/own/own.3mf", file_size=1)
    )
    await db_session.commit()

    response = await async_client.delete(f"/api/v1/printers/{printer.id}")
    assert response.status_code == 200
    assert folder.exists()
    assert "Could not remove archive directory" in caplog.text
