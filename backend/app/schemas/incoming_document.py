"""Read models for imported incoming documents."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class IncomingDocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    sha256: str
    source_kind: str
    original_filename: str | None
    content_type: str
    byte_size: int
    standard: str
    syntax: str
    profile: str
    document_type_code: str | None
    document_number: str | None
    issue_date: date | None
    due_date: date | None
    delivery_date: date | None
    currency: str | None
    seller_name: str | None
    seller_vat_id: str | None
    buyer_name: str | None
    buyer_vat_id: str | None
    buyer_reference: str | None
    order_reference: str | None
    line_net: Decimal | None
    tax_total: Decimal | None
    grand_total: Decimal | None
    payable_amount: Decimal | None
    validation_status: str
    validation_report: dict[str, Any]
    rule_versions: dict[str, Any]
    payload: dict[str, Any]
    status: str
    imported_by_id: int | None
    imported_at: datetime


class SupplierProposalRead(BaseModel):
    """The supplier an incoming document probably belongs to."""

    supplier_id: int
    name: str
    reason: str
    """`seller_name` when the invoice names the supplier, `purchase_order` when the order does."""


class PurchaseOrderProposalRead(BaseModel):
    """The purchase order an incoming document probably belongs to."""

    purchase_order_id: int
    number: str
    reason: str


class IncomingAssignmentRead(BaseModel):
    """A confirmed assignment, with the names it points at."""

    model_config = ConfigDict(from_attributes=True)

    supplier_id: int | None
    supplier_name: str | None = None
    purchase_order_id: int | None
    purchase_order_number: str | None = None
    note: str | None
    assigned_by_id: int | None
    assigned_at: datetime
    updated_at: datetime


class IncomingAssignmentCommand(BaseModel):
    """A human filing an incoming document under a supplier and an order.

    One of the two is enough: a document can arrive without an order, and a
    large supplier invoice can arrive before the supplier exists — but an
    assignment that names neither would file the document nowhere.
    """

    supplier_id: int | None = Field(default=None, gt=0)
    purchase_order_id: int | None = Field(default=None, gt=0)
    note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def require_a_target(self) -> IncomingAssignmentCommand:
        if self.supplier_id is None and self.purchase_order_id is None:
            raise ValueError("An assignment needs a supplier, a purchase order or both")
        return self


class ScannedFieldRead(BaseModel):
    """One field a scan proposes, with the lines it was read from.

    `confidence` is what recognition reported for that line, scaled to 0..1, so
    the intake can show how much a proposal is worth instead of asking for
    blind trust.
    """

    key: str
    value: str | None
    raw: str | None
    confidence: float
    evidence: list[str]


class IncomingScanProposalRead(BaseModel):
    """The four header fields a scan suggests, never a booking."""

    language: str
    text_excerpt: list[str] = Field(default_factory=list)
    fields: list[ScannedFieldRead] = Field(default_factory=list)
    confirmed_at: str | None = None

    def field(self, key: str) -> ScannedFieldRead | None:
        return next((field for field in self.fields if field.key == key), None)


class IncomingScanRead(BaseModel):
    """What a scan produced: the document with its preserved picture, the proposal."""

    document: IncomingDocumentRead
    proposal: IncomingScanProposalRead | None
    created: bool


class IncomingScanConfirmCommand(BaseModel):
    """A human confirming what the scan read, corrected where it was wrong.

    Every field may stay empty: a receipt without a recognizable number is
    still a receipt, and the operator decides what is worth recording.
    """

    supplier_name: str | None = Field(default=None, max_length=500)
    issue_date: str | None = Field(default=None, max_length=10)
    amount: str | None = Field(default=None, max_length=32)
    document_number: str | None = Field(default=None, max_length=255)


class IncomingDocumentDetailRead(IncomingDocumentRead):
    """An incoming document with the proposals it earned and its assignment."""

    assignment: IncomingAssignmentRead | None = None
    supplier_proposal: SupplierProposalRead | None = None
    purchase_order_proposal: PurchaseOrderProposalRead | None = None
    scan_proposal: IncomingScanProposalRead | None = None


class IncomingHistoryEntryRead(BaseModel):
    """One step in the life of an incoming document."""

    id: int
    action: str
    at: datetime
    actor_id: int | None
    actor_username: str | None
    reason: str | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None


__all__ = [
    "IncomingAssignmentCommand",
    "IncomingAssignmentRead",
    "IncomingDocumentDetailRead",
    "IncomingDocumentRead",
    "IncomingHistoryEntryRead",
    "IncomingScanConfirmCommand",
    "IncomingScanProposalRead",
    "IncomingScanRead",
    "PurchaseOrderProposalRead",
    "ScannedFieldRead",
    "SupplierProposalRead",
]
