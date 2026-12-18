"""HTTP entry point for a scoped SpoolBuddy load reservation."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import OwnershipAccess, require_permission_with_key
from backend.app.core.database import DB_SESSION
from backend.app.core.permissions import Permission
from backend.app.services.weighed_spool_load import weighed_spool_loads

router = APIRouter()
Device = Annotated[str, Path(min_length=1, max_length=50)]


class WeighedLoadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    printer_id: int = Field(gt=0, strict=True)
    spool_id: int = Field(gt=0, strict=True)


@router.post("/devices/{device_id}/pending-load")
async def reserve_weighed_load(
    device_id: Device,
    body: WeighedLoadRequest,
    db: AsyncSession = DB_SESSION,
    access: OwnershipAccess = Depends(require_permission_with_key(Permission.INVENTORY_UPDATE)),
):
    return (await weighed_spool_loads.create(db, device_id, body.printer_id, body.spool_id, access)).response()


@router.get("/devices/{device_id}/pending-load/{load_id}")
async def get_weighed_load(
    device_id: Device,
    load_id: UUID,
    access: OwnershipAccess = Depends(require_permission_with_key(Permission.INVENTORY_UPDATE)),
):
    return weighed_spool_loads.get(device_id, load_id, access).response()


@router.delete("/devices/{device_id}/pending-load/{load_id}")
async def cancel_weighed_load(
    device_id: Device,
    load_id: UUID,
    access: OwnershipAccess = Depends(require_permission_with_key(Permission.INVENTORY_UPDATE)),
):
    load = weighed_spool_loads.get(device_id, load_id, access)
    weighed_spool_loads.cancel(load)
    return load.response()
