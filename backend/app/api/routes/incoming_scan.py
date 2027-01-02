"""Photographed receipts: accept the picture, propose the header, wait for a human.

These routes sit beside the e-invoice intake and share its rules: the original
is preserved once, a repeated upload answers with the stored record, and
nothing is booked. The difference is what is known: a scan carries a proposal
with its evidence, and only the confirmation writes the fields the list shows.

Registered before ``incoming_documents`` so ``/incoming-documents/scan`` is
never read as a document id.
"""

from __future__ import annotations

from uuid import uuid4

from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import RequirePermissionIfAuthEnabled
from backend.app.core.database import DB_SESSION
from backend.app.core.permissions import Permission
from backend.app.models.incoming_document import IncomingDocument
from backend.app.models.user import User
from backend.app.schemas.incoming_document import (
    IncomingDocumentRead,
    IncomingScanConfirmCommand,
    IncomingScanRead,
)
from backend.app.services.incoming_documents import MAX_CONTAINER_BYTES, IncomingDocumentError
from backend.app.services.incoming_scan import accept_scan, confirm_scan, proposal_read
from backend.app.utils.archive_budget import read_upload_or_http_413

router = APIRouter(prefix="/incoming-documents", tags=["incoming-documents"])

_STATUS_CODES = {
    "INCOMING_SCAN_EMPTY": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INCOMING_SCAN_TOO_LARGE": status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
    "INCOMING_SCAN_FORMAT_UNSUPPORTED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INCOMING_SCAN_UNREADABLE": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INCOMING_SCAN_VALUE_INVALID": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INCOMING_SCAN_NOTHING_TO_CONFIRM": status.HTTP_409_CONFLICT,
    "INCOMING_SCAN_CONFLICT": status.HTTP_409_CONFLICT,
    # The installation cannot do it: no Tesseract program, no language data.
    "INCOMING_SCAN_OCR_UNAVAILABLE": status.HTTP_501_NOT_IMPLEMENTED,
    "INCOMING_DOCUMENT_INVALID": status.HTTP_422_UNPROCESSABLE_ENTITY,
}


def _correlation_id(request: Request) -> str:
    existing = getattr(request.state, "correlation_id", None) or request.headers.get("X-Correlation-ID")
    if existing and 1 <= len(str(existing)) <= 128:
        return str(existing)
    return str(uuid4())


def _raise_scan_error(error: IncomingDocumentError) -> HTTPException:
    return HTTPException(
        status_code=_STATUS_CODES.get(error.code, status.HTTP_422_UNPROCESSABLE_ENTITY),
        detail={"code": error.code, "message": str(error)},
    )


def _read(document: IncomingDocument, created: bool) -> IncomingScanRead:
    return IncomingScanRead(
        document=IncomingDocumentRead.model_validate(document),
        proposal=proposal_read(document),
        created=created,
    )


async def _load(db: AsyncSession, document_id: int) -> IncomingDocument:
    document = await db.get(IncomingDocument, document_id)
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "incoming_document_not_found", "message": "The incoming document was not found"},
        )
    return document


@router.post("/scan", response_model=IncomingScanRead, status_code=status.HTTP_201_CREATED)
async def scan_incoming_document(
    response: Response,
    request: Request,
    file: UploadFile = File(...),
    db: AsyncSession = DB_SESSION,
    actor: User | None = RequirePermissionIfAuthEnabled(Permission.INCOMING_DOCUMENTS_IMPORT),
) -> IncomingScanRead:
    """Accept a photographed receipt and propose its four header fields.

    A file that is already a readable e-invoice takes the structured way and
    reports no proposal — its fields come from the document, not from a guess.
    The answer is ``201`` for a new scan and ``200`` when the same picture
    arrived before.
    """
    content = await read_upload_or_http_413(file, max_bytes=MAX_CONTAINER_BYTES)
    try:
        document, created = await accept_scan(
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
        raise _raise_scan_error(error) from error
    except Exception:
        await db.rollback()
        raise
    if not created:
        response.status_code = status.HTTP_200_OK
    return _read(document, created)


@router.post("/{document_id}/scan/confirm", response_model=IncomingScanRead)
async def confirm_scanned_document(
    document_id: int,
    command: IncomingScanConfirmCommand,
    request: Request,
    db: AsyncSession = DB_SESSION,
    actor: User | None = RequirePermissionIfAuthEnabled(Permission.INCOMING_DOCUMENTS_IMPORT),
) -> IncomingScanRead:
    """Take the proposal as confirmed, with what the operator corrected.

    This is the only step that fills the header columns of a scan: recognition
    proposes, a human decides, and the picture stays the preserved original.
    """
    document = await _load(db, document_id)
    try:
        await confirm_scan(
            db,
            document,
            supplier_name=command.supplier_name,
            issue_date=command.issue_date,
            amount=command.amount,
            document_number=command.document_number,
            actor_id=actor.id if actor is not None else None,
            correlation_id=_correlation_id(request),
        )
        await db.commit()
    except IncomingDocumentError as error:
        await db.rollback()
        raise _raise_scan_error(error) from error
    except Exception:
        await db.rollback()
        raise
    return _read(document, False)


__all__ = ["router"]
