"""Read models for imported bank statement entries."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class BankTransactionRead(BaseModel):
    """One imported entry, the invoice proposed for it, and whether it is settled."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    account_iban: str | None
    booked_on: date
    valued_on: date | None
    amount: Decimal
    currency: str
    counterparty: str | None
    remittance: str | None
    end_to_end_id: str | None
    status: str
    proposed_document_id: int | None
    proposal_reason: str | None
    confirmed_document_id: int | None
    payment_id: int | None
    confirmed_at: datetime | None


class StatementImportRead(BaseModel):
    """What an import did, and the entries it left for a decision."""

    imported: int
    duplicates: int
    proposed: int
    unmatched: int
    transactions: list[BankTransactionRead] = Field(default_factory=list)


class ConfirmBankTransactionCommand(BaseModel):
    """The invoice a confirmed entry pays; nothing is recorded before this."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    document_id: int = Field(gt=0)
    paid_on: date | None = None
    note: str | None = Field(default=None, max_length=2000)
