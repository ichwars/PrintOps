"""Customer file: history entries and dated tasks/follow-ups (#641)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

CustomerHistoryKind = Literal["document", "order", "print_run"]
CustomerTaskKind = Literal["task", "follow_up"]
CustomerTaskStatus = Literal["open", "done", "cancelled"]
CustomerTaskSortKey = Literal["due_date", "title", "status", "created_at"]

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
