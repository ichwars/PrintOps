"""Suggested nozzle temperature ranges for the native spool editor."""

import logging

import httpx
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.routes.cloud import (
    _BUILTIN_FILAMENT_NAMES,
    build_authenticated_cloud,
    resolve_api_key_cloud_owner,
)
from backend.app.core.auth import RequirePermissionIfAuthEnabled, is_auth_enabled
from backend.app.core.database import DB_SESSION
from backend.app.core.permissions import Permission
from backend.app.models.local_preset import LocalPreset
from backend.app.models.user import User
from backend.app.services.bambu_cloud import BambuCloudError
from backend.app.services.orca_profiles import extract_core_fields, fetch_and_cache_base_profile, resolve_preset
from backend.app.utils.filament_ids import setting_id_to_filament_id

logger = logging.getLogger(__name__)
router = APIRouter()


class PresetNozzleRange(BaseModel):
    nozzle_temp_min: int | None = None
    nozzle_temp_max: int | None = None


def _valid_range(low: object, high: object) -> PresetNozzleRange:
    if type(low) is int and type(high) is int and 0 < low < high:
        return PresetNozzleRange(nozzle_temp_min=low, nozzle_temp_max=high)
    return PresetNozzleRange()


async def _resolved_range(db: AsyncSession, content: dict) -> PresetNozzleRange:
    resolved = await resolve_preset(content, "filament", db)
    if not resolved.get("nozzle_temperature_range_low") or not resolved.get("nozzle_temperature_range_high"):
        return PresetNozzleRange()
    fields = extract_core_fields(resolved)
    return _valid_range(fields.get("nozzle_temp_min"), fields.get("nozzle_temp_max"))


async def _cloud_range(db: AsyncSession, identity: User | None, setting_id: str) -> PresetNozzleRange:
    if identity is None and await is_auth_enabled(db):
        return PresetNozzleRange()
    if identity is not None and not identity.has_permission(Permission.CLOUD_AUTH.value):
        return PresetNozzleRange()
    cloud = await build_authenticated_cloud(db, identity)
    if cloud is None:
        return PresetNozzleRange()
    try:
        detail = await cloud.get_setting_detail(setting_id)
    finally:
        await cloud.close()
    content = detail.get("setting", detail)
    return await _resolved_range(db, content) if isinstance(content, dict) else PresetNozzleRange()


@router.get("/preset-nozzle-range", response_model=PresetNozzleRange)
async def get_preset_nozzle_range(
    slicer_filament: str = Query(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$"),
    db: AsyncSession = DB_SESSION,
    user: User | None = RequirePermissionIfAuthEnabled(Permission.INVENTORY_READ),
    cloud_owner: User | None = Depends(resolve_api_key_cloud_owner),
) -> PresetNozzleRange:
    try:
        async with db.begin_nested():
            if slicer_filament.isdecimal() and len(slicer_filament) <= 10 and int(slicer_filament) <= 2_147_483_647:
                row = await db.execute(
                    select(LocalPreset.nozzle_temp_min, LocalPreset.nozzle_temp_max).where(
                        LocalPreset.id == int(slicer_filament), LocalPreset.preset_type == "filament"
                    )
                )
                values = row.first()
                if values is not None:
                    return _valid_range(values.nozzle_temp_min, values.nozzle_temp_max)
            elif slicer_filament.startswith(("PFUS", "PFCN")):
                return await _cloud_range(db, user or cloud_owner, slicer_filament.split("_", 1)[0])
            elif name := _BUILTIN_FILAMENT_NAMES.get(setting_id_to_filament_id(slicer_filament)):
                for candidate in (f"{name} @base", name):
                    content = await fetch_and_cache_base_profile(candidate, "filament", db)
                    if isinstance(content, dict):
                        result = await _resolved_range(db, content)
                        if result.nozzle_temp_min is not None:
                            return result
    except (BambuCloudError, httpx.HTTPError, SQLAlchemyError):
        logger.info("Preset nozzle temperature range lookup failed")
    return PresetNozzleRange()
