"""What the mailbox intake already handled, and how its last run went.

The intake is a feeder for the incoming documents of stage 2, never a second
store for them: a message is remembered only so the next run recognises it,
and the documents it produced live in ``incoming_documents`` as always.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.core.database import Base


class IncomingMailMessage(Base):
    """One mail the intake has already looked at.

    ``message_key`` is the Message-ID when the mail server provides a usable
    one and the UID otherwise; both are only unique inside one mailbox, so the
    row is keyed by the mailbox as well. A row exists only after the run
    reached a decision, which is what makes a repeated run idempotent even if
    the message was never flagged as read.

    ``attachments`` keeps the per-attachment outcome including the attachments
    that were refused, so a file that does not belong in the intake leaves a
    named reason instead of disappearing.
    """

    __tablename__ = "incoming_mail_messages"
    __table_args__ = (UniqueConstraint("mailbox", "message_key", name="uq_incoming_mail_message"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    mailbox: Mapped[str] = mapped_column(String(255), index=True)
    message_key: Mapped[str] = mapped_column(String(512))
    uid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    message_id: Mapped[str | None] = mapped_column(String(512), nullable=True)
    subject: Mapped[str | None] = mapped_column(String(500), nullable=True)
    sender: Mapped[str | None] = mapped_column(String(500), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    document_ids: Mapped[list] = mapped_column(JSON, default=list)
    attachments: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(32), default="imported", index=True)


class IncomingMailState(Base):
    """The single row that describes the last run of the mailbox intake.

    Only the newest run is kept: the interesting question is whether the
    mailbox is being read and what the last attempt found, not a run log. The
    row with ``id == 1`` is the only one ever written.
    """

    __tablename__ = "incoming_mail_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str] = mapped_column(String(32), default="never")
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_result: Mapped[dict] = mapped_column(JSON, default=dict)
