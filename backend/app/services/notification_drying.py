"""Send one scoped notification for an observed drying completion."""

from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.services.drying_cycle import DryingCycleEnd
from backend.app.utils.tray_ids import unit_label

if TYPE_CHECKING:
    from backend.app.services.notification_service import NotificationService


async def notify_drying_completion(
    service: "NotificationService", printer_id: int, printer_name: str, cycle: DryingCycleEnd, db: AsyncSession
) -> None:
    providers = await service._get_providers_for_event(db, "on_ams_drying_complete", printer_id)
    if not providers:
        return

    variables = {
        "printer": printer_name,
        "ams_label": unit_label(cycle.ams_id),
        "duration": str(cycle.hours) if cycle.hours is not None else "",
        "temperature": str(cycle.target_temp) if cycle.target_temp is not None else "",
    }
    title, message = await service._build_message_from_template(db, "ams_drying_complete", variables)
    await service._send_to_providers(
        providers, title, message, db, "ams_drying_complete", printer_id, printer_name, variables=variables
    )
