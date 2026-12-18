"""Recognize an existing slice resent in a newly assembled 3MF."""

import asyncio
import hashlib
import re
import zipfile
from datetime import datetime
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.models.archive import PrintArchive
from backend.app.utils.archive_budget import MAX_UPLOAD_BYTES, MIB, validate_zip_archive

_PLATE_GCODE = re.compile(r"Metadata/plate_([1-9][0-9]*)\.gcode")


def gcode_fingerprint(path: Path) -> str | None:
    """Hash the plate names and executable contents, ignoring ZIP metadata."""
    digest = hashlib.sha256()
    try:
        if path.suffix.casefold() == ".gcode" and not zipfile.is_zipfile(path):
            if not 0 < path.stat().st_size <= MAX_UPLOAD_BYTES:
                return None
            digest.update(b"plain\0")
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(MIB), b""):
                    digest.update(chunk)
            return digest.hexdigest()

        with zipfile.ZipFile(path) as archive:
            plates = [
                member
                for member in validate_zip_archive(archive)
                if member.file_size and _PLATE_GCODE.fullmatch(member.filename)
            ]
            if not plates:
                return None
            digest.update(b"3mf\0")
            for member in sorted(plates, key=lambda entry: entry.filename):
                digest.update(f"{member.filename}\0{member.file_size}\0".encode())
                with archive.open(member) as stream:
                    for chunk in iter(lambda: stream.read(MIB), b""):
                        digest.update(chunk)
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile):
        return None
    return digest.hexdigest()


def _archive_path(base_dir: Path, relative: str) -> Path | None:
    from backend.app.utils.safe_path import PathTraversalError, safe_join_under

    if not relative:
        return None
    try:
        path = safe_join_under(base_dir, relative, http=False)
    except PathTraversalError:
        return None
    return path if path.is_file() else None


def _external_archive_filters():
    return (
        PrintArchive.deleted_at.is_(None),
        PrintArchive.project_id.is_(None),
        PrintArchive.source_library_file_id.is_(None),
        PrintArchive.created_by_id.is_(None),
        PrintArchive.created_by_identity.is_(None),
        PrintArchive.started_at.is_not(None),
        PrintArchive.extra_data["_print_data"]["status"].as_string() == "printing",
        PrintArchive.file_path != "",
    )


async def prepare_slicer_resend(
    db: AsyncSession,
    printer_id: int,
    source: Path,
    *,
    base_dir: Path,
    started_at: datetime,
    subtask_id: str | None,
    gcode_file: str | None,
) -> PrintArchive | None:
    """Reuse a completed external archive on the same printer and keep earlier runs."""
    from backend.app.core.printer_lifecycle import lock_existing_printer
    from backend.app.models.print_log import INCLUDE_OPEN_RUNS, RUN_OPEN, PrintLogEntry
    from backend.app.services.archive_timelapse import reset_for_reprint
    from backend.app.services.print_confirmation import reset_current_outcome
    from backend.app.services.threemf_identity import has_sliced_plate

    fingerprint = await asyncio.to_thread(gcode_fingerprint, source)
    if not fingerprint or not await lock_existing_printer(db, printer_id):
        return None
    open_run = (
        select(PrintLogEntry.id)
        .where(PrintLogEntry.archive_id == PrintArchive.id, PrintLogEntry.status == RUN_OPEN)
        .execution_options(**{INCLUDE_OPEN_RUNS: True})
        .exists()
    )
    archives = await db.scalars(
        select(PrintArchive)
        .where(
            *_external_archive_filters(),
            PrintArchive.printer_id == printer_id,
            PrintArchive.slicer_gcode_hash == fingerprint,
            PrintArchive.status != "printing",
            ~open_run,
        )
        .order_by(PrintArchive.id.desc())
        .with_for_update()
        .execution_options(**{INCLUDE_OPEN_RUNS: True})
    )
    for archive in archives:
        path = _archive_path(base_dir, archive.file_path)
        if path is None or await asyncio.to_thread(gcode_fingerprint, path) != fingerprint:
            continue
        plate = re.search(r"plate_([1-9][0-9]*)\.gcode", gcode_file or "")
        if plate:
            plate_id = int(plate[1])
            if await asyncio.to_thread(has_sliced_plate, source, plate_id):
                archive.plate_id = plate_id
        reset_current_outcome(archive)
        await reset_for_reprint(archive, archive.plate_id, base_dir=base_dir)
        archive.status = "printing"
        archive.started_at = started_at
        archive.subtask_id = subtask_id
        archive.energy_start_kwh = archive.energy_start_plug_id = None
        return archive
    return None


async def backfill_slicer_fingerprints(
    session_factory: async_sessionmaker[AsyncSession], base_dir: Path, batch_size: int = 50
) -> None:
    """Index legacy files in bounded batches without holding transactions during reads."""

    after = 0
    while True:
        async with session_factory() as db:
            rows = (
                await db.execute(
                    select(PrintArchive.id, PrintArchive.file_path, PrintArchive.content_hash)
                    .where(
                        *_external_archive_filters(),
                        PrintArchive.printer_id.is_not(None),
                        PrintArchive.slicer_gcode_hash.is_(None),
                        PrintArchive.id > after,
                    )
                    .order_by(PrintArchive.id)
                    .limit(batch_size)
                )
            ).all()
        if not rows:
            return

        reads = []
        for archive_id, relative_path, content_hash in rows:
            path = _archive_path(base_dir, relative_path)
            fingerprint = await asyncio.to_thread(gcode_fingerprint, path) if path is not None else None
            reads.append((archive_id, relative_path, content_hash, fingerprint or ""))
        async with session_factory() as db:
            for archive_id, relative_path, content_hash, fingerprint in reads:
                await db.execute(
                    update(PrintArchive)
                    .where(
                        PrintArchive.id == archive_id,
                        PrintArchive.file_path == relative_path,
                        PrintArchive.content_hash.is_not_distinct_from(content_hash),
                        PrintArchive.slicer_gcode_hash.is_(None),
                        *_external_archive_filters(),
                    )
                    .values(slicer_gcode_hash=fingerprint)
                )
            await db.commit()
        after = rows[-1][0]


async def announce_archive_start(archive, printer_name, joined, websocket, relay) -> None:
    announce = websocket.send_archive_updated if joined else websocket.send_archive_created
    await announce(
        {
            "id": archive.id,
            "printer_id": archive.printer_id,
            "filename": archive.filename,
            "print_name": archive.print_name,
            "status": archive.status,
        }
    )
    if not joined:
        try:
            await relay.on_archive_created(
                archive_id=archive.id, print_name=archive.print_name, printer_name=printer_name, status=archive.status
            )
        except Exception:
            pass  # The print start remains valid without the MQTT relay.


def start_archive_indexing(spawn, session_factory, base_dir: Path) -> None:
    from backend.app.services.archive_plate_estimates import fill_archive_plate_estimates

    spawn(fill_archive_plate_estimates(session_factory, base_dir), name="archive-plate-estimates")
    spawn(backfill_slicer_fingerprints(session_factory, base_dir), name="archive-slicer-fingerprints")
