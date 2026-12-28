"""Store an explicit beta upload without passing it to the 3MF importers."""

import asyncio
import hashlib
from pathlib import Path

from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.library import LibraryFile
from backend.app.schemas.library import FileUploadResponse
from backend.app.services.printer_providers.beta import enabled_beta_providers
from backend.app.services.printer_providers.monitor import printer_preview_monitor
from backend.app.utils.archive_budget import ArchiveBudgetError, read_upload_limited
from backend.app.utils.bgcode import BgcodeError, inspect_bgcode
from backend.app.utils.library_files import MAX_RAW_GCODE_BYTES, RawGcodeError, inspect_raw_gcode


async def require_beta_gcode_upload(db: AsyncSession, extension: str) -> None:
    providers = await enabled_beta_providers(db)
    if extension == ".bgcode" and "prusalink" not in providers:
        raise HTTPException(403, "Binary G-code storage requires the active PrusaLink beta.")
    if not providers:
        raise HTTPException(403, "Raw G-code upload requires the active printer beta.")
    if extension not in {".gcode", ".bgcode"}:
        raise HTTPException(400, "Use a .gcode or .bgcode file for the G-code beta upload.")


async def store_beta_gcode(
    db: AsyncSession,
    upload: UploadFile,
    filename: str,
    destination: Path,
    folder_id: int | None,
    owner_id: int,
    stored_path: str,
) -> FileUploadResponse:
    extension = Path(filename).suffix.lower()
    file_type = extension.removeprefix(".")
    await db.rollback()
    try:
        content = await read_upload_limited(upload, max_bytes=MAX_RAW_GCODE_BYTES)
        if extension == ".bgcode":
            metadata = {"bgcode": await asyncio.to_thread(inspect_bgcode, content)}
        else:
            metadata = {"raw_gcode": await asyncio.to_thread(inspect_raw_gcode, content)}
    except ArchiveBudgetError as exc:
        raise HTTPException(413, str(exc)) from exc
    except (BgcodeError, RawGcodeError) as exc:
        raise HTTPException(400, str(exc)) from exc
    file_hash = hashlib.sha256(content).hexdigest()
    async with printer_preview_monitor.activation_lock:
        await require_beta_gcode_upload(db, extension)
        duplicate_of = await db.scalar(
            select(LibraryFile.id).where(LibraryFile.file_hash == file_hash, LibraryFile.deleted_at.is_(None)).limit(1)
        )
        library_file = LibraryFile(
            folder_id=folder_id,
            is_external=False,
            filename=filename,
            file_path=stored_path,
            file_type=file_type,
            file_size=len(content),
            file_hash=file_hash,
            file_metadata=metadata,
            created_by_id=owner_id,
        )
        payload = destination.open("xb")
        try:
            with payload:
                payload.write(content)
        except OSError:
            destination.unlink(missing_ok=True)
            raise
        try:
            db.add(library_file)
            await db.commit()
        except Exception:
            destination.unlink(missing_ok=True)
            await db.rollback()
            raise
        await db.refresh(library_file)
    return FileUploadResponse(
        id=library_file.id,
        filename=filename,
        file_type=file_type,
        file_size=len(content),
        thumbnail_path=None,
        duplicate_of=duplicate_of,
        metadata=metadata,
    )
