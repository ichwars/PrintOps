"""Follow Bambu Cloud preset IDs after the provider replaces a preset."""

import json
import logging

from sqlalchemy import Select, Text, cast, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import OwnershipAccess, _required_apikey_scopes
from backend.app.core.permissions import Permission
from backend.app.models.api_key import APIKey
from backend.app.models.filament_profile_default import FilamentProfileDefault
from backend.app.models.settings import Settings
from backend.app.models.slicer_pipeline import SlicerPipeline
from backend.app.models.slot_preset import SlotPresetMapping
from backend.app.models.spool import Spool
from backend.app.models.spool_filament_preset import SpoolFilamentPreset, SpoolmanFilamentPreset
from backend.app.models.user import User

logger = logging.getLogger(__name__)


def _can_update(user: User | None, key: APIKey | None, permission: Permission) -> bool:
    if key is not None:
        scopes = _required_apikey_scopes(permission.value)
        return bool(user is not None and scopes and all(getattr(key, scope, False) for scope in scopes))
    return user is None or user.has_permission(permission.value)


def _pipeline_query(old_id: str, preset_type: str, user: User | None) -> Select[tuple[SlicerPipeline]]:
    query = select(SlicerPipeline).where(SlicerPipeline.is_deleted.is_(False))
    if user is not None:
        query = query.where(SlicerPipeline.created_by == user.id)
    if preset_type == "printer":
        return query.where(SlicerPipeline.printer_preset_source == "cloud", SlicerPipeline.printer_preset_id == old_id)
    if preset_type == "print":
        return query.where(SlicerPipeline.process_preset_source == "cloud", SlicerPipeline.process_preset_id == old_id)
    return query.where(SlicerPipeline.filament_presets_json.contains(old_id, autoescape=True))


async def _follow_pipelines(db: AsyncSession, user: User | None, old_id: str, new_id: str, preset_type: str) -> None:
    for pipeline in await db.scalars(_pipeline_query(old_id, preset_type, user)):
        if preset_type == "printer":
            pipeline.printer_preset_id = new_id
        elif preset_type == "print":
            pipeline.process_preset_id = new_id
        else:
            try:
                refs = json.loads(pipeline.filament_presets_json)
            except ValueError:
                continue
            if not isinstance(refs, list):
                continue
            matches = [
                ref
                for ref in refs
                if isinstance(ref, dict) and ref.get("source") == "cloud" and ref.get("id") == old_id
            ]
            if matches:
                for ref in matches:
                    ref["id"] = new_id
                pipeline.filament_presets_json = json.dumps(refs)


async def _follow_inventory(db: AsyncSession, old_id: str, new_id: str, name: str | None) -> None:
    for model, name_limit in (
        (Spool, 100),
        (SpoolFilamentPreset, 255),
        (SpoolmanFilamentPreset, 255),
        (FilamentProfileDefault, 255),
    ):
        values = {"slicer_filament": new_id}
        if name:
            values["slicer_filament_name"] = name[:name_limit]
        await db.execute(update(model).where(model.slicer_filament == old_id).values(**values))

    query = select(FilamentProfileDefault).where(
        cast(FilamentProfileDefault.presets, Text).contains(old_id, autoescape=True)
    )
    for default in await db.scalars(query):
        entries = default.presets
        if not isinstance(entries, list):
            continue
        moved = {"slicer_filament": new_id}
        if name:
            moved["slicer_filament_name"] = name[:255]
        replacement = [
            {**item, **moved} if isinstance(item, dict) and item.get("slicer_filament") == old_id else item
            for item in entries
        ]
        if entries != replacement:
            default.presets = replacement


async def _follow_slots(
    db: AsyncSession, user: User | None, key: APIKey | None, old_id: str, new_id: str, name: str | None
) -> None:
    query = update(SlotPresetMapping).where(
        SlotPresetMapping.preset_source == "cloud", SlotPresetMapping.preset_id == old_id
    )
    printer_ids = OwnershipAccess(user, False, key).printer_ids
    if printer_ids is not None:
        query = query.where(SlotPresetMapping.printer_id.in_(printer_ids))
    values = {"preset_id": new_id}
    if name:
        values["preset_name"] = name[:200]
    await db.execute(query.values(**values))


async def _follow_spoolman(db: AsyncSession, old_id: str, new_id: str, name: str | None) -> None:
    enabled = await db.scalar(select(Settings.value).where(Settings.key == "spoolman_enabled"))
    if (enabled or "").lower() != "true":
        return
    from backend.app.api.routes._spoolman_helpers import _extract_extra_str
    from backend.app.api.routes.spoolman_inventory import _get_client

    client = await _get_client(db)
    for spool in await client.get_all_spools(allow_archived=True):
        if _extract_extra_str(spool.get("extra") or {}, "bambu_slicer_filament") != old_id:
            continue
        fields = {"bambu_slicer_filament": json.dumps(new_id)}
        if name:
            await client.ensure_extra_field("bambu_slicer_filament_name")
            fields["bambu_slicer_filament_name"] = json.dumps(name)
        await client.merge_spool_extra(spool["id"], fields)


async def follow_cloud_preset(
    db: AsyncSession,
    user: User | None,
    key: APIKey | None,
    old_id: str,
    new_id: str | None,
    preset_type: str | None,
    name: str | None = None,
) -> None:
    if preset_type is None or preset_type not in {"filament", "printer", "print"} or not new_id or new_id == old_id:
        return

    update_inventory = preset_type == "filament" and _can_update(user, key, Permission.INVENTORY_UPDATE)
    try:
        if _can_update(user, key, Permission.PIPELINES_WRITE):
            await _follow_pipelines(db, user, old_id, new_id, preset_type)
        if preset_type == "filament" and _can_update(user, key, Permission.PRINTERS_UPDATE):
            await _follow_slots(db, user, key, old_id, new_id, name)
        if update_inventory:
            await _follow_inventory(db, old_id, new_id, name)
        await db.commit()
    except Exception:
        await db.rollback()
        logger.exception("Could not update local references after a Bambu Cloud preset edit")
        return

    if update_inventory:
        try:
            await _follow_spoolman(db, old_id, new_id, name)
        except Exception:
            logger.exception("Could not update Spoolman references after a Bambu Cloud preset edit")
