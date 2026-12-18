"""User action for the wait of an already-dispatching queue job."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import require_ownership_permission, user_can_access_printer
from backend.app.core.database import DB_SESSION
from backend.app.core.permissions import Permission
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import Printer
from backend.app.models.user import User
from backend.app.services.preheat_display import active_preheat_printer_id, request_finish_preheat

router = APIRouter()


@router.post("/{item_id}/start-now")
async def start_queue_item_after_preheat(
    item_id: int,
    db: AsyncSession = DB_SESSION,
    auth_result: tuple[User | None, bool] = Depends(
        require_ownership_permission(Permission.QUEUE_UPDATE_ALL, Permission.QUEUE_UPDATE_OWN)
    ),
) -> dict[str, bool]:
    """Release the active wait and let its existing dispatcher continue."""
    user, can_modify_all = auth_result
    item = await db.get(PrintQueueItem, item_id)
    if item is None:
        raise HTTPException(404, "Queue item not found")
    if user is not None and not can_modify_all and item.created_by_id != user.id:
        raise HTTPException(403, "You can only start your own queue items")
    if not user_can_access_printer(user, item.printer_id):
        raise HTTPException(403, "You do not have access to this printer")

    printer_id = active_preheat_printer_id(item_id)
    if printer_id is None or item.status != "pending":
        raise HTTPException(409, "This queue item is no longer waiting for preheat")
    if not user_can_access_printer(user, printer_id):
        raise HTTPException(403, "You do not have access to this printer")
    printer = await db.get(Printer, printer_id)
    if printer is None or not printer.is_active or not request_finish_preheat(printer_id, item_id):
        raise HTTPException(409, "This queue item is no longer waiting for preheat")
    return {"released": True}
