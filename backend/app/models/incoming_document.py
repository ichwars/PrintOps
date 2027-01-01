"""Incoming supplier documents that never become locally issued documents."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.core.database import Base


class IncomingDocument(Base):
    """One imported incoming document with its preserved original.

    The row is evidence of what arrived: the original bytes are stored once and
    addressed by digest, the extracted fields describe that original, and the
    validation report names the rule versions it was checked against. Nothing
    here is reissued locally, so numbers and amounts are recorded, not assigned.
    """

    __tablename__ = "incoming_documents"
    __table_args__ = (UniqueConstraint("sha256", name="uq_incoming_document_sha256"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    source_kind: Mapped[str] = mapped_column(String(32))
    original_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    content_type: Mapped[str] = mapped_column(String(128))
    byte_size: Mapped[int] = mapped_column(Integer)
    storage_path: Mapped[str] = mapped_column(String(1000))
    standard: Mapped[str] = mapped_column(String(32))
    syntax: Mapped[str] = mapped_column(String(32))
    profile: Mapped[str] = mapped_column(String(32))
    document_type_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    document_number: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    issue_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    delivery_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    seller_name: Mapped[str | None] = mapped_column(String(500), nullable=True)
    seller_vat_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    buyer_name: Mapped[str | None] = mapped_column(String(500), nullable=True)
    buyer_vat_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    buyer_reference: Mapped[str | None] = mapped_column(String(255), nullable=True)
    order_reference: Mapped[str | None] = mapped_column(String(255), nullable=True)
    line_net: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    tax_total: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    grand_total: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    payable_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    validation_status: Mapped[str] = mapped_column(String(16))
    validation_report: Mapped[dict] = mapped_column(JSON, default=dict)
    rule_versions: Mapped[dict] = mapped_column(JSON, default=dict)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(32), default="imported", index=True)
    imported_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IncomingDocumentAssignment(Base):
    """Where an incoming document was filed: its supplier and its order.

    A proposal is derived from what the invoice says and never stored, so it
    cannot drift from the document. Only a confirmed assignment lives here, and
    each confirmation replaces the row while the history keeps every step. The
    original stays untouched either way: an assignment files a document, it
    does not reissue or rewrite it.
    """

    __tablename__ = "incoming_document_assignments"
    __table_args__ = (UniqueConstraint("incoming_document_id", name="uq_incoming_document_assignment"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    incoming_document_id: Mapped[int] = mapped_column(
        ForeignKey("incoming_documents.id", ondelete="CASCADE"),
        index=True,
    )
    supplier_id: Mapped[int | None] = mapped_column(
        ForeignKey("suppliers.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    purchase_order_id: Mapped[int | None] = mapped_column(
        ForeignKey("warehouse_purchase_orders.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    assigned_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )
