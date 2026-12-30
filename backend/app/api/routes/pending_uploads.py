"""API routes for pending uploads (virtual printer queue mode)."""

import re
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import false, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import OwnershipAccess, RequirePermissionIfAuthEnabled, require_ownership_permission
from backend.app.core.database import DB_SESSION
from backend.app.core.permissions import Permission
from backend.app.core.row_visibility import RowVisibility, resolve_row_visibility
from backend.app.models.pending_upload import PendingUpload
from backend.app.models.project import Project
from backend.app.models.user import User
from backend.app.services.archive import ArchiveService, resolve_display_stem

router = APIRouter(prefix="/pending-uploads", tags=["pending-uploads"])
_READ = Depends(
    require_ownership_permission(Permission.QUEUE_READ_ALL, Permission.QUEUE_READ_OWN, include_api_key=True)
)


def _remove_pending_file(file_path: Path) -> None:
    file_path.unlink(missing_ok=True)
    directory = file_path.parent
    if re.fullmatch(r"personal-[0-9a-f]{32}", directory.name) and directory.parent.parent.name == "uploads":
        directory.rmdir()


class ArchiveRequest(BaseModel):
    """Request to archive a pending upload."""

    tags: str | None = None
    notes: str | None = None
    project_id: int | None = None


class PendingUploadResponse(BaseModel):
    """Response model for pending upload."""

    id: int
    filename: str
    display_name: str  # Resolved name that mirrors the eventual archive's print_name (#1152 follow-up)
    file_size: int
    source_ip: str | None
    created_by_id: int | None
    status: str
    tags: str | None
    notes: str | None
    project_id: int | None
    uploaded_at: datetime

    class Config:
        from_attributes = True


def _resolve_display_name(pending: PendingUpload, prefer_filename: bool) -> str:
    """Compute the name the review card should show, matching what archive_print
    will eventually write to ``PrintArchive.print_name`` so the user sees the
    same name in both places (#1152 follow-up).

    Mirrors ``ArchiveService.archive_print``:
      - ``prefer_filename=True`` → stripped filename stem.
      - ``prefer_filename=False`` → ``metadata_print_name`` if set, else stem.
    """
    stem = resolve_display_stem(pending.filename)
    if prefer_filename:
        return stem
    return (pending.metadata_print_name or "").strip() or stem


async def _augment_with_display_name(
    db: AsyncSession,
    pendings: list[PendingUpload],
) -> list[PendingUploadResponse]:
    """Build response objects with display_name resolved against the toggle.

    Reads the ``virtual_printer_archive_name_source`` setting once per request
    rather than per row.
    """
    from backend.app.api.routes.settings import get_setting

    prefer_filename = (await get_setting(db, "virtual_printer_archive_name_source")) == "filename"
    return [
        PendingUploadResponse(
            id=p.id,
            filename=p.filename,
            display_name=_resolve_display_name(p, prefer_filename),
            file_size=p.file_size,
            source_ip=p.source_ip,
            created_by_id=p.created_by_id,
            status=p.status,
            tags=p.tags,
            notes=p.notes,
            project_id=p.project_id,
            uploaded_at=p.uploaded_at,
        )
        for p in pendings
    ]


def _visible_to(query, visibility: RowVisibility):
    """Limit pending uploads to the caller's own rows or a reviewer's full queue."""
    if visibility.api_key is not None and visibility.user is None:
        return query.where(false())
    if visibility.has_permission(Permission.QUEUE_READ_ALL):
        return query
    if visibility.has_permission(Permission.QUEUE_CREATE) and visibility.has_permission(Permission.LIBRARY_UPLOAD):
        return query
    return query.where(
        *visibility.criteria(
            PendingUpload.created_by_id,
            Permission.QUEUE_READ_ALL,
            Permission.QUEUE_READ_OWN,
        )
    )


@router.get("/", response_model=list[PendingUploadResponse])
async def list_pending_uploads(
    db: AsyncSession = DB_SESSION,
    access: OwnershipAccess = _READ,
):
    """List pending uploads visible to the caller."""
    visibility = await resolve_row_visibility(db, access.user, access.api_key)
    result = await db.execute(
        _visible_to(select(PendingUpload).where(PendingUpload.status == "pending"), visibility).order_by(
            PendingUpload.uploaded_at.desc()
        )
    )

    return await _augment_with_display_name(db, list(result.scalars().all()))


@router.get("/count")
async def get_pending_count(
    db: AsyncSession = DB_SESSION,
    access: OwnershipAccess = _READ,
):
    """Get count of pending uploads visible to the caller."""
    visibility = await resolve_row_visibility(db, access.user, access.api_key)
    result = await db.execute(_visible_to(select(PendingUpload).where(PendingUpload.status == "pending"), visibility))
    count = len(result.scalars().all())

    return {"count": count}


# Note: Bulk operations must be defined BEFORE parameterized routes
# to prevent FastAPI from matching /archive-all as /{upload_id}


@router.post("/archive-all")
async def archive_all_pending(
    db: AsyncSession = DB_SESSION,
    queue_authority: User | None = RequirePermissionIfAuthEnabled(Permission.QUEUE_UPDATE_ALL),
    archive_authority: User | None = RequirePermissionIfAuthEnabled(Permission.ARCHIVES_CREATE),
):
    """Archive all pending uploads."""
    from backend.app.api.routes.settings import get_setting

    result = await db.execute(select(PendingUpload).where(PendingUpload.status == "pending"))
    pending_uploads = result.scalars().all()

    archived = 0
    failed = 0

    service = ArchiveService(db)
    prefer_filename = (await get_setting(db, "virtual_printer_archive_name_source")) == "filename"

    for pending in pending_uploads:
        file_path = Path(pending.file_path)
        if not file_path.exists():
            pending.status = "discarded"
            failed += 1
            continue

        try:
            archive = await service.archive_print(
                printer_id=None,
                source_file=file_path,
                print_data={
                    "status": "archived",
                    "source": "virtual_printer",
                    "source_ip": pending.source_ip,
                },
                created_by_id=pending.created_by_id,
                prefer_filename_for_name=prefer_filename,
            )

            if archive:
                pending.status = "archived"
                pending.archived_id = archive.id
                pending.archived_at = datetime.now(timezone.utc)
                archived += 1

                # Clean up temp file
                try:
                    _remove_pending_file(file_path)
                except OSError:
                    pass  # Best-effort temp file cleanup after archiving
            else:
                failed += 1
        except Exception:  # Mixed async DB + archive operations
            failed += 1

    await db.commit()

    return {
        "archived": archived,
        "failed": failed,
    }


@router.delete("/discard-all")
async def discard_all_pending(
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.QUEUE_DELETE_ALL),
    access: OwnershipAccess = _READ,
):
    """Discard all pending uploads visible to the caller."""
    visibility = await resolve_row_visibility(db, access.user, access.api_key)
    result = await db.execute(_visible_to(select(PendingUpload).where(PendingUpload.status == "pending"), visibility))
    pending_uploads = result.scalars().all()

    discarded = 0

    for pending in pending_uploads:
        # Delete file from disk
        try:
            file_path = Path(pending.file_path)
            _remove_pending_file(file_path)
        except OSError:
            pass  # Best-effort file deletion; record is still marked discarded

        pending.status = "discarded"
        discarded += 1

    await db.commit()

    return {"discarded": discarded}


@router.get("/{upload_id}", response_model=PendingUploadResponse)
async def get_pending_upload(
    upload_id: int,
    db: AsyncSession = DB_SESSION,
    access: OwnershipAccess = _READ,
):
    """Get a specific pending upload visible to the caller."""
    visibility = await resolve_row_visibility(db, access.user, access.api_key)
    result = await db.execute(_visible_to(select(PendingUpload).where(PendingUpload.id == upload_id), visibility))
    pending = result.scalar_one_or_none()

    if not pending:
        raise HTTPException(status_code=404, detail="Upload not found")

    return (await _augment_with_display_name(db, [pending]))[0]


@router.post("/{upload_id}/archive")
async def archive_pending_upload(
    upload_id: int,
    request: ArchiveRequest | None = None,
    db: AsyncSession = DB_SESSION,
    queue_authority: User | None = RequirePermissionIfAuthEnabled(Permission.QUEUE_UPDATE_ALL),
    archive_authority: User | None = RequirePermissionIfAuthEnabled(Permission.ARCHIVES_CREATE),
):
    """Archive a pending upload."""
    result = await db.execute(select(PendingUpload).where(PendingUpload.id == upload_id))
    pending = result.scalar_one_or_none()

    if not pending:
        raise HTTPException(status_code=404, detail="Upload not found")
    if pending.status != "pending":
        raise HTTPException(status_code=400, detail="Upload already processed")

    # Check file exists
    file_path = Path(pending.file_path)
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Upload file not found on disk")

    project_id = (request.project_id or None) if request else None
    if project_id is not None and await db.get(Project, project_id) is None:
        raise HTTPException(status_code=400, detail="Project not found")

    # Archive the file
    from backend.app.api.routes.settings import get_setting

    prefer_filename = (await get_setting(db, "virtual_printer_archive_name_source")) == "filename"
    service = ArchiveService(db)
    archive = await service.archive_print(
        printer_id=None,
        source_file=file_path,
        print_data={
            "status": "archived",
            "source": "virtual_printer",
            "source_ip": pending.source_ip,
        },
        created_by_id=pending.created_by_id,
        project_id=project_id,
        prefer_filename_for_name=prefer_filename,
    )

    if not archive:
        raise HTTPException(status_code=500, detail="Failed to archive file")

    # Apply tags and notes from request
    if request:
        if request.tags:
            archive.tags = request.tags
        if request.notes:
            archive.notes = request.notes

    # Update pending record
    pending.status = "archived"
    pending.archived_id = archive.id
    pending.archived_at = datetime.now(timezone.utc)
    if request:
        pending.tags = request.tags
        pending.notes = request.notes
        pending.project_id = project_id

    await db.commit()

    # Clean up temp file
    try:
        _remove_pending_file(file_path)
    except OSError:
        pass  # Best-effort temp file cleanup after successful archive

    return {
        "id": archive.id,
        "print_name": archive.print_name,
        "filename": archive.filename,
    }


@router.delete("/{upload_id}")
async def discard_pending_upload(
    upload_id: int,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.QUEUE_DELETE_ALL),
    access: OwnershipAccess = _READ,
):
    """Discard a visible pending upload without archiving."""
    visibility = await resolve_row_visibility(db, access.user, access.api_key)
    result = await db.execute(_visible_to(select(PendingUpload).where(PendingUpload.id == upload_id), visibility))
    pending = result.scalar_one_or_none()

    if not pending:
        raise HTTPException(status_code=404, detail="Upload not found")

    # Delete file from disk
    file_path = Path(pending.file_path)
    try:
        _remove_pending_file(file_path)
    except OSError:
        pass  # Best-effort file deletion on discard

    # Update status
    pending.status = "discarded"
    await db.commit()

    return {"success": True}
