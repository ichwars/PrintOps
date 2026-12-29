"""Configured targets for the read-only local printer preview."""

from sqlalchemy import JSON, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.core.database import Base


class PrinterPreview(Base):
    __tablename__ = "printer_previews"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    printer_id: Mapped[int | None] = mapped_column(
        ForeignKey("printers.id", ondelete="CASCADE"), unique=True, index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    provider: Mapped[str] = mapped_column(String(20))
    url: Mapped[str] = mapped_column(String(400), unique=True)
    address: Mapped[str] = mapped_column(String(45))
    encrypted_key: Mapped[str | None] = mapped_column(Text)
    raw_gcode_profile: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    approved_dispatch_profile_sha256: Mapped[str | None] = mapped_column(String(64))
    approved_bgcode_profile_sha256: Mapped[str | None] = mapped_column(String(64))

    def approved_profile_for(self, file_type: str) -> str | None:
        if file_type == "bgcode" and self.provider == "prusalink":
            return self.approved_bgcode_profile_sha256
        if file_type == "gcode":
            return self.approved_dispatch_profile_sha256
        return None
