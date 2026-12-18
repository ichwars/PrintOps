"""Recover the scoped owner of a deferred spool assignment."""

from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import _api_key_expired, _user_from_api_key, user_can_access_printer
from backend.app.core.permissions import Permission
from backend.app.models.api_key import APIKey
from backend.app.models.spool_assignment import SpoolAssignment
from backend.app.models.user import User


async def assignment_preset_user(db: AsyncSession, assignment: SpoolAssignment) -> User | None:
    if not assignment.cloud_preset_id:
        return None

    if assignment.cloud_api_key_id is not None:
        key = await db.get(APIKey, assignment.cloud_api_key_id)
        if (
            key is None
            or not key.enabled
            or not key.can_access_cloud
            or not key.can_manage_inventory
            or _api_key_expired(key, datetime.now(timezone.utc))
            or (key.printer_ids is not None and assignment.printer_id not in key.printer_ids)
        ):
            return None
        user = await _user_from_api_key(db, key)
    elif assignment.cloud_user_id is not None:
        user = await db.get(User, assignment.cloud_user_id)
        if user is None or not user.is_active or not user.has_permission(Permission.INVENTORY_UPDATE.value):
            return None
    else:
        return None

    if user is not None and user_can_access_printer(user, assignment.printer_id):
        return user
    return None
