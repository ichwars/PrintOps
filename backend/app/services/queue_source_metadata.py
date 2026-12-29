"""Resolve the source plate and printer-specific reprint metadata before queueing."""

import asyncio
import hashlib
import json
import logging
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import settings
from backend.app.models.archive import PrintArchive
from backend.app.models.library import LibraryFile
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import Printer
from backend.app.utils.bgcode import BgcodeError, inspect_bgcode
from backend.app.utils.library_files import MAX_RAW_GCODE_BYTES, RawGcodeError, inspect_raw_gcode
from backend.app.utils.safe_path import PathTraversalError, safe_join_under
from backend.app.utils.threemf_tools import default_plate_number

logger = logging.getLogger(__name__)
RAW_GCODE_METADATA_KEYS = {"gcode": "raw_gcode", "bgcode": "bgcode"}


@dataclass(frozen=True, slots=True)
class VerifiedRawGcode:
    filename: str
    content: bytes
    sha256: str
    metadata: dict
    library_file_id: int | None
    archive_id: int | None = None
    file_type: str = "gcode"

    @property
    def metadata_key(self) -> str:
        return RAW_GCODE_METADATA_KEYS[self.file_type]

    @property
    def compatibility_metadata(self) -> dict:
        if self.file_type == "bgcode":
            # The container check supplies no machine/profile compatibility evidence.
            return {"declared": {}, "conflicting_fields": [], "observed_tools": []}
        return self.metadata


def _read_verified_gcode(path: Path, expected_sha256: str, file_type: str) -> tuple[bytes, dict]:
    try:
        with path.open("rb") as handle:
            content = handle.read(MAX_RAW_GCODE_BYTES + 1)
    except OSError:
        raise RawGcodeError("The raw G-code source is unavailable.") from None
    if len(content) > MAX_RAW_GCODE_BYTES or hashlib.sha256(content).hexdigest() != expected_sha256:
        raise RawGcodeError("The raw G-code source has changed since it was selected.")
    if file_type == "bgcode":
        try:
            return content, inspect_bgcode(content)
        except BgcodeError as exc:
            raise RawGcodeError(str(exc)) from exc
    return content, inspect_raw_gcode(content)


async def resolve_verified_raw_gcode(
    db: AsyncSession, item: PrintQueueItem, expected_sha256: str, *, allow_bgcode: bool = False
) -> VerifiedRawGcode:
    """Reopen only a managed raw source and validate exactly the bytes to be archived or sent."""
    archive_id = item.archive_id
    library_file_id = item.library_file_id
    if archive_id is not None:
        row = await db.scalar(
            select(PrintArchive).where(PrintArchive.id == archive_id, PrintArchive.deleted_at.is_(None))
        )
        if row is None or row.content_hash != expected_sha256:
            raise RawGcodeError("The raw G-code archive is unavailable or has a different hash.")
        file_type = Path(row.filename).suffix.lower().removeprefix(".")
        stored_metadata = row.extra_data
        library_file_id = row.source_library_file_id
        archive_root = settings.archive_dir.resolve()
    else:
        if library_file_id is None:
            raise RawGcodeError("A managed raw G-code source is required.")
        row = await db.scalar(LibraryFile.active().where(LibraryFile.id == library_file_id))
        if row is None or row.is_external or row.file_hash != expected_sha256:
            raise RawGcodeError("The managed raw G-code source is unavailable or has a different hash.")
        file_type = row.file_type
        stored_metadata = row.file_metadata
        archive_root = safe_join_under(settings.archive_dir, "library", "files", http=False)
    if file_type != "gcode" and not (allow_bgcode and file_type == "bgcode"):
        raise RawGcodeError("The selected G-code source format is unavailable.")
    if RAW_GCODE_METADATA_KEYS[file_type] not in (stored_metadata or {}):
        raise RawGcodeError("The G-code source lacks its verified format metadata.")
    suffix = f".{file_type}"
    if not row.filename.lower().endswith(suffix) or Path(row.file_path).is_absolute():
        raise RawGcodeError("The raw G-code source does not have a managed path for its format.")
    try:
        path = safe_join_under(settings.base_dir, row.file_path, http=False)
    except PathTraversalError:
        raise RawGcodeError("The raw G-code source is outside managed storage.") from None
    if path.suffix.lower() != suffix or not path.is_relative_to(archive_root):
        raise RawGcodeError("The raw G-code source is outside managed storage.")
    content, metadata = await asyncio.to_thread(_read_verified_gcode, path, expected_sha256, file_type)
    return VerifiedRawGcode(row.filename, content, expected_sha256, metadata, library_file_id, archive_id, file_type)


async def resolve_queue_source_path(db: AsyncSession, item: PrintQueueItem) -> Path | None:
    """Resolve a conventional queue source for display and 3MF metadata."""
    if item.archive_id:
        result = await db.execute(select(PrintArchive).where(PrintArchive.id == item.archive_id))
        archive = result.scalar_one_or_none()
        if archive:
            return settings.base_dir / archive.file_path
    if item.library_file_id:
        result = await db.execute(LibraryFile.active().where(LibraryFile.id == item.library_file_id))
        library_file = result.scalar_one_or_none()
        if library_file:
            lib_path = Path(library_file.file_path)
            return lib_path if lib_path.is_absolute() else settings.base_dir / library_file.file_path
    return None


def effective_dispatch_plate_id(explicit_plate_id: int | None, file_path: Path) -> int:
    """Use the selected plate or the archive's original default G-code number."""
    if explicit_plate_id is not None and explicit_plate_id > 0:
        return explicit_plate_id
    try:
        with zipfile.ZipFile(file_path) as zf:
            resolved = default_plate_number(zf.namelist())
    except (OSError, zipfile.BadZipFile) as exc:
        logger.warning("Dispatch plate: cannot read %s (%s); falling back to plate 1", file_path, exc)
        return 1
    return resolved if resolved is not None else 1


def store_slicer_ams_mapping(archive, printer_id: int, mapping: list[int], plate_ids: list[int]) -> None:
    archive.extra_data = {
        **(archive.extra_data or {}),
        "slicer_ams_mapping": {"printer_id": printer_id, "mapping": mapping, "plate_ids": plate_ids},
    }


def saved_slicer_ams_mapping(archive, printer_id: int | None, plate_id: int | None = None) -> str | None:
    if archive is None or not archive.extra_data or printer_id is None:
        return None
    saved = archive.extra_data.get("slicer_ams_mapping")
    if (
        isinstance(saved, dict)
        and saved.get("printer_id") == printer_id
        and isinstance(saved.get("mapping"), list)
        and saved["mapping"]
    ):
        plates = saved.get("plate_ids")
        if plates is None or (isinstance(plates, list) and (plate_id or archive.plate_id or 1) in plates):
            return json.dumps(saved["mapping"])
    return None


def printed_plate_of_multi_plate_file(file_path: Path | None) -> int | None:
    if file_path is None or not file_path.name.lower().endswith(".3mf") or not file_path.is_file():
        return None
    try:
        with zipfile.ZipFile(file_path) as zf:
            plates = [name for name in zf.namelist() if re.fullmatch(r"Metadata/plate_[1-9]\d*\.gcode", name)]
            return default_plate_number(plates) if len(plates) > 1 else None
    except (OSError, zipfile.BadZipFile):
        return None


async def active_printer_model(db, model: str, printer_ids: set[int] | None = None) -> str | None:
    query = select(Printer.model).where(func.lower(Printer.model) == model.lower(), Printer.is_active.is_(True))
    if printer_ids is not None:
        query = query.where(Printer.id.in_(printer_ids))
    return await db.scalar(query.order_by(Printer.id).limit(1))
