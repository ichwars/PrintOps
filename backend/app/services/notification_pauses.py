"""Deliver planned print-pause notifications through the configured channels."""

from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

if TYPE_CHECKING:
    from backend.app.services.notification_service import NotificationService


async def send_print_paused(
    service: "NotificationService",
    printer_id: int,
    printer_name: str,
    filename: str,
    reason: str,
    db: AsyncSession,
    image_data: bytes | None = None,
) -> None:
    await service.on_print_paused(printer_id, printer_name, filename, reason, db, image_data=image_data)
