"""Accepting a photographed receipt: keep the picture, propose its fields.

The scan path is the last resort of the intake. A file that already is a
readable e-invoice goes the structured way and its fields are verified; only a
picture is recognized, and what recognition reads stays a *proposal* stored
beside the document. Nothing here books, files or assigns anything — the
operator confirms the proposal, and only that confirmation writes the fields
the list shows.
"""

from __future__ import annotations

import asyncio
import io
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.incoming_document import IncomingDocument
from backend.app.schemas.incoming_document import IncomingScanProposalRead
from backend.app.services.document_audit import append_audit
from backend.app.services.incoming_documents import (
    MAX_CONTAINER_BYTES,
    ExtractedInvoice,
    IncomingDocumentError,
    import_document,
    read_incoming,
    store_original,
)
from backend.app.services.ocr import OcrUnavailable, ScanProposal, read_proposal

MAX_SCAN_BYTES = MAX_CONTAINER_BYTES
"""The same ceiling the existing upload uses, so a scan is never a loophole."""

MAX_SCAN_PIXELS = 40_000_000
"""A phone photo is a few megapixels; this bounds what recognition may decode."""

ALLOWED_IMAGE_FORMATS: dict[str, tuple[str, str]] = {
    "JPEG": ("image/jpeg", "jpg"),
    "PNG": ("image/png", "png"),
    "WEBP": ("image/webp", "webp"),
}

SCAN_STANDARD = "scan"
SCAN_SYNTAX = "image"
SCAN_PROFILE = "ocr"

STATUS_PROPOSED = "proposed"
STATUS_CONFIRMED = "imported"

# These codes mean "this file is not a readable e-invoice", so a picture is
# still worth recognizing. A file that *is* an invoice but breaks a rule keeps
# its refusal: the structured way has precedence over any text recognition.
_NOT_AN_INVOICE = frozenset({"INCOMING_DOCUMENT_FORMAT_UNSUPPORTED", "INCOMING_DOCUMENT_MALFORMED"})


class IncomingScanError(IncomingDocumentError):
    """A scan that cannot be accepted, with the reason the intake reports."""


def _error(code: str, message: str) -> IncomingScanError:
    return IncomingScanError(code, message)


def image_format(content: bytes) -> tuple[str, str]:
    """The content type and file suffix of a real picture.

    The declared type a browser sends is not trusted: the bytes decide, so a
    renamed PDF or a script with an image header cannot pass as a photo.
    """
    if not content:
        raise _error("INCOMING_SCAN_EMPTY", "The uploaded file is empty")
    if len(content) > MAX_SCAN_BYTES:
        raise _error("INCOMING_SCAN_TOO_LARGE", "The uploaded file exceeds the scan size limit")
    try:
        with Image.open(io.BytesIO(content)) as picture:
            detected = (picture.format or "").upper()
            width, height = picture.size
            picture.verify()
    except (UnidentifiedImageError, OSError, ValueError) as error:
        raise _error("INCOMING_SCAN_FORMAT_UNSUPPORTED", "The file is not a JPEG, PNG or WebP picture") from error
    if detected not in ALLOWED_IMAGE_FORMATS:
        raise _error(
            "INCOMING_SCAN_FORMAT_UNSUPPORTED",
            f"The picture format {detected or 'unknown'} is not supported; use JPEG, PNG or WebP",
        )
    if width <= 0 or height <= 0 or width * height > MAX_SCAN_PIXELS:
        raise _error("INCOMING_SCAN_TOO_LARGE", "The picture resolution exceeds the scan limit")
    return ALLOWED_IMAGE_FORMATS[detected]


def scan_payload(proposal: ScanProposal, *, confirmed_at: datetime | None = None) -> dict[str, Any]:
    """What a scan records beside the document: the proposal and its evidence."""
    return {
        "language": proposal.language,
        "text_excerpt": list(proposal.text_excerpt),
        "fields": [field.as_dict() for field in proposal.fields()],
        "confirmed_at": confirmed_at.isoformat() if confirmed_at is not None else None,
    }


def stored_proposal(document: IncomingDocument) -> dict[str, Any] | None:
    """The proposal a document carries, as it was recorded at scan time."""
    payload = document.payload if isinstance(document.payload, dict) else {}
    scan = payload.get("scan")
    return scan if isinstance(scan, dict) else None


def proposal_read(document: IncomingDocument) -> IncomingScanProposalRead | None:
    """The stored proposal as the API reports it, or None for a plain invoice."""
    scan = stored_proposal(document)
    if scan is None:
        return None
    try:
        return IncomingScanProposalRead.model_validate(scan)
    except ValidationError:
        return None


def _structured_first(content: bytes) -> ExtractedInvoice | None:
    """Try the invoice reader first and report only "not an invoice" as None."""
    try:
        return read_incoming(content)
    except IncomingDocumentError as error:
        if error.code in _NOT_AN_INVOICE:
            return None
        raise


async def _existing(session: AsyncSession, digest: str) -> IncomingDocument | None:
    return await session.scalar(select(IncomingDocument).where(IncomingDocument.sha256 == digest))


async def accept_scan(
    session: AsyncSession,
    *,
    content: bytes,
    filename: str | None,
    content_type: str,
    actor_id: int | None,
    correlation_id: str,
) -> tuple[IncomingDocument, bool]:
    """Store a scanned receipt with its preserved picture and its proposal.

    Returns the document and whether it was created now. The proposal lives in
    ``payload.scan``; the columns the list shows stay empty until a human
    confirms, so a scan can never look like a verified invoice.
    """
    if len(content) > MAX_SCAN_BYTES:
        raise _error("INCOMING_SCAN_TOO_LARGE", "The uploaded file exceeds the scan size limit")

    invoice = _structured_first(content)
    if invoice is not None:
        # The structured way wins: this file is an e-invoice, so it is read, not
        # guessed, and its columns are filled from the document itself.
        return await import_document(
            session,
            content=content,
            filename=filename,
            content_type=content_type,
            actor_id=actor_id,
            correlation_id=correlation_id,
        )

    detected_type, suffix = image_format(content)
    try:
        # Recognition decodes the picture and waits for a subprocess. Running it
        # on the event loop would stall every other request of this worker, so
        # the call belongs in a thread.
        proposal = await asyncio.to_thread(read_proposal, content)
    except OcrUnavailable as error:
        raise _error("INCOMING_SCAN_OCR_UNAVAILABLE", str(error)) from error

    digest = sha256(content).hexdigest()
    existing = await _existing(session, digest)
    if existing is not None:
        return existing, False

    document = IncomingDocument(
        sha256=digest,
        source_kind="scan",
        original_filename=_filename(filename, suffix),
        content_type=detected_type,
        byte_size=len(content),
        storage_path=store_original(digest, content, suffix=suffix),
        standard=SCAN_STANDARD,
        syntax=SCAN_SYNTAX,
        profile=SCAN_PROFILE,
        document_type_code=None,
        document_number=None,
        issue_date=None,
        currency=None,
        seller_name=None,
        line_net=None,
        tax_total=None,
        grand_total=None,
        payable_amount=None,
        validation_status=STATUS_PROPOSED,
        validation_report={"source": "scan", "language": proposal.language},
        rule_versions={},
        payload={"scan": scan_payload(proposal)},
        status=STATUS_PROPOSED,
        imported_by_id=actor_id,
    )
    session.add(document)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        winner = await _existing(session, digest)
        if winner is None:
            raise _error("INCOMING_SCAN_CONFLICT", "The scanned receipt could not be stored") from None
        return winner, False
    await append_audit(
        session,
        action="incoming_document_scanned",
        object_type="incoming_document",
        object_id=document.id,
        actor_id=actor_id,
        reason="Scanned receipt stored with a proposed header, awaiting confirmation",
        before=None,
        after={
            "sha256": digest,
            "language": proposal.language,
            "proposed": [field.key for field in proposal.fields() if field.value is not None],
        },
        correlation_id=correlation_id,
    )
    await session.flush()
    await session.refresh(document)
    return document, True


def _filename(name: str | None, suffix: str) -> str:
    cleaned = (name or "").strip()
    if not cleaned:
        return f"scan.{suffix}"
    base = Path(cleaned).name.strip() or f"scan.{suffix}"
    return base[:255]


def _as_date(value: str | None) -> date | None:
    if value is None or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError as error:
        raise _error("INCOMING_SCAN_VALUE_INVALID", "The date is not a valid calendar date") from error


def _as_decimal(value: str | None) -> Decimal | None:
    if value is None or not value.strip():
        return None
    try:
        amount = Decimal(value.strip().replace(" ", ""))
    except InvalidOperation as error:
        raise _error("INCOMING_SCAN_VALUE_INVALID", "The amount is not a number") from error
    if amount < 0 or amount > Decimal("9999999999999999.99"):
        raise _error("INCOMING_SCAN_VALUE_INVALID", "The amount is out of range")
    return amount.quantize(Decimal("0.01"))


async def confirm_scan(
    session: AsyncSession,
    document: IncomingDocument,
    *,
    supplier_name: str | None,
    issue_date: str | None,
    amount: str | None,
    document_number: str | None,
    actor_id: int | None,
    correlation_id: str,
) -> IncomingDocument:
    """Write the confirmed header onto the document.

    This is the human step the intake asks for: the operator saw the scan, read
    the proposal, corrected what recognition got wrong, and now it counts.
    """
    if document.status != STATUS_PROPOSED:
        raise _error(
            "INCOMING_SCAN_NOTHING_TO_CONFIRM",
            "This document carries no open scan proposal",
        )
    before = {
        "seller_name": document.seller_name,
        "issue_date": document.issue_date.isoformat() if document.issue_date is not None else None,
        "document_number": document.document_number,
        "grand_total": str(document.grand_total) if document.grand_total is not None else None,
        "status": document.status,
    }
    document.seller_name = (supplier_name or "").strip()[:500] or None
    document.issue_date = _as_date(issue_date)
    document.grand_total = _as_decimal(amount)
    document.payable_amount = document.grand_total
    document.document_number = (document_number or "").strip()[:255] or None
    document.status = STATUS_CONFIRMED
    document.validation_status = "valid"
    payload = dict(document.payload) if isinstance(document.payload, dict) else {}
    scan = dict(payload.get("scan") or {})
    scan["confirmed_at"] = datetime.now().astimezone().isoformat()
    payload["scan"] = scan
    document.payload = payload
    await append_audit(
        session,
        action="incoming_document_scan_confirmed",
        object_type="incoming_document",
        object_id=document.id,
        actor_id=actor_id,
        reason="Scanned receipt confirmed by a human",
        before=before,
        after={
            "seller_name": document.seller_name,
            "issue_date": document.issue_date.isoformat() if document.issue_date is not None else None,
            "document_number": document.document_number,
            "grand_total": str(document.grand_total) if document.grand_total is not None else None,
            "status": document.status,
        },
        correlation_id=correlation_id,
    )
    await session.flush()
    await session.refresh(document)
    return document


__all__ = [
    "ALLOWED_IMAGE_FORMATS",
    "MAX_SCAN_BYTES",
    "MAX_SCAN_PIXELS",
    "STATUS_CONFIRMED",
    "STATUS_PROPOSED",
    "IncomingScanError",
    "accept_scan",
    "confirm_scan",
    "image_format",
    "proposal_read",
    "scan_payload",
    "stored_proposal",
]
