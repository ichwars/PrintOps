"""Synchronous filesystem operations used by full backups and restores."""

import asyncio
import errno
import json
import logging
import os
import shutil
import sqlite3
import stat
import tempfile
import zipfile
from collections.abc import Coroutine
from contextlib import asynccontextmanager, closing
from pathlib import Path
from typing import Any, BinaryIO, TypeVar

from anyio import CancelScope
from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

from backend.app.core.config import settings
from backend.app.core.spool_k_profile_migration import validate_restore_contexts
from backend.app.services.local_backup import stage_document_evidence
from backend.app.utils.safe_path import safe_join_under

logger = logging.getLogger(__name__)
_operation_lock = asyncio.Lock()
T = TypeVar("T")

# Recorded in the root of a ZIP whose data directories could not be copied completely.
INCOMPLETE_BACKUP_MANIFEST = "backup-incomplete.json"
# A full target disk is not a gap in the source data: the backup must abort.
_TARGET_EXHAUSTED_ERRNOS = {errno.ENOSPC, errno.EDQUOT}


def _relative_backup_path(label: str, source: Path, path: Path) -> str:
    """Name a copied path as ``label/relative/path`` for the incomplete manifest."""
    try:
        relative = path.relative_to(source).as_posix()
    except ValueError:
        return label
    return label if relative == "." else f"{label}/{relative}"


def _abort_if_target_exhausted(directory: Path) -> None:
    """Raise when the destination cannot take a new directory (full disk or quota).

    ``shutil.Error`` keeps only a message string for a failed ``mkdir`` inside the
    copied tree, so probing the destination keeps ENOSPC/EDQUOT from becoming a gap.
    """
    try:
        directory.mkdir()
    except FileNotFoundError:
        return
    except OSError as error:
        if error.errno in _TARGET_EXHAUSTED_ERRNOS:
            raise
    else:
        directory.rmdir()


def _recording_copy(gaps: list[tuple[Path, OSError]]):
    """Copy function that remembers failed files instead of aborting the tree copy."""

    def copy_file(src: str, dst: str) -> None:
        try:
            shutil.copy2(src, dst)
        except OSError as error:
            # copytree would otherwise collect this into a shutil.Error without the
            # errno, and a full target disk has to abort instead of becoming a gap.
            gaps.append((Path(src), error))

    return copy_file


@asynccontextmanager
async def full_backup_operation():
    # Requests already authorized against the old database must not wait behind a restore.
    if _operation_lock.locked():
        raise HTTPException(409, "A full backup or restore is already in progress")
    async with _operation_lock:
        yield


async def finish_restore_on_cancel(operation: Coroutine[Any, Any, T]) -> T:
    """Keep staged files and the operation lock alive until restore reaches a result."""
    task = asyncio.create_task(operation)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        with CancelScope(shield=True):
            while not task.done():
                try:
                    await asyncio.wait({task})
                except asyncio.CancelledError:
                    continue
        if not task.cancelled() and (error := task.exception()) is not None:
            logger.error("Restore ended with an error after the request was cancelled", exc_info=error)
        raise


@asynccontextmanager
async def temporary_backup_directory():
    temp = await run_in_threadpool(tempfile.TemporaryDirectory)
    try:
        yield Path(temp.name)
    finally:
        await run_in_threadpool(temp.cleanup)


def backup_directories() -> list[tuple[str, Path]]:
    return [
        ("archive", settings.archive_dir),
        ("virtual_printer", settings.base_dir / "virtual_printer"),
        ("plate_calibration", settings.plate_calibration_dir),
        ("icons", settings.base_dir / "icons"),
        ("projects", settings.base_dir / "projects"),
        ("incoming_documents", settings.base_dir / "incoming-documents"),
    ]


def replace_restore_key(destination: Path, data: bytes) -> None:
    """Install a complete key at its final path with owner-only permissions."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f"{destination.name}.restore-tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def copy_sqlite(source: Path, target: Path) -> None:
    with (
        closing(sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)) as source_db,
        closing(sqlite3.connect(target)) as target_db,
    ):
        source_db.backup(target_db)


def validate_sqlite_restore_contexts(path: Path) -> None:
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as source:
        validate_restore_contexts(source)


def write_backup_zip(
    staging: Path,
    data_dir: Path,
    directories: list[tuple[str, Path]],
    output_dir: Path | None,
    filename: str,
) -> tuple[Path, list[str]]:
    """Write a backup ZIP and return it with the paths that could not be copied.

    An unreadable file leaves a gap instead of making every backup impossible.
    The ZIP then carries ``backup-incomplete.json`` so that it cannot be mistaken
    for a complete backup; automatic restores reject marked archives.
    """
    missing: list[str] = []
    for name, source in directories:
        if source.is_dir():
            gaps: list[tuple[Path, OSError]] = []
            try:
                shutil.copytree(
                    source,
                    safe_join_under(staging, name),
                    copy_function=_recording_copy(gaps),
                )
            except (shutil.Error, PermissionError) as error:
                logger.warning("Could not fully copy %s: %s", name, error)
                if isinstance(error, shutil.Error):
                    entries = [(Path(entry[0]), Path(entry[1])) for entry in error.args[0]]
                else:
                    entries = [(source, safe_join_under(staging, name))]
                for source_path, target_path in entries:
                    # A folder that vanished while copying (e.g. a cleaned-up
                    # archive) is not a gap.
                    if not os.path.lexists(source_path):
                        continue
                    _abort_if_target_exhausted(target_path)
                    missing.append(_relative_backup_path(name, source, source_path))
            for path, error in gaps:
                if error.errno in _TARGET_EXHAUSTED_ERRNOS:
                    raise error
                # A file that vanished between listing and copying is not a gap.
                if not isinstance(error, FileNotFoundError):
                    missing.append(_relative_backup_path(name, source, path))

    # The encryption key is required to restore encrypted settings on a
    # different host. A failed copy must abort the backup.
    mfa_key = data_dir / ".mfa_encryption_key"
    if mfa_key.is_file():
        shutil.copy2(mfa_key, staging / ".mfa_encryption_key")
    stage_document_evidence(staging, data_dir)

    missing = list(dict.fromkeys(missing))
    if missing:
        logger.warning(
            "Backup is incomplete, %d path(s) could not be copied: %s",
            len(missing),
            ", ".join(missing[:20]),
        )
        (staging / INCOMPLETE_BACKUP_MANIFEST).write_text(
            json.dumps({"schema_version": 1, "incomplete": True, "missing_paths": missing}, indent=2),
            encoding="utf-8",
        )

    fd, temp_name = tempfile.mkstemp(suffix=".zip", dir=output_dir)
    os.close(fd)
    zip_path = Path(temp_name)
    try:
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as backup:
            for path in staging.rglob("*"):
                if path.is_file() or path.is_dir():
                    backup.write(path, path.relative_to(staging))
        if output_dir is not None:
            if missing:
                filename = filename.replace("printops-backup-", "printops-backup-incomplete-", 1)
            target = safe_join_under(output_dir, filename)
            zip_path.replace(target)
            return target, missing
        return zip_path, missing
    except BaseException:
        zip_path.unlink(missing_ok=True)
        raise


def extract_backup_zip(source: BinaryIO, staging: Path) -> None:
    """Extract a full-backup ZIP into *staging* without following symlinks.

    Security-critical (CWE-59): CPython's ``zipfile`` materializes Unix
    symlink entries on POSIX, so a naive ``extractall`` after a name-only
    pre-check is a TOCTOU — a symlink entry (e.g. ``plugins ->
    /etc/cron.d``) followed by a regular entry written *through* it escapes
    the staging directory. The guard below therefore:

    1. rejects every entry whose ``external_attr`` mode is neither a
       regular file nor a directory (symlinks, hardlinks, devices, FIFOs)
       before anything is written;
    2. extracts member-by-member, re-validating each entry with
       ``safe_join_under`` immediately before it lands, so no entry can
       be written through anything created by an earlier entry.
    """
    source.seek(0)
    try:
        with zipfile.ZipFile(source) as backup:
            if INCOMPLETE_BACKUP_MANIFEST in backup.namelist():
                raise HTTPException(400, "This backup is incomplete. Select a complete backup to restore.")
            for info in backup.infolist():
                mode = info.external_attr >> 16
                # ``writestr``-produced entries (and Windows-made ZIPs) carry
                # permission bits but no file-type bits; for zipfile those are
                # plain regular files, so only reject when type bits are set
                # and are neither REG nor DIR.
                if mode and stat.S_IFMT(mode) and not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                    raise HTTPException(
                        400,
                        f"Invalid backup: non-regular entry in ZIP: {info.filename!r}",
                    )
            for info in backup.infolist():
                try:
                    safe_join_under(staging, info.filename, http=False)
                except ValueError as error:
                    raise HTTPException(400, f"Invalid backup: unsafe path in ZIP: {info.filename!r}") from error
                backup.extract(info, staging)
    except zipfile.BadZipFile as error:
        raise HTTPException(400, "Invalid backup file: not a valid ZIP") from error


def restore_directories(staging: Path, directories: list[tuple[str, Path]]) -> list[str]:
    skipped = []
    for name, target in directories:
        source = safe_join_under(staging, name)
        if not source.exists():
            continue
        try:
            if target.exists():
                for item in target.iterdir():
                    try:
                        if item.is_dir() and not item.is_symlink():
                            shutil.rmtree(item)
                        else:
                            item.unlink()
                    except OSError as error:
                        logger.warning("Could not delete %s: %s", item, error)
            else:
                target.mkdir(parents=True, exist_ok=True)

            for item in source.iterdir():
                destination = safe_join_under(target, item.name, http=False)
                if item.is_dir():
                    shutil.copytree(item, destination)
                else:
                    shutil.copy2(item, destination)
        except (OSError, ValueError) as error:
            logger.warning("Could not restore %s directory: %s", name, error)
            skipped.append(name)
    return skipped
