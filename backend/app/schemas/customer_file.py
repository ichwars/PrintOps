"""Customer file: history entries, dated tasks and batch invoices (#641)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

CustomerHistoryKind = Literal["document", "order", "print_run"]
CustomerTaskKind = Literal["task", "follow_up"]
CustomerTaskStatus = Literal["open", "done", "cancelled"]
CustomerTaskSortKey = Literal["due_date", "title", "status", "created_at"]
# Why a candidate order cannot join the batch. The codes are stable so the UI
# can translate them; a human readable sentence is deliberately not the source
# of truth here.
BatchInvoiceSkipReason = Literal[
    "cancelled_order",
    "no_accepted_variant",
    "no_lines",
    "missing_unit_price",
    "description_too_long",
    "different_business_profile",
    "different_currency",
]

_Base = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CustomerHistoryEntry(BaseModel):
    """One row of the customer history, whatever produced it.

    Documents, orders and print runs share this shape so the file can merge
    them into a single timeline; ``kind`` says which source row it came from
    and ``target_path`` names where the internal UI shows it.
    """

    kind: CustomerHistoryKind
    id: int
    reference: str | None
    label: str
    status: str
    occurred_on: date
    amount: Decimal | None = None
    currency: str | None = None
    target_path: str


class CustomerHistoryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[CustomerHistoryEntry]
    total: int
    limit: int
    offset: int
    # True when one of the sources hit its per-source cap, so the tail of that
    # source is not in the timeline. The UI says so instead of pretending the
    # list is complete.
    truncated: bool


class CustomerTaskCreate(BaseModel):
    model_config = _Base

    kind: CustomerTaskKind = "task"
    title: str = Field(min_length=1, max_length=255)
    details: str | None = Field(default=None, max_length=5000)
    due_date: date | None = None
    assigned_user_id: int | None = Field(default=None, gt=0)


class CustomerTaskUpdate(CustomerTaskCreate):
    status: CustomerTaskStatus = "open"
    version: int = Field(gt=0)


class CustomerTaskResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: int
    customer_id: int
    kind: CustomerTaskKind
    title: str
    details: str | None
    due_date: date | None
    status: CustomerTaskStatus
    assigned_user_id: int | None
    completed_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime


class CustomerTaskListItem(CustomerTaskResponse):
    """A task with the customer it belongs to, for the cross-customer list."""

    customer_display_name: str


class CustomerTaskListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[CustomerTaskListItem]
    total: int
    limit: int
    offset: int


class BatchInvoiceLine(BaseModel):
    """One position a candidate order would contribute to the draft.

    ``net_amount`` is quantity times unit price the way the document will book
    it, and ``order_id`` / ``order_number`` are repeated here so a single line
    can be traced back to its order without walking the candidate.
    """

    model_config = ConfigDict(extra="forbid")

    position: int = Field(ge=1)
    description: str
    quantity: Decimal
    unit_code: str
    unit_price: Decimal
    net_amount: Decimal
    tax_category_code: str
    tax_rate: Decimal
    order_id: int = Field(gt=0)
    order_number: str


class BatchInvoiceCandidate(BaseModel):
    """One order of the customer as the batch invoice sees it."""

    model_config = ConfigDict(extra="forbid")

    order_id: int = Field(gt=0)
    order_number: str
    ordered_on: date
    net_amount: Decimal
    currency: str
    billable: bool
    reason: BatchInvoiceSkipReason | None = None
    lines: list[BatchInvoiceLine]


class BatchInvoicePreviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: int = Field(gt=0)
    # Profile and currency the draft would carry; ``None`` when no order of this
    # customer can produce a position, because then no document is describable.
    business_profile_id: int | None = None
    currency: str | None = None
    # Sum over the billable candidates only: a non-billable order contributes
    # nothing to the document, so it must not contribute to the previewed sum.
    net_total: Decimal
    billable_count: int
    # True when the candidate list hit its cap and older orders are missing.
    truncated: bool
    candidates: list[BatchInvoiceCandidate]


class BatchInvoiceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_ids: list[int] = Field(min_length=1, max_length=200)

    @field_validator("order_ids")
    @classmethod
    def require_unique_order_ids(cls, value: list[int]) -> list[int]:
        # A repeated order would book its positions twice on one invoice.
        if len(value) != len(set(value)):
            raise ValueError("A batch invoice references each order once")
        if any(order_id <= 0 for order_id in value):
            raise ValueError("Every order id must be positive")
        return value


class BatchInvoiceDraftResponse(BaseModel):
    """The draft that was created, with the totals the document carries."""

    model_config = ConfigDict(extra="forbid")

    document_id: int = Field(gt=0)
    document_type: str
    customer_id: int | None
    business_profile_id: int = Field(gt=0)
    language: str
    currency: str
    net_amount: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    line_count: int
    order_ids: list[int]
    target_path: str
