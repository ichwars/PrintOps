"""Deliver planned print-pause notifications through the configured channels."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.services.pause_eta import planned_pause_code

if TYPE_CHECKING:
    from backend.app.services.bambu_state import HMSError
    from backend.app.services.notification_service import NotificationService


async def send_print_paused(
    service: NotificationService,
    printer_id: int,
    printer_name: str,
    filename: str,
    reason: str,
    db: AsyncSession,
    image_data: bytes | None = None,
) -> None:
    providers = await service._get_providers_for_event(db, "on_print_paused", printer_id)
    if not providers:
        return

    variables = {
        "printer": printer_name,
        "filename": service._clean_filename(filename),
        "reason": reason,
    }
    title, message = await service._build_message_from_template(db, "print_paused", variables)
    await service._send_to_providers(
        providers,
        title,
        message,
        db,
        "print_paused",
        printer_id,
        printer_name,
        image_data=image_data,
        variables=variables,
    )


async def notify_planned_pauses(
    service: NotificationService,
    error: HMSError,
    printer_id: int,
    printer_name: str,
    filename: str,
    db: AsyncSession,
    image_data: bytes | None,
    paused_codes: set[str],
) -> bool:
    pause_code = planned_pause_code(error)
    if not pause_code:
        return False
    if pause_code in paused_codes or not error.description:
        return True
    paused_codes.add(pause_code)
    await send_print_paused(service, printer_id, printer_name, filename, error.description, db, image_data=image_data)
    return True
