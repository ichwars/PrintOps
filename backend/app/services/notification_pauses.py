"""Deliver a reached slicer-pause notification through the configured channels."""

from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

if TYPE_CHECKING:
    from backend.app.services.notification_service import NotificationService


async def send_scripted_pause(
    service: "NotificationService",
    printer_id: int,
    printer_name: str,
    filename: str,
    db: AsyncSession,
    image_data: bytes | None = None,
) -> None:
    # Keep the subscribed channels used for this notice before it had its own template.
    providers = await service._get_providers_for_event(db, "on_printer_error", printer_id)
    if not providers:
        return

    variables = {"printer": printer_name, "filename": service._clean_filename(filename)}
    event = "print_pause_scripted"
    title, message = await service._build_message_from_template(db, event, variables)
    await service._send_to_providers(
        providers, title, message, db, event, printer_id, printer_name, image_data=image_data, variables=variables
    )
