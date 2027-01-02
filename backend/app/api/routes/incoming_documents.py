"""Import and read incoming e-invoices without touching locally issued documents."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, File, HTTPException, Query, Request, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import RequirePermissionIfAuthEnabled
from backend.app.core.database import DB_SESSION
from backend.app.core.permissions import Permission
from backend.app.models.incoming_document import IncomingDocument
from backend.app.models.user import User
from backend.app.schemas.incoming_document import (
    IncomingAssignmentCommand,
    IncomingDocumentDetailRead,
    IncomingDocumentRead,
    IncomingHistoryEntryRead,
)
from backend.app.services.incoming_assignments import assign, history, propose, read_assignment
from backend.app.services.incoming_documents import (
    MAX_CONTAINER_BYTES,
    IncomingDocumentError,
    IncomingDocumentInvalid,
    import_document,
    original_bytes,
)
from backend.app.services.incoming_scan import proposal_read
from backend.app.utils.archive_budget import read_upload_or_http_413
from backend.app.utils.http import build_content_disposition

router = APIRouter(prefix="/incoming-documents", tags=["incoming-documents"])

_STATUS_CODES = {
    "INCOMING_DOCUMENT_EMPTY": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INCOMING_DOCUMENT_TOO_LARGE": status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
    "INCOMING_DOCUMENT_FORMAT_UNSUPPORTED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INCOMING_DOCUMENT_MALFORMED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INCOMING_DOCUMENT_SCHEME_UNSUPPORTED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INCOMING_DOCUMENT_PROFILE_UNSUPPORTED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INCOMING_DOCUMENT_INVALID": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INCOMING_DOCUMENT_ATTACHMENT_MISSING": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INCOMING_DOCUMENT_UNREADABLE": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INCOMING_DOCUMENT_STORAGE_INVALID": status.HTTP_500_INTERNAL_SERVER_ERROR,
    "INCOMING_DOCUMENT_ORIGINAL_UNAVAILABLE": status.HTTP_409_CONFLICT,
    "INCOMING_DOCUMENT_INTEGRITY_FAILED": status.HTTP_409_CONFLICT,
    "INCOMING_DOCUMENT_CONFLICT": status.HTTP_409_CONFLICT,
    "INCOMING_ASSIGNMENT_UNKNOWN_SUPPLIER": status.HTTP_404_NOT_FOUND,
    "INCOMING_ASSIGNMENT_UNKNOWN_PURCHASE_ORDER": status.HTTP_404_NOT_FOUND,
    "INCOMING_ASSIGNMENT_SUPPLIER_MISMATCH": status.HTTP_409_CONFLICT,
}


def _correlation_id(request: Request) -> str:
    existing = getattr(request.state, "correlation_id", None) or request.headers.get("X-Correlation-ID")
    if existing and 1 <= len(str(existing)) <= 128:
        return str(existing)
    return str(uuid4())


def _raise_incoming_error(error: IncomingDocumentError) -> HTTPException:
    detail: dict = {"code": error.code, "message": str(error)}
    if isinstance(error, IncomingDocumentInvalid):
        detail["findings"] = [
            {
                "rule_id": item.rule_id,
                "severity": item.severity,
                "message": item.message,
                "field_path": item.field_path,
            }
            for item in error.report.blockers[:20]
        ]
        detail["rule_versions"] = dict(error.report.rule_versions)
    return HTTPException(
        status_code=_STATUS_CODES.get(error.code, status.HTTP_422_UNPROCESSABLE_ENTITY),
        detail=detail,
    )


async def _load_document(db: AsyncSession, document_id: int) -> IncomingDocument:
    document = await db.get(IncomingDocument, document_id)
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "incoming_document_not_found", "message": "The incoming document was not found"},
        )
    return document


async def _detail(db: AsyncSession, document: IncomingDocument) -> IncomingDocumentDetailRead:
    """Read a document with what it probably belongs to and where it was filed."""
    supplier_proposal, order_proposal = await propose(db, document)
    return IncomingDocumentDetailRead(
        **IncomingDocumentRead.model_validate(document).model_dump(),
        assignment=await read_assignment(db, document),
        supplier_proposal=supplier_proposal,
        purchase_order_proposal=order_proposal,
        scan_proposal=proposal_read(document),
    )


@router.post("", response_model=IncomingDocumentRead, status_code=status.HTTP_201_CREATED)
async def import_incoming_document(
    response: Response,
    request: Request,
    file: UploadFile = File(...),
    db: AsyncSession = DB_SESSION,
    actor: User | None = RequirePermissionIfAuthEnabled(Permission.INCOMING_DOCUMENTS_IMPORT),
) -> IncomingDocumentRead:
    """Store an incoming e-invoice, validate it and keep the original.

    The digest of the invoice XML identifies the import: the same invoice
    arriving twice answers with ``200`` and the existing record.
    """
    content = await read_upload_or_http_413(file, max_bytes=MAX_CONTAINER_BYTES)
    try:
        document, created = await import_document(
            db,
            content=content,
            filename=file.filename,
            content_type=file.content_type or "application/octet-stream",
            actor_id=actor.id if actor is not None else None,
            correlation_id=_correlation_id(request),
        )
        await db.commit()
    except IncomingDocumentError as error:
        await db.rollback()
        raise _raise_incoming_error(error) from error
    except Exception:
        await db.rollback()
        raise
    if not created:
        response.status_code = status.HTTP_200_OK
    return IncomingDocumentRead.model_validate(document)


@router.get("", response_model=list[IncomingDocumentRead])
async def list_incoming_documents(
    limit: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.INCOMING_DOCUMENTS_READ),
) -> list[IncomingDocumentRead]:
    rows = await db.scalars(
        select(IncomingDocument).order_by(IncomingDocument.imported_at.desc(), IncomingDocument.id.desc()).limit(limit)
    )
    return [IncomingDocumentRead.model_validate(row) for row in rows]


@router.get("/{document_id}", response_model=IncomingDocumentDetailRead)
async def get_incoming_document(
    document_id: int,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.INCOMING_DOCUMENTS_READ),
) -> IncomingDocumentDetailRead:
    """One document with what it probably belongs to and where it was filed."""
    document = await _load_document(db, document_id)
    return await _detail(db, document)


@router.post("/{document_id}/assignment", response_model=IncomingDocumentDetailRead)
async def assign_incoming_document(
    document_id: int,
    command: IncomingAssignmentCommand,
    request: Request,
    db: AsyncSession = DB_SESSION,
    actor: User | None = RequirePermissionIfAuthEnabled(Permission.INCOMING_DOCUMENTS_IMPORT),
) -> IncomingDocumentDetailRead:
    """File an incoming document under a supplier and, if known, an order.

    This is the confirmation step: the proposals never file themselves, and
    confirming again replaces the assignment while the history keeps both.
    """
    document = await _load_document(db, document_id)
    try:
        await assign(
            db,
            document,
            command,
            actor_id=actor.id if actor is not None else None,
            correlation_id=_correlation_id(request),
        )
        await db.commit()
    except IncomingDocumentError as error:
        await db.rollback()
        raise _raise_incoming_error(error) from error
    except Exception:
        await db.rollback()
        raise
    await db.refresh(document)
    return await _detail(db, document)


@router.get("/{document_id}/history", response_model=list[IncomingHistoryEntryRead])
async def incoming_document_history(
    document_id: int,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.INCOMING_DOCUMENTS_READ),
) -> list[IncomingHistoryEntryRead]:
    """Every recorded step of a document: imported, validated, assigned, and by whom."""
    await _load_document(db, document_id)
    return await history(db, document_id)


@router.get("/{document_id}/original")
async def download_incoming_original(
    document_id: int,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.INCOMING_DOCUMENTS_READ),
) -> Response:
    document = await _load_document(db, document_id)
    try:
        content = original_bytes(document)
    except IncomingDocumentError as error:
        raise _raise_incoming_error(error) from error
    # A scan preserves a picture, so the original answers with the picture's own
    # type and suffix instead of pretending to be the invoice XML.
    suffix = Path(document.storage_path).suffix or ".xml"
    media_type = document.content_type or "application/xml"
    filename = document.original_filename or f"incoming-{document.id}{suffix}"
    if not filename.lower().endswith(suffix.lower()):
        filename = f"{filename}{suffix}"
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": build_content_disposition(filename),
            "ETag": f'"{document.sha256}"',
            "Cache-Control": "no-store",
        },
    )


__all__ = ["router"]
