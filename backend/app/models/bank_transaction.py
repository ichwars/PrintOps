"""Bank statement entries awaiting a decision by a human.

An imported transaction is evidence of money that moved. It is never posted on
its own: a proposal names the invoice it probably pays, and only a confirmation
records the payment.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.core.database import Base

TRANSACTION_STATUSES = ("unmatched", "proposed", "confirmed", "ignored")


class BankTransaction(Base):
    """One entry of an imported CAMT statement, with what it was matched to."""

    __tablename__ = "bank_transactions"
    __table_args__ = (
        UniqueConstraint("fingerprint", name="uq_bank_transaction_fingerprint"),
        CheckConstraint(
            "status IN ('unmatched','proposed','confirmed','ignored')",
            name="ck_bank_transaction_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    account_iban: Mapped[str | None] = mapped_column(String(34), nullable=True, index=True)
    booked_on: Mapped[date] = mapped_column(Date, index=True)
    valued_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    currency: Mapped[str] = mapped_column(String(3))
    counterparty: Mapped[str | None] = mapped_column(String(255), nullable=True)
    remittance: Mapped[str | None] = mapped_column(Text, nullable=True)
    end_to_end_id: Mapped[str | None] = mapped_column(String(140), nullable=True)
    source_file_sha256: Mapped[str] = mapped_column(String(64))
    source_file_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="unmatched", index=True)
    proposed_document_id: Mapped[int | None] = mapped_column(
        ForeignKey("commercial_documents.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    proposal_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    confirmed_document_id: Mapped[int | None] = mapped_column(
        ForeignKey("commercial_documents.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    payment_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_payments.id", ondelete="SET NULL"),
        nullable=True,
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
