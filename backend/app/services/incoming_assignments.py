"""Filing an incoming document: what it probably belongs to, and what it became.

A proposal is derived from the invoice text on every read and never stored, so
it cannot drift from the document it describes. Only a confirmation writes a
row, and the history keeps what the previous assignment was: nothing here books
a document on its own.

A goods receipt does not exist yet in PrintOps, so an assignment names the
supplier and, when the invoice refers to one, the warehouse purchase order. The
original stays untouched either way — filing a document does not rewrite it.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.document_audit import DocumentAuditEvent
from backend.app.models.incoming_document import IncomingDocument, IncomingDocumentAssignment
from backend.app.models.procurement import Supplier, WarehousePurchaseOrder
from backend.app.models.user import User
from backend.app.schemas.incoming_document import (
    IncomingAssignmentCommand,
    IncomingAssignmentRead,
    IncomingHistoryEntryRead,
    PurchaseOrderProposalRead,
    SupplierProposalRead,
)
from backend.app.schemas.procurement import supplier_name_key
from backend.app.services.document_audit import append_audit
from backend.app.services.incoming_documents import IncomingDocumentError

ASSIGNED_STATUS = "assigned"
"""The document has a place; before that it is only `imported`."""


class AssignmentTargetMissing(IncomingDocumentError):
    """The supplier or purchase order an assignment names does not exist."""


class AssignmentSupplierMismatch(IncomingDocumentError):
    """The named order belongs to a different supplier than the named one."""


def _clean(value: str | None) -> str | None:
    candidate = (value or "").strip()
    return candidate or None


async def _supplier_for_name(session: AsyncSession, name: str | None) -> Supplier | None:
    """Return the supplier whose name matches the seller name, if there is one."""
    cleaned = _clean(name)
    if cleaned is None:
        return None
    return await session.scalar(select(Supplier).where(Supplier.name_key == supplier_name_key(cleaned)))


async def _purchase_order_for_reference(
    session: AsyncSession,
    reference: str | None,
) -> WarehousePurchaseOrder | None:
    """Return the purchase order the invoice refers to by its number, if any."""
    cleaned = _clean(reference)
    if cleaned is None:
        return None
    return await session.scalar(select(WarehousePurchaseOrder).where(WarehousePurchaseOrder.number == cleaned))


async def propose(
    session: AsyncSession,
    document: IncomingDocument,
) -> tuple[SupplierProposalRead | None, PurchaseOrderProposalRead | None]:
    """Return what the document probably belongs to; nothing is filed by this.

    The seller name is the invoice's own claim, so it wins. A purchase order
    that names a supplier is the fallback, because an invoice whose seller is
    unknown can still be traced through the order it answers.
    """
    order = await _purchase_order_for_reference(session, document.order_reference)
    order_proposal = (
        PurchaseOrderProposalRead(
            purchase_order_id=order.id,
            number=order.number,
            reason="order_reference",
        )
        if order is not None
        else None
    )

    supplier = await _supplier_for_name(session, document.seller_name)
    if supplier is not None:
        return SupplierProposalRead(supplier_id=supplier.id, name=supplier.name, reason="seller_name"), order_proposal
    if order is not None and order.supplier_id is not None:
        owner = await session.get(Supplier, order.supplier_id)
        if owner is not None:
            return (
                SupplierProposalRead(supplier_id=owner.id, name=owner.name, reason="purchase_order"),
                order_proposal,
            )
    return None, order_proposal


def _snapshot(assignment: IncomingDocumentAssignment | None) -> dict | None:
    if assignment is None:
        return None
    return {
        "supplier_id": assignment.supplier_id,
        "purchase_order_id": assignment.purchase_order_id,
        "note": assignment.note,
    }


async def _lock_document(session: AsyncSession, document: IncomingDocument) -> None:
    """Take the document row before its assignment is read.

    Two confirmations that arrive together would otherwise both read the same
    assignment, both pass their checks, and leave a supplier/order pair neither
    of them asked for — SQLAlchemy only writes the columns that changed. The row
    lock serializes them, so the second one reads what the first one wrote. On
    SQLite the clause is a no-op, where a database write is serialized anyway.
    """
    await session.scalar(select(IncomingDocument.id).where(IncomingDocument.id == document.id).with_for_update())


async def assign(
    session: AsyncSession,
    document: IncomingDocument,
    command: IncomingAssignmentCommand,
    *,
    actor_id: int | None,
    correlation_id: str,
) -> IncomingDocumentAssignment:
    """File the document where a human said it belongs, and record who said so.

    Confirming twice is allowed: the row is replaced, the history keeps both
    steps, and the original is never touched.
    """
    await _lock_document(session, document)
    supplier = None
    if command.supplier_id is not None:
        supplier = await session.get(Supplier, command.supplier_id)
        if supplier is None:
            raise AssignmentTargetMissing("INCOMING_ASSIGNMENT_UNKNOWN_SUPPLIER", "The supplier was not found")
    order = None
    if command.purchase_order_id is not None:
        order = await session.get(WarehousePurchaseOrder, command.purchase_order_id)
        if order is None:
            raise AssignmentTargetMissing(
                "INCOMING_ASSIGNMENT_UNKNOWN_PURCHASE_ORDER",
                "The purchase order was not found",
            )
    if supplier is not None and order is not None and order.supplier_id not in (None, supplier.id):
        raise AssignmentSupplierMismatch(
            "INCOMING_ASSIGNMENT_SUPPLIER_MISMATCH",
            "The purchase order belongs to a different supplier",
        )

    existing = await session.scalar(
        select(IncomingDocumentAssignment).where(IncomingDocumentAssignment.incoming_document_id == document.id)
    )
    before = _snapshot(existing)
    assignment = existing or IncomingDocumentAssignment(incoming_document_id=document.id)
    assignment.supplier_id = supplier.id if supplier is not None else None
    assignment.purchase_order_id = order.id if order is not None else None
    assignment.note = _clean(command.note)
    assignment.assigned_by_id = actor_id
    if existing is None:
        session.add(assignment)
    document.status = ASSIGNED_STATUS
    await session.flush()
    await append_audit(
        session,
        action="incoming_document_assigned",
        object_type="incoming_document",
        object_id=document.id,
        actor_id=actor_id,
        reason=assignment.note or "Incoming document assigned",
        before=before,
        after={
            "supplier_id": assignment.supplier_id,
            "supplier_name": supplier.name if supplier is not None else None,
            "purchase_order_id": assignment.purchase_order_id,
            "purchase_order_number": order.number if order is not None else None,
        },
        correlation_id=correlation_id,
    )
    await session.flush()
    await session.refresh(assignment)
    return assignment


async def read_assignment(
    session: AsyncSession,
    document: IncomingDocument,
) -> IncomingAssignmentRead | None:
    """Return the current assignment of a document, with the names it points at."""
    assignment = await session.scalar(
        select(IncomingDocumentAssignment).where(IncomingDocumentAssignment.incoming_document_id == document.id)
    )
    if assignment is None:
        return None
    supplier = await session.get(Supplier, assignment.supplier_id) if assignment.supplier_id is not None else None
    order = (
        await session.get(WarehousePurchaseOrder, assignment.purchase_order_id)
        if assignment.purchase_order_id is not None
        else None
    )
    return IncomingAssignmentRead(
        supplier_id=assignment.supplier_id,
        supplier_name=supplier.name if supplier is not None else None,
        purchase_order_id=assignment.purchase_order_id,
        purchase_order_number=order.number if order is not None else None,
        note=assignment.note,
        assigned_by_id=assignment.assigned_by_id,
        assigned_at=assignment.assigned_at,
        updated_at=assignment.updated_at,
    )


async def history(session: AsyncSession, document_id: int) -> list[IncomingHistoryEntryRead]:
    """Return every recorded step of a document, oldest first.

    The steps are the audit events, so a step cannot be edited or removed after
    the fact; the actor is resolved to a name at read time.
    """
    rows = (
        (
            await session.execute(
                select(DocumentAuditEvent, User.username)
                .outerjoin(User, User.id == DocumentAuditEvent.actor_id)
                .where(DocumentAuditEvent.object_type == "incoming_document")
                .where(DocumentAuditEvent.object_id == document_id)
                .order_by(DocumentAuditEvent.created_at, DocumentAuditEvent.id)
            )
        )
        .tuples()
        .all()
    )
    return [
        IncomingHistoryEntryRead(
            id=event.id,
            action=event.action,
            at=event.created_at,
            actor_id=event.actor_id,
            actor_username=username,
            reason=event.reason,
            before=event.before,
            after=event.after,
        )
        for event, username in rows
    ]


__all__ = [
    "ASSIGNED_STATUS",
    "AssignmentSupplierMismatch",
    "AssignmentTargetMissing",
    "assign",
    "history",
    "propose",
    "read_assignment",
]
