import json
import zipfile
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import backend.app.models  # noqa: F401 - populate Base.metadata
import backend.app.services.print_scheduler as scheduler_module
from backend.app.core.database import Base
from backend.app.models.archive import PrintArchive
from backend.app.models.library import LibraryFile
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import Printer
from backend.app.services.archive_plate_metadata import refresh_archive_plate_metadata
from backend.app.services.bambu_state import PrinterState
from backend.app.services.print_scheduler import PrintScheduler
from backend.tests._fixtures.sqlite_schema import create_schema


@pytest.fixture
async def queue_factory(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _connection_record):
        """Exercise the PostgreSQL CASCADE behavior on the SQLite test DB."""
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    async with engine.begin() as conn:
        await conn.run_sync(create_schema)

    session_maker = async_sessionmaker(engine, expire_on_commit=False)
    case_counter = 0

    async def make_case(
        *, cleanup=True, is_external=False, thumbnail_path=None, sibling_statuses=(), trashed=False, plate_id=None
    ):
        nonlocal case_counter
        case_counter += 1

        base_dir = tmp_path / f"case-{case_counter}"
        base_dir.mkdir()
        source_path = base_dir / "library" / f"source-{case_counter}.3mf"
        source_path.parent.mkdir()
        source_path.write_bytes(b"library source")

        thumbnail_actual_path = None
        thumbnail_db_path = None
        if thumbnail_path == "relative":
            thumbnail_db_path = f"thumbs/preview-{case_counter}.png"
            thumbnail_actual_path = base_dir / thumbnail_db_path
        elif thumbnail_path == "absolute":
            thumbnail_actual_path = tmp_path / f"absolute-preview-{case_counter}.png"
            thumbnail_db_path = str(thumbnail_actual_path)
        elif thumbnail_path is not None:
            thumbnail_actual_path = Path(thumbnail_path)
            thumbnail_db_path = str(thumbnail_path)

        if thumbnail_actual_path:
            thumbnail_actual_path.parent.mkdir(parents=True, exist_ok=True)
            thumbnail_actual_path.write_bytes(b"thumbnail")

        async with session_maker() as db:
            printer = Printer(
                name=f"Printer {case_counter}",
                serial_number=f"SERIAL-{case_counter}",
                ip_address="127.0.0.1",
                access_code="access-code",
                model="X1C",
            )
            library_file = LibraryFile(
                filename=f"source-{case_counter}.3mf",
                file_path=str(source_path),
                file_type="3mf",
                file_size=source_path.stat().st_size,
                file_hash=None,
                thumbnail_path=thumbnail_db_path,
                file_metadata=None,
                is_external=is_external,
                deleted_at=datetime.now(timezone.utc) if trashed else None,
            )
            db.add_all([printer, library_file])
            await db.flush()

            item = PrintQueueItem(
                printer_id=printer.id,
                library_file_id=library_file.id,
                status="pending",
                cleanup_library_after_dispatch=cleanup,
                bed_levelling=True,
                flow_cali=False,
                vibration_cali=True,
                layer_inspect=False,
                timelapse=False,
                use_ams=True,
                nozzle_offset_cali=True,
                plate_id=plate_id,
            )
            db.add(item)
            await db.flush()

            sibling_ids = []
            for status in sibling_statuses:
                sibling = PrintQueueItem(
                    printer_id=printer.id,
                    library_file_id=library_file.id,
                    status=status,
                    cleanup_library_after_dispatch=cleanup,
                )
                db.add(sibling)
                await db.flush()
                sibling_ids.append(sibling.id)
            await db.commit()

            return SimpleNamespace(
                session_maker=session_maker,
                base_dir=base_dir,
                source_path=source_path,
                thumbnail_path=thumbnail_actual_path,
                printer_id=printer.id,
                library_file_id=library_file.id,
                queue_item_id=item.id,
                sibling_ids=sibling_ids,
                archive_path=None,
                upload=AsyncMock(return_value=True),
                start_print=MagicMock(return_value=True),
            )

    try:
        yield make_case
    finally:
        await engine.dispose()


async def _dispatch_library_item(ctx, *, archive_failure=False, unlink_side_effect=None, preheat=None):
    scheduler = PrintScheduler()

    async def archive_print(
        self,
        *,
        printer_id,
        source_file,
        original_filename,
        created_by_id=None,
        project_id=None,
        plate_id=None,
        source_library_file_id=None,
    ):
        if archive_failure:
            raise RuntimeError("archive copy failed")

        archive_rel_path = Path("archives") / f"archive-{ctx.queue_item_id}.3mf"
        ctx.archive_path = ctx.base_dir / archive_rel_path
        ctx.archive_path.parent.mkdir(parents=True, exist_ok=True)
        ctx.archive_path.write_bytes(Path(source_file).read_bytes())

        archive = PrintArchive(
            printer_id=printer_id,
            filename=original_filename,
            file_path=str(archive_rel_path),
            file_size=ctx.archive_path.stat().st_size,
            content_hash=None,
            thumbnail_path=None,
            timelapse_path=None,
            print_time_seconds=120,
            status="completed",
            project_id=project_id,
            created_by_id=created_by_id,
            plate_id=plate_id,
            source_library_file_id=source_library_file_id,
        )
        self.db.add(archive)
        await self.db.flush()
        return archive

    patches = [
        patch.object(scheduler_module.settings, "base_dir", ctx.base_dir),
        patch("backend.app.services.archive.ArchiveService.archive_print", new=archive_print),
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=True)),
        patch(
            "backend.app.services.print_scheduler.printer_manager.get_status",
            MagicMock(return_value=getattr(ctx, "status", None)),
        ),
        patch(
            "backend.app.services.print_scheduler.printer_manager.get_client",
            MagicMock(return_value=getattr(ctx, "mqtt", None)),
        ),
        patch("backend.app.services.print_scheduler.printer_manager.start_print", ctx.start_print),
        patch("backend.app.services.print_scheduler.printer_manager.set_awaiting_plate_clear", MagicMock()),
        patch(
            "backend.app.services.print_scheduler.get_ftp_retry_settings", AsyncMock(return_value=(False, 0, 0, 1.0))
        ),
        patch("backend.app.services.print_scheduler.delete_file_async", AsyncMock(return_value=True)),
        patch("backend.app.services.print_scheduler.upload_file_async", ctx.upload),
        patch("backend.app.services.print_scheduler.cache_3mf_download", MagicMock()),
        patch(
            "backend.app.services.print_scheduler.spawn_background_task",
            MagicMock(side_effect=lambda coro, **_kwargs: coro.close()),
        ),
        patch("backend.app.services.notification_service.notification_service.on_queue_job_started", AsyncMock()),
        patch("backend.app.services.notification_service.notification_service.on_queue_job_failed", AsyncMock()),
        patch("backend.app.services.mqtt_relay.mqtt_relay.on_queue_job_started", AsyncMock()),
        patch.object(scheduler, "_propagate_owner_to_printer_manager", AsyncMock()),
        patch.object(scheduler, "_power_off_if_needed", AsyncMock()),
    ]
    if unlink_side_effect:
        patches.append(patch.object(type(ctx.source_path), "unlink", unlink_side_effect))
    if preheat:
        patches.append(patch.object(scheduler, "_preheat_and_soak", preheat))

    with ExitStack() as stack:
        for patcher in patches:
            stack.enter_context(patcher)

        async with ctx.session_maker() as db:
            item = await db.get(PrintQueueItem, ctx.queue_item_id)
            await scheduler._start_print(db, item)
    return scheduler


async def _queue_snapshot(ctx):
    async with ctx.session_maker() as db:
        item = await db.get(PrintQueueItem, ctx.queue_item_id)
        library_file = await db.get(LibraryFile, ctx.library_file_id)
        archive = await db.get(PrintArchive, item.archive_id) if item.archive_id else None
        return item, library_file, archive


def _write_sliced_source(path, settings):
    with zipfile.ZipFile(path, "w") as source:
        source.writestr("Metadata/project_settings.config", json.dumps(settings))
        source.writestr("Metadata/plate_1.gcode", "G28\n")
        source.writestr(
            "Metadata/slice_info.config",
            '<config><plate><metadata key="index" value="1"/><filament id="1" type="PLA" used_g="2"/></plate></config>',
        )


async def test_h3c_mapped_nozzle_mismatch_keeps_transient_file_and_drying(queue_factory):
    ctx = await queue_factory(thumbnail_path="relative", sibling_statuses=("pending",))
    _write_sliced_source(ctx.source_path, {"nozzle_diameter": ["0.4"]})
    async with ctx.session_maker() as db:
        printer = await db.get(Printer, ctx.printer_id)
        printer.model = "H3C"
        item = await db.get(PrintQueueItem, ctx.queue_item_id)
        item.ams_mapping = "[28]"
        await db.commit()
    ctx.status = PrinterState(state="IDLE", nozzle_rack=[{"id": 0, "addr_id": 0, "diameter": 0.2}])

    with patch.object(scheduler_module, "stop_drying_before_print", AsyncMock()) as stop_drying:
        await _dispatch_library_item(ctx)

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.status == "failed"
    assert "PrintTool 1" in item.error_message
    assert library_file is not None
    assert archive is None
    assert ctx.source_path.exists() and ctx.thumbnail_path.exists()
    stop_drying.assert_not_called()
    ctx.upload.assert_not_called()
    ctx.start_print.assert_not_called()
    async with ctx.session_maker() as db:
        sibling = await db.get(PrintQueueItem, ctx.sibling_ids[0])
        assert sibling.library_file_id == ctx.library_file_id


@pytest.mark.parametrize(
    ("cached_size", "actual_size", "expected_status"),
    [("0.2", "0.4", "printing"), ("0.2", None, "printing"), ("0.4", "0.2", "failed")],
)
async def test_h3c_external_source_uses_current_nozzle_size(queue_factory, cached_size, actual_size, expected_status):
    ctx = await queue_factory(is_external=True, cleanup=False)
    settings = {"nozzle_diameter": [actual_size]} if actual_size else {}
    _write_sliced_source(ctx.source_path, settings)
    async with ctx.session_maker() as db:
        printer = await db.get(Printer, ctx.printer_id)
        printer.model = "H3C"
        item = await db.get(PrintQueueItem, ctx.queue_item_id)
        item.ams_mapping = "[28]"
        library_file = await db.get(LibraryFile, ctx.library_file_id)
        library_file.file_metadata = {"nozzle_diameter": cached_size}
        await db.commit()
    ctx.status = PrinterState(state="IDLE", nozzle_rack=[{"id": 0, "addr_id": 0, "diameter": 0.4}])

    await _dispatch_library_item(ctx)

    item, _, _ = await _queue_snapshot(ctx)
    assert item.status == expected_status
    if expected_status == "printing":
        ctx.upload.assert_awaited_once()
        ctx.start_print.assert_called_once()
    else:
        assert "PrintTool 1" in item.error_message
        ctx.upload.assert_not_called()
        ctx.start_print.assert_not_called()


async def _sibling_snapshot(ctx):
    async with ctx.session_maker() as db:
        return [await db.get(PrintQueueItem, sibling_id) for sibling_id in ctx.sibling_ids]


@pytest.mark.asyncio
async def test_cleanup_unlinks_library_file_and_removes_db_row(queue_factory):
    ctx = await queue_factory(cleanup=True)

    await _dispatch_library_item(ctx)

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.status == "printing"
    assert item.library_file_id is None
    assert item.archive_id == archive.id
    assert library_file is None
    assert not ctx.source_path.exists()
    assert ctx.upload.await_args.kwargs["respect_handshake_cooldown"] is False


@pytest.mark.asyncio
async def test_library_archive_captures_selected_plate(queue_factory):
    ctx = await queue_factory(cleanup=False, plate_id=3)

    await _dispatch_library_item(ctx)

    item, _, archive = await _queue_snapshot(ctx)
    assert item.status == "printing"
    assert archive.plate_id == 3


def test_existing_archive_plate_refreshes_all_plate_scoped_fields(tmp_path):
    source = tmp_path / "selected.3mf"
    source.write_bytes(b"3mf")
    archive = SimpleNamespace(
        plate_id=None,
        layer_height=0.2,
        bed_type="Cool Plate",
        bed_temperature=35,
    )

    with patch("backend.app.services.archive_plate_metadata.ThreeMFParser") as parser:
        parser.return_value.parse.return_value = {
            "layer_height": 0.08,
            "bed_type": "Textured PEI Plate",
            "bed_temperature": 70,
        }
        refresh_archive_plate_metadata(archive, source, 2)

    parser.assert_called_once_with(source, plate_number=2)
    assert (archive.plate_id, archive.layer_height) == (2, 0.08)
    assert (archive.bed_type, archive.bed_temperature) == ("Textured PEI Plate", 70)


@pytest.mark.asyncio
async def test_existing_archive_plate_metadata_commits_before_preheat(queue_factory):
    ctx = await queue_factory(cleanup=False, plate_id=2)
    with zipfile.ZipFile(ctx.source_path, "w") as source:
        source.writestr(
            "Metadata/project_settings.config",
            json.dumps({"textured_plate_temp_initial_layer": ["35", "70"]}),
        )
        source.writestr(
            "Metadata/slice_info.config",
            '<config><plate><metadata key="index" value="2"/><metadata key="curr_bed_type" '
            'value="Textured PEI Plate"/><filament id="2" used_g="10"/></plate></config>',
        )
        source.writestr("Metadata/plate_2.gcode", "; layer_height = 0.08\n")

    async with ctx.session_maker() as db:
        item = await db.get(PrintQueueItem, ctx.queue_item_id)
        archive = PrintArchive(
            printer_id=ctx.printer_id,
            filename=ctx.source_path.name,
            file_path=str(ctx.source_path.relative_to(ctx.base_dir)),
            file_size=ctx.source_path.stat().st_size,
            plate_id=None,
            layer_height=0.2,
            bed_type="Cool Plate",
            bed_temperature=35,
        )
        db.add(archive)
        await db.flush()
        item.library_file_id = None
        item.archive_id = archive.id
        await db.commit()

    async def assert_committed(db, _item, _printer, archive):
        assert not db.in_transaction(), "plate metadata must not hold SQLite's writer lock during preheat"
        assert (archive.plate_id, archive.layer_height) == (2, 0.08)
        assert (archive.bed_type, archive.bed_temperature) == ("Textured PEI Plate", 70)

    await _dispatch_library_item(ctx, preheat=assert_committed)


@pytest.mark.asyncio
async def test_upload_failure_surfaces_recorded_network_cause(queue_factory, caplog):
    from backend.app.services.bambu_ftp import FtpFailure, FtpFailureKind

    ctx = await queue_factory(cleanup=False)

    async def fail_upload(*args, failure, **kwargs):
        failure.failure = FtpFailure(FtpFailureKind.NETWORK, "connection reset")
        return False

    ctx.upload.side_effect = fail_upload
    scheduler = await _dispatch_library_item(ctx)

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.status == "pending"
    assert item.error_message is None
    assert item.completed_at is None
    assert item.dispatch_attempts == 0
    assert item.printer_id == ctx.printer_id
    assert ctx.printer_id in scheduler._upload_backoff
    assert "network" in caplog.text
    assert "retrying printer 1 in 300s" in caplog.text
    assert "Check that its SD card" not in caplog.text
    ctx.start_print.assert_not_called()
    assert library_file is not None
    assert archive is not None


@pytest.mark.asyncio
async def test_storage_refusal_keeps_library_job_for_retry(queue_factory):
    from backend.app.services.bambu_ftp import FtpFailure, FtpFailureKind

    ctx = await queue_factory(cleanup=False)

    async def fail_upload(*args, failure, **kwargs):
        failure.failure = FtpFailure(FtpFailureKind.STORAGE, "SD card is full")
        return False

    ctx.upload.side_effect = fail_upload
    scheduler = await _dispatch_library_item(ctx)

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.status == "pending"
    assert item.completed_at is None
    assert item.error_message is None
    assert item.dispatch_attempts == 0
    assert ctx.printer_id in scheduler._upload_backoff
    ctx.start_print.assert_not_called()
    assert library_file is not None
    assert archive is not None


@pytest.mark.asyncio
async def test_external_library_file_skips_cleanup(queue_factory):
    ctx = await queue_factory(cleanup=True, is_external=True)

    await _dispatch_library_item(ctx)

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.status == "printing"
    assert item.library_file_id == ctx.library_file_id
    assert item.archive_id == archive.id
    assert library_file is not None
    assert ctx.source_path.exists()


@pytest.mark.asyncio
async def test_archive_creation_failure_skips_cleanup_and_dispatch(queue_factory):
    ctx = await queue_factory(cleanup=True, thumbnail_path="relative")

    await _dispatch_library_item(ctx, archive_failure=True)

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.status == "failed"
    assert item.error_message == "Failed to create archive from library file"
    assert item.archive_id is None
    assert archive is None
    assert library_file is not None
    assert ctx.source_path.exists()
    assert ctx.thumbnail_path.exists()
    ctx.upload.assert_not_awaited()
    ctx.start_print.assert_not_called()


@pytest.mark.asyncio
async def test_dispatch_holds_when_library_file_is_in_trash(queue_factory):
    ctx = await queue_factory(cleanup=False, trashed=True)

    await _dispatch_library_item(ctx)

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.status == "pending"
    assert item.completed_at is None
    assert item.error_message is None
    assert item.waiting_reason is not None
    assert "library trash" in item.waiting_reason
    assert "restore" in item.waiting_reason
    assert library_file is not None
    assert archive is None
    ctx.upload.assert_not_awaited()
    ctx.start_print.assert_not_called()


@pytest.mark.parametrize("thumbnail_path", ["absolute", "relative"])
@pytest.mark.asyncio
async def test_cleanup_resolves_absolute_and_relative_thumbnail_paths(queue_factory, thumbnail_path):
    ctx = await queue_factory(cleanup=True, thumbnail_path=thumbnail_path)

    await _dispatch_library_item(ctx)

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.status == "printing"
    assert item.archive_id == archive.id
    assert library_file is None
    assert not ctx.source_path.exists()
    assert not ctx.thumbnail_path.exists()


@pytest.mark.asyncio
async def test_archive_copy_survives_library_cleanup(queue_factory):
    ctx = await queue_factory(cleanup=True)

    await _dispatch_library_item(ctx)

    assert not ctx.source_path.exists()
    assert ctx.archive_path.exists()
    assert ctx.archive_path.read_bytes() == b"library source"
    uploaded_path = ctx.upload.await_args.args[2]
    assert uploaded_path == ctx.archive_path


@pytest.mark.asyncio
async def test_cleanup_repoints_pending_and_skipped_siblings_at_archive(queue_factory):
    """The first transient dispatch must leave every runnable copy with a durable source."""
    ctx = await queue_factory(cleanup=True, sibling_statuses=("pending", "skipped"))

    await _dispatch_library_item(ctx)

    _, library_file, archive = await _queue_snapshot(ctx)
    assert library_file is None
    for sibling in await _sibling_snapshot(ctx):
        assert sibling.archive_id == archive.id
        assert sibling.library_file_id is None
        assert sibling.cleanup_library_after_dispatch is False


@pytest.mark.parametrize("status", ["completed", "failed", "cancelled", "aborted"])
@pytest.mark.asyncio
async def test_cleanup_preserves_terminal_sibling_history(queue_factory, status):
    """Finished batch rows must survive the library delete with their outcome unchanged."""
    ctx = await queue_factory(cleanup=True, sibling_statuses=(status,))

    await _dispatch_library_item(ctx)

    (sibling,) = await _sibling_snapshot(ctx)
    assert sibling is not None
    assert sibling.status == status
    assert sibling.archive_id is None
    assert sibling.library_file_id is None


@pytest.mark.asyncio
async def test_oserror_during_unlink_logs_orphan_path_and_does_not_crash_dispatch(queue_factory, caplog):
    ctx = await queue_factory(cleanup=True, thumbnail_path="relative")
    original_unlink = type(ctx.source_path).unlink

    def unlink_with_source_failure(path, *args, **kwargs):
        if Path(path) == ctx.source_path:
            raise OSError("permission denied")
        return original_unlink(path, *args, **kwargs)

    with caplog.at_level("WARNING", logger="backend.app.services.print_scheduler"):
        await _dispatch_library_item(ctx, unlink_side_effect=unlink_with_source_failure)

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.status == "printing"
    assert item.archive_id == archive.id
    assert item.library_file_id is None
    assert library_file is None
    assert ctx.source_path.exists()
    assert not ctx.thumbnail_path.exists()
    assert ctx.archive_path.exists()
    assert "TRANSIENT_LIBRARY_FILE_ORPHAN" in caplog.text
    assert json.dumps(str(ctx.source_path))[1:-1] in caplog.text
    assert "permission denied" in caplog.text
