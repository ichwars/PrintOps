"""Produce an E-invoice artifact on demand for an already issued document."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.models.commercial_document import CommercialDocument, DocumentArtifact
from backend.app.schemas.commercial_document import IssuedDocumentSnapshot
from backend.app.services.document_audit import append_audit
from backend.app.services.document_catalog import DOCUMENT_CAPABILITIES, DocumentType
from backend.app.services.einvoice.artifacts import EInvoiceArtifactError, store_artifact
from backend.app.services.einvoice.rendering import GeneratedArtifact, render_e_invoice
from backend.app.services.order_errors import ResourceNotFoundError


def _existing_artifact(
    document: CommercialDocument,
    artifact: GeneratedArtifact,
    snapshot_sha256: str,
) -> DocumentArtifact | None:
    """Return the stored artifact for the same snapshot bytes and the same XML."""
    for item in document.artifacts:
        receipt = item.render_receipt or {}
        if (
            item.kind == artifact.kind
            and item.sha256 == artifact.sha256
            and item.validation_status == "valid"
            and receipt.get("source_snapshot_sha256") == snapshot_sha256
        ):
            return item
    return None


async def produce_artifact(
    session: AsyncSession,
    *,
    document_id: int,
    standard: str,
    syntax: str,
    profile: str,
    actor_id: int | None,
    correlation_id: str,
) -> DocumentArtifact:
    """Render the requested E-invoice format from the frozen snapshot and store it.

    The artifact belongs to the immutable evidence of the document: it is rendered
    from the issued snapshot only, never from live master data, and a repeated
    request for the same snapshot and selection returns the stored artifact.
    """
    document = await session.scalar(
        select(CommercialDocument)
        .where(CommercialDocument.id == document_id)
        .options(
            selectinload(CommercialDocument.snapshot),
            selectinload(CommercialDocument.artifacts),
        )
    )
    if document is None:
        raise ResourceNotFoundError(f"Commercial document {document_id} was not found")
    snapshot_row = document.snapshot
    if document.technical_status != "issued" or snapshot_row is None:
        raise EInvoiceArtifactError("EINVOICE_DOCUMENT_NOT_ISSUED")
    if document.customer_id is None:
        raise EInvoiceArtifactError("EINVOICE_BUYER_MISSING")
    if not DOCUMENT_CAPABILITIES[DocumentType(document.document_type)].einvoice:
        raise EInvoiceArtifactError("EINVOICE_DOCUMENT_TYPE_UNSUPPORTED")

    snapshot = IssuedDocumentSnapshot.model_validate_json(snapshot_row.canonical_json)
    artifact = render_e_invoice(snapshot, standard=standard, syntax=syntax, profile=profile)
    existing = _existing_artifact(document, artifact, snapshot_row.sha256)
    if existing is not None:
        return existing

    stored = await store_artifact(
        session,
        document,
        artifact.content,
        artifact.report,
        artifact.rule_versions,
        snapshot_sha256=snapshot_row.sha256,
    )
    await session.flush()
    await append_audit(
        session,
        action="einvoice_artifact_produced",
        object_type="commercial_document",
        object_id=document.id,
        actor_id=actor_id,
        reason="E-invoice format produced from the issued snapshot",
        before=None,
        after={
            "artifact_id": stored.id,
            "artifact_kind": artifact.kind,
            "artifact_sha256": artifact.sha256,
            "snapshot_sha256": snapshot_row.sha256,
            "standard": artifact.report.standard,
            "syntax": artifact.report.syntax,
            "profile": artifact.report.profile,
        },
        correlation_id=correlation_id,
    )
    await session.flush()
    await session.refresh(stored)
    return stored


__all__ = ["produce_artifact"]
