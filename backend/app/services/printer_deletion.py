"""Delete a printer identity and remove its runtime state afterwards."""

import asyncio
import logging
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from functools import wraps
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.printer import PrinterIdentity


async def forget_deleted_printer(printer_id: int) -> None:
    from backend.app import main
    from backend.app.api.routes import camera, printers
    from backend.app.services import bambu_ftp, kprofile_drift, layer_timelapse, usage_tracker
    from backend.app.services.automatic_drying_state import clear_pending
    from backend.app.services.obico_detection import obico_detection_service
    from backend.app.services.plate_detection import remove_printer_references
    from backend.app.services.print_scheduler import scheduler

    for state in (
        main._active_prints,
        main._expected_prints,
        main._expected_print_creators,
        main._expected_print_registered_at,
        main._print_ams_mappings,
        main._print_plate_ids,
    ):
        for key in [key for key in state if key[0] == printer_id]:
            state.pop(key)

    offline_notice = main._printer_offline_notify_tasks.pop(printer_id, None)
    if offline_notice is not None:
        offline_notice.cancel()
    photo_producer = main._stage22_finish_in_flight.pop(printer_id, None)
    if photo_producer is not None:
        photo_producer.set()

    for state in (
        main._stage22_finish_frames,
        main._printer_reconciled_since_connect,
        main._last_progress_milestone,
        main._first_layer_notified,
        main._notified_hms_errors,
        main._hms_print_state,
        main._hms_forget_when_gone,
        main._timelapse_baselines,
        main._bed_cool_waiters,
        main._printer_last_connected,
        main._unknown_tag_last_broadcast,
        main._last_status_broadcast,
        main._persisted_firmware_versions,
    ):
        state.pop(printer_id, None)
    main._user_stopped_printers.discard(printer_id)
    main._printer_offline_published.discard(printer_id)
    main._nozzle_count_updated.discard(printer_id)
    for key in [key for key in main._ams_alarm_cooldown if key.partition(":")[0] == str(printer_id)]:
        main._ams_alarm_cooldown.pop(key)

    printers.printer_manager.forget_printer_runtime(printer_id)
    printers.printer_file_cache.forget_printer(printer_id)
    printers.clear_cover_cache(printer_id)
    from backend.app.services.wled import wled_manager

    wled_manager.remove_printer(printer_id)
    scheduler.forget_printer(printer_id)
    for state in (
        scheduler._upload_backoff,
        scheduler._upload_refusals,
        scheduler._upload_refusal_notified,
        scheduler._upload_refusal_kind,
        scheduler._dispatch_holds,
        scheduler._drying_in_progress,
        scheduler._drying_owned_ams,
        scheduler._keep_warm.entries,
        scheduler._keep_warm.expired,
    ):
        state.pop(printer_id, None)
    clear_pending(scheduler, printer_id)
    scheduler._ambient_humidity.forget_printer(printer_id)

    usage_tracker.forget_printer(printer_id)
    kprofile_drift.forget_printer(printer_id, deleted=True)
    layer_timelapse.cancel_session(printer_id)
    obico_detection_service.forget_printer(printer_id)
    bambu_ftp.clear_3mf_cache(printer_id)
    remove_printer_references(printer_id)
    if offline_notice is not None:
        await asyncio.gather(offline_notice, return_exceptions=True)
    await camera.forget_printer_camera(printer_id)


async def clear_late_printer_state(printer_id, sessions):
    """Slow print-start work may finish after deletion's normal cleanup."""
    from backend.app.core.printer_lifecycle import printer_exists

    try:
        async with sessions() as db:
            gone = not await printer_exists(db, printer_id)
        if gone:
            await forget_deleted_printer(printer_id)
    except Exception:
        logging.getLogger(__name__).warning(
            "Could not clear deleted printer %s after print start", printer_id, exc_info=True
        )


def clear_state_if_printer_deleted(callback):
    """Retire state a slow callback created after the printer's deletion."""

    @wraps(callback)
    async def cleanup(printer_id, data):
        from backend.app import main

        if await main._ignore_internal_printer_job(printer_id, data, "start"):
            return
        try:
            return await callback(printer_id, data)
        finally:
            await clear_late_printer_state(printer_id, main.async_session)

    return cleanup


def archive_deletion_guard_on_printer(printer_id):
    """Check active queue links unless a shared archive has a durable open run."""
    from sqlalchemy import select

    from backend.app.models.archive import PrintArchive
    from backend.app.models.print_log import RUN_OPEN, PrintLogEntry

    runs = PrintLogEntry.__table__.c
    shared_open_run = (
        select(runs.id)
        .where(runs.archive_id == PrintArchive.id, runs.printer_id != printer_id, runs.status == RUN_OPEN)
        .correlate(PrintArchive)
        .exists()
    )
    return (PrintArchive.printer_id == printer_id) & ~shared_open_run


def exclusive_archives_on_printer(printer_id):
    """Archives and queued copies with no reference to another printer."""
    from sqlalchemy import and_, select

    from backend.app.models.archive import PrintArchive
    from backend.app.models.print_log import PrintLogEntry
    from backend.app.models.print_queue import PrintQueueItem

    # Include open runs, which ORM queries omit by default.
    runs = PrintLogEntry.__table__.c
    other_run = (
        select(runs.id)
        .where(runs.archive_id == PrintArchive.id, runs.printer_id != printer_id)
        .correlate(PrintArchive)
        .exists()
    )
    other_queue = (
        select(PrintQueueItem.id)
        .where(
            PrintQueueItem.archive_id == PrintArchive.id,
            PrintQueueItem.printer_id.is_distinct_from(printer_id),
        )
        .correlate(PrintArchive)
        .exists()
    )
    return and_(PrintArchive.printer_id == printer_id, ~other_run, ~other_queue)


async def detach_printers_archives(db, printer_id):
    """Keep shared files and the currently running print on another printer."""
    from datetime import datetime, timezone

    from sqlalchemy import select

    from backend.app.models.archive import PrintArchive
    from backend.app.models.print_log import RUN_OPEN, PrintLogEntry
    from backend.app.services.print_log_run import discard_print_runs, project_latest_finished_run
    from backend.app.services.print_run_media import newest_run

    await discard_print_runs(db, PrintLogEntry.printer_id == printer_id)
    archives = await db.scalars(select(PrintArchive).where(PrintArchive.printer_id == printer_id).with_for_update())
    for archive in archives:
        if archive.status == RUN_OPEN:
            latest = await newest_run(db, archive.id)
            if latest is not None and latest.status == RUN_OPEN:
                archive.printer_id = latest.printer_id
                archive.started_at = latest.started_at
                archive.subtask_id = latest.subtask_id
                archive.plate_id = latest.plate_id
            elif await project_latest_finished_run(db, archive) is None:
                archive.status = "aborted"
                archive.completed_at = datetime.now(timezone.utc).replace(tzinfo=None)
                archive.failure_reason = "noStatusUpdate"
        if archive.printer_id == printer_id:
            archive.printer_id = None


@dataclass(frozen=True, slots=True)
class PrinterDeletion:
    """Runtime resources a caller retires after the deletion has committed."""

    serial_number: str
    plugs: tuple[tuple[int, str], ...]
    upload_dirs: dict[int, Path]


async def delete_printer_identity_rows(
    db: AsyncSession,
    printer: PrinterIdentity,
    *,
    delete_archives: bool,
    dependent_rows: Sequence[object] = (),
    guard_running_print: bool | None = None,
) -> PrinterDeletion:
    """Delete one printer identity with every row that still references it.

    The caller passes the row it already locked so each route keeps its own
    lookup scope: ``DELETE /printers/{id}`` still ignores non-Bambu providers,
    while the preview route resolves its own printer. ``dependent_rows`` are
    removed first because SQLite installations may not enforce the foreign key
    of provider-specific configuration tables.

    ``guard_running_print`` rejects with 409 while a queued print still uses
    this printer's archives. It follows ``delete_archives`` so the classic
    printer route keeps its documented behaviour; callers that drop the
    identity but keep archives pass True, because a running job cannot survive
    the disappearance of its printer either way.
    """
    from sqlalchemy import delete as sql_delete, update

    from backend.app.api.routes.virtual_printers import stage_virtual_printer_deletion
    from backend.app.core.printer_associations import (
        clear_legacy_virtual_printer_target,
        delete_notification_provider_rows,
        delete_smart_plug_rows,
        prune_printer_lists,
    )
    from backend.app.core.user_printer_scope import remove_printer_grants
    from backend.app.models.active_print_session import ActivePrintSession
    from backend.app.models.active_print_spoolman import ActivePrintSpoolman
    from backend.app.models.archive import PrintArchive
    from backend.app.models.hms_notified_fault import HmsNotifiedFault
    from backend.app.models.maintenance import MaintenanceHistory, PrinterMaintenance, PrinterMaintenancePrint
    from backend.app.models.notification import NotificationProvider
    from backend.app.models.pipeline_run import PipelineJob
    from backend.app.models.print_log import PrintLogEntry
    from backend.app.models.print_queue import PrintQueueItem, PrintQueueVariant
    from backend.app.models.slicer_pipeline import SlicerPipeline
    from backend.app.models.smart_plug import SmartPlug
    from backend.app.models.spool_assignment import SpoolAssignment
    from backend.app.models.spoolman_slot_assignment import SpoolmanSlotAssignment
    from backend.app.models.virtual_printer import VirtualPrinter
    from backend.app.services.archive import (
        _clear_archived_run_media,
        lock_archive_queue_for_deletion,
        resolve_archive_dir_for_delete,
    )

    printer_id = printer.id
    block_running_print = delete_archives if guard_running_print is None else guard_running_print
    exclusive_archives = exclusive_archives_on_printer(printer_id)
    if block_running_print and await lock_archive_queue_for_deletion(db, archive_deletion_guard_on_printer(printer_id)):
        raise HTTPException(409, "A print is using this printer's archives. Keep the archives or stop the print first.")

    for row in dependent_rows:
        await db.delete(row)

    # Remove bound providers before archives, including Telegram reaction grants.
    provider_ids = await db.scalars(
        select(NotificationProvider.id).where(NotificationProvider.printer_id == printer_id).with_for_update()
    )
    for provider_id in provider_ids.all():
        await delete_notification_provider_rows(db, provider_id)

    plugs = tuple(
        (plug_id, plug_type)
        for plug_id, plug_type in (
            await db.execute(
                select(SmartPlug.id, SmartPlug.plug_type).where(SmartPlug.printer_id == printer_id).with_for_update()
            )
        ).all()
    )
    for plug_id, _plug_type in plugs:
        await delete_smart_plug_rows(db, plug_id)

    virtual_printer_ids = await db.scalars(
        select(VirtualPrinter.id).where(VirtualPrinter.target_printer_id == printer_id).with_for_update()
    )
    upload_dirs = {vp_id: await stage_virtual_printer_deletion(db, vp_id) for vp_id in virtual_printer_ids.all()}

    # SQLite does not enforce these printer foreign keys.
    await db.execute(sql_delete(ActivePrintSession).where(ActivePrintSession.printer_id == printer_id))
    await db.execute(sql_delete(ActivePrintSpoolman).where(ActivePrintSpoolman.printer_id == printer_id))
    await db.execute(
        update(PipelineJob).where(PipelineJob.assigned_printer_id == printer_id).values(assigned_printer_id=None)
    )
    await db.execute(
        update(SlicerPipeline).where(SlicerPipeline.target_printer_id == printer_id).values(target_printer_id=None)
    )

    archive_dirs: list[Path] = []
    deleted_archive_ids: list[int] = []
    if delete_archives:
        doomed = (await db.scalars(select(PrintArchive).where(exclusive_archives))).all()
        deleted_archive_ids = [archive.id for archive in doomed]
        archive_dirs = [path for path in map(resolve_archive_dir_for_delete, doomed) if path is not None]
        for archive_id in deleted_archive_ids:
            await _clear_archived_run_media(db, archive_id)
            # Keep finished runs, but not a dangling link: SQLite enforces no FK.
            await db.execute(
                update(PrintLogEntry).where(PrintLogEntry.archive_id == archive_id).values(archive_id=None)
            )
        await db.execute(sql_delete(PrintArchive).where(PrintArchive.id.in_(deleted_archive_ids)))
    await detach_printers_archives(db, printer_id)

    await db.execute(sql_delete(SpoolAssignment).where(SpoolAssignment.printer_id == printer_id))
    await db.execute(sql_delete(HmsNotifiedFault).where(HmsNotifiedFault.printer_id == printer_id))
    # Delete slot assignments for this printer (SQLite doesn't enforce FK cascades)
    await db.execute(sql_delete(SpoolmanSlotAssignment).where(SpoolmanSlotAssignment.printer_id == printer_id))

    # SQLite does not enforce FK cascades for maintenance.
    await db.execute(sql_delete(PrinterMaintenancePrint).where(PrinterMaintenancePrint.printer_id == printer_id))
    maintenance_ids = (
        (await db.execute(select(PrinterMaintenance.id).where(PrinterMaintenance.printer_id == printer_id)))
        .scalars()
        .all()
    )
    if maintenance_ids:
        await db.execute(
            sql_delete(MaintenanceHistory).where(MaintenanceHistory.printer_maintenance_id.in_(maintenance_ids))
        )
        await db.execute(sql_delete(PrinterMaintenance).where(PrinterMaintenance.printer_id == printer_id))

    # PostgreSQL drops these through the FK cascade; SQLite installs may have the
    # pragma off, and a queue row pointing at a deleted printer can never dispatch.
    # The variants hang off the queue row with their own cascade, so they go first:
    # ``print_queue`` has no AUTOINCREMENT, a reused id would adopt stale variants.
    stale_queue_rows = select(PrintQueueItem.id).where(PrintQueueItem.printer_id == printer_id)
    await db.execute(sql_delete(PrintQueueVariant).where(PrintQueueVariant.queue_item_id.in_(stale_queue_rows)))
    await db.execute(sql_delete(PrintQueueItem).where(PrintQueueItem.printer_id == printer_id))

    # Read before the row is gone: the caller retires MQTT discovery afterwards.
    deletion = PrinterDeletion(serial_number=printer.serial_number, plugs=plugs, upload_dirs=upload_dirs)
    await remove_printer_grants(db, printer_id)
    await prune_printer_lists(db, deleting=printer_id)
    await clear_legacy_virtual_printer_target(db, deleting=printer_id)
    await db.delete(printer)
    await db.commit()
    await remove_archive_dirs(db, archive_dirs, deleted_archive_ids)
    return deletion


async def remove_archive_dirs(db: AsyncSession, dirs: Sequence[Path], deleted_archive_ids: Sequence[int]) -> None:
    """Remove archive folders after the deletion committed.

    A failing removal is logged and never fails the request. Folders that a
    surviving archive row or library file still uses are left alone.
    """
    from backend.app.core.config import settings
    from backend.app.models.archive import PrintArchive
    from backend.app.models.library import LibraryFile

    for directory in dirs:
        try:
            prefix = directory.resolve().relative_to(settings.base_dir.resolve()).as_posix() + "/"
            in_use = await db.scalar(
                select(PrintArchive.id)
                .where(
                    PrintArchive.id.not_in(deleted_archive_ids),
                    PrintArchive.file_path.startswith(prefix, autoescape=True),
                )
                .limit(1)
            )
            if in_use is None:
                in_use = await db.scalar(
                    select(LibraryFile.id).where(LibraryFile.file_path.startswith(prefix, autoescape=True)).limit(1)
                )
            if in_use is not None:
                continue
            await asyncio.to_thread(shutil.rmtree, directory)
        except Exception:
            logging.getLogger(__name__).warning("Could not remove archive directory %s", directory, exc_info=True)
