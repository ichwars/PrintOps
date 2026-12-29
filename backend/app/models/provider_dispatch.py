"""Durable job identity for provider-owned dispatch attempts."""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, String, Text, false, text
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.elements import ColumnElement

from backend.app.core.database import Base


class DispatchPhase(StrEnum):
    RESERVED = "reserved"
    UPLOADED = "uploaded"
    START_WINDOW = "start_window"
    ACKNOWLEDGED = "acknowledged"
    UNKNOWN = "unknown"
    PRINTING = "printing"
    PAUSED = "paused"
    NOT_STARTED = "not_started"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    RESOLVED = "resolved"


ACTIVE_DISPATCH_PHASES = (
    DispatchPhase.RESERVED,
    DispatchPhase.UPLOADED,
    DispatchPhase.START_WINDOW,
    DispatchPhase.ACKNOWLEDGED,
    DispatchPhase.UNKNOWN,
    DispatchPhase.PRINTING,
    DispatchPhase.PAUSED,
)
# The predicate is baked into the index DDL, so widening ACTIVE_DISPATCH_PHASES
# needs a migration that rebuilds both partial indexes; create_all never touches
# an index that already exists.
_active_dispatch = text("phase IN (" + ", ".join(f"'{phase.value}'" for phase in ACTIVE_DISPATCH_PHASES) + ")")


class ProviderDispatchAttempt(Base):
    __tablename__ = "provider_dispatch_attempts"
    __table_args__ = (
        Index(
            "ux_provider_dispatch_active_printer",
            "printer_id",
            unique=True,
            sqlite_where=_active_dispatch,
            postgresql_where=_active_dispatch,
        ),
        Index(
            "ux_provider_dispatch_active_queue",
            "queue_id",
            unique=True,
            sqlite_where=_active_dispatch,
            postgresql_where=_active_dispatch,
        ),
        CheckConstraint(
            "phase IN (" + ", ".join(f"'{phase.value}'" for phase in DispatchPhase) + ")",
            name="ck_provider_dispatch_phase",
        ),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    # Store immutable historical IDs. Active rows continue to reserve the target
    # even if a linked artifact or account is removed by a different workflow.
    queue_id: Mapped[int] = mapped_column(Integer, index=True)
    printer_id: Mapped[int] = mapped_column(Integer, index=True)
    archive_id: Mapped[int] = mapped_column(Integer, index=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    provider: Mapped[str] = mapped_column(String(20))
    profile_sha256: Mapped[str] = mapped_column(String(64))
    approval_revoked: Mapped[bool] = mapped_column(server_default=false())
    source_sha256: Mapped[str] = mapped_column(String(64))
    remote_path: Mapped[str] = mapped_column(String(100), unique=True)
    remote_file_alias: Mapped[str | None] = mapped_column(String(20))
    phase: Mapped[str] = mapped_column(String(20))
    reserved_at: Mapped[datetime] = mapped_column(DateTime)
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime)
    start_window_at: Mapped[datetime | None] = mapped_column(DateTime)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime)
    observed_started_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_observed_at: Mapped[datetime | None] = mapped_column(DateTime)
    filament_mm: Mapped[float | None] = mapped_column(Float)
    external_job_id: Mapped[str | None] = mapped_column(String(100))
    resolution_note: Mapped[str | None] = mapped_column(Text)
    resolved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime)

    @hybrid_property
    def is_bgcode(self) -> bool:
        return self.remote_path.endswith(".bgcode")

    @is_bgcode.inplace.expression
    @classmethod
    def _is_bgcode_expression(cls) -> ColumnElement[bool]:
        return cls.remote_path.endswith(".bgcode")

    @property
    def file_type(self) -> str:
        return "bgcode" if self.is_bgcode else "gcode"
