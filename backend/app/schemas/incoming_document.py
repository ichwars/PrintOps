"""Read models for imported incoming documents."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict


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


__all__ = ["IncomingDocumentRead"]
