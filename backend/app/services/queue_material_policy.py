"""Material-type permissions for PrintOps-managed starts with a job account."""

import asyncio
import json
from collections.abc import Mapping
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.group import Group, user_groups
from backend.app.models.print_queue import PrintQueueItem
from backend.app.services.filament_requirements import extract_filament_requirements
from backend.app.services.print_account_ownership import queue_owner_id
from backend.app.services.printer_filaments import build_loaded_filaments
from backend.app.services.queue_external_feed import consumed_mapping_entries, external_feed_options
from backend.app.services.queue_filament_mapping import _might_be_dual_nozzle
from backend.app.services.queue_model_candidates import dispatch_mapping
from backend.app.services.queue_source_metadata import effective_dispatch_plate_id, resolve_queue_source_path
from backend.app.services.queue_spool_selection import PINNED_SPOOL_UNAVAILABLE, has_selected_spools, queue_spool_ids
from backend.app.utils.printer_models import has_ams3h
from backend.app.utils.tray_ids import TrayLayout

MATERIAL_RESTRICTED = "material_policy_restricted"
MATERIAL_UNVERIFIED = "material_policy_unverified"
MATERIAL_HOLDS = (MATERIAL_RESTRICTED, MATERIAL_UNVERIFIED, PINNED_SPOOL_UNAVAILABLE)


def _normalize_material_type(value: object) -> str:
    return value.strip().upper() if isinstance(value, str) else ""


async def material_allowlist(db: AsyncSession, owner_id: int | None) -> set[str] | None:
    """Explicit active grants are additive. An active empty list still restricts."""
    if owner_id is None:
        return None
    lists = (
        await db.scalars(
            select(Group.filament_type_allowlist)
            .join(user_groups, user_groups.c.group_id == Group.id)
            .where(user_groups.c.user_id == owner_id, Group.filament_type_allowlist.is_not(None))
        )
    ).all()
    if not lists:
        return None
    return {_normalize_material_type(value) for values in lists if isinstance(values, list) for value in values} - {""}


def _source_materials(requirements, overrides) -> set[str]:
    slots = {entry["slot_id"] for entry in requirements}
    materials = {_normalize_material_type(entry.get("type")) for entry in requirements}
    if isinstance(overrides, list):
        materials.update(
            _normalize_material_type(entry.get("type"))
            for entry in overrides
            if isinstance(entry, dict) and type(entry.get("slot_id")) is int and entry["slot_id"] in slots
        )
    return materials


async def require_queue_materials(allowed, path: Path | None, plate_id: int | None, overrides) -> None:
    """Reject known forbidden file materials before a user saves a job.

    Live or missing evidence is resolved by the common start gate, where the
    actual used plate and feeds are known.
    """
    if allowed is None or path is None:
        return
    selected = effective_dispatch_plate_id(plate_id, path)
    requirements = await asyncio.to_thread(extract_filament_requirements, path, selected)
    if _source_materials(requirements, overrides) - allowed - {""}:
        raise HTTPException(
            403,
            detail={
                "code": MATERIAL_RESTRICTED,
                "message": "The job account is not permitted to use a required material.",
            },
        )


async def require_manual_start_materials(
    db: AsyncSession, item: PrintQueueItem, user_id: int | None, overrides: list | None
) -> None:
    # The scheduler picks the actual source for variant jobs and checks its materials before dispatch.
    if item.variants:
        return
    allowed = await material_allowlist(db, item.created_by_id or user_id)
    if allowed is not None:
        await require_queue_materials(allowed, await resolve_queue_source_path(db, item), item.plate_id, overrides)


def _feed_materials(model, status, mapping, requirements, options) -> set[str] | None:
    if status is None or not status.connected or not isinstance(status.raw_data, Mapping):
        return None
    raw = status.raw_data
    evidence = getattr(status, "material_feed_evidence", None)
    if evidence is None:
        return None
    generation = status.connection_generation
    dual = _might_be_dual_nozzle(model, status)
    layout = TrayLayout.from_state(status, has_ams3h(model))
    if mapping and any(tray is not None and type(tray) is not int for tray in mapping):
        return None
    real_trays = any(tray is not None and tray >= 0 and not layout.is_external(tray) for tray in mapping or ())
    all_external = bool(mapping) and all(tray is None or layout.is_external(tray) for tray in mapping)
    external_only = (
        not dual
        and bool(model)
        and (
            raw.get("ams") == []
            or options["plate_uses_only_external"]
            or all_external
            or (not options["use_ams"] and not real_trays)
        )
    )
    if external_only:
        if real_trays and raw.get("ams") != []:
            return None
        # Single-nozzle firmware can fall back to its sole external holder.
        external = raw.get("vt_tray")
        if not isinstance(external, list) or len(external) != 1 or not isinstance(external[0], Mapping):
            return None
        material = _normalize_material_type(external[0].get("tray_type"))
        reported = _normalize_material_type(evidence.external.get(generation, 255, int(external[0].get("id", 254))))
        return {material} if material and material == reported else None

    consumed = consumed_mapping_entries(mapping, requirements)
    if not consumed or any(type(tray) is not int or tray < 0 for tray in consumed):
        return None
    sent_trays = {tray for tray in mapping if tray is not None and tray >= 0}
    if dual and not options["use_ams"] and any(not layout.is_external(tray) for tray in sent_trays):
        return None

    loaded = build_loaded_filaments(status, lambda color: color)
    materials = set()
    for tray in sent_trays:
        matches = [entry for entry in loaded if entry["global_tray_id"] == tray]
        if len(matches) != 1:
            return None
        entry = matches[0]
        if entry["is_external"]:
            reported = evidence.external.get(generation, 255, tray)
        else:
            reported = evidence.ams.get(generation, entry["ams_id"], entry["tray_id"])
        material = _normalize_material_type(entry["type"])
        if not material or material != _normalize_material_type(reported):
            return None
        materials.add(material)
    return materials


async def _material_hold_reason(allowed, item, path, plate_id, model, status, mapping, options) -> str | None:
    if path is None or not path.is_file():
        return MATERIAL_UNVERIFIED
    requirements = await asyncio.to_thread(extract_filament_requirements, path, plate_id, require_complete=True)
    if not requirements:
        return MATERIAL_UNVERIFIED
    try:
        overrides = json.loads(item.filament_overrides) if item.filament_overrides else None
        declared = _source_materials(requirements, overrides)
        if "" in declared:
            return MATERIAL_UNVERIFIED
        if declared - allowed:
            return MATERIAL_RESTRICTED
        feeds = _feed_materials(model, status, mapping, requirements, options)
    except (AttributeError, KeyError, TypeError, ValueError):
        return MATERIAL_UNVERIFIED
    if feeds is None:
        return MATERIAL_UNVERIFIED
    return MATERIAL_RESTRICTED if feeds - allowed else None


async def set_material_hold(db: AsyncSession, item: PrintQueueItem, reason: str | None) -> None:
    previous = getattr(item, "waiting_reason", None)
    if reason == previous or (reason is None and previous not in MATERIAL_HOLDS):
        return
    query = update(PrintQueueItem).where(
        PrintQueueItem.id == item.id, PrintQueueItem.status == "pending", PrintQueueItem.printer_id == item.printer_id
    )
    if reason is None:
        query = query.where(PrintQueueItem.waiting_reason.in_(MATERIAL_HOLDS))
    await db.execute(query.values(waiting_reason=reason))
    await db.commit()


async def preflight_print_material(db: AsyncSession, item: PrintQueueItem, manager) -> bool:
    allowed = await material_allowlist(db, getattr(item, "created_by_id", None))
    reason = None
    if queue_spool_ids(getattr(item, "filament_overrides", None)) and not await has_selected_spools(
        db, item, manager.get_status(item.printer_id), dispatch_mapping(item)
    ):
        reason = PINNED_SPOOL_UNAVAILABLE
    elif allowed is not None:
        path = await resolve_queue_source_path(db, item)
        plate_id = effective_dispatch_plate_id(item.plate_id, path) if path is not None else item.plate_id
        model = manager.get_model(item.printer_id)
        status = manager.get_status(item.printer_id)
        mapping = dispatch_mapping(item)
        try:
            options = external_feed_options(model, status, mapping, path, plate_id, item.use_ams)
            reason = await _material_hold_reason(allowed, item, path, plate_id, model, status, mapping, options)
        except (AttributeError, KeyError, TypeError, ValueError):
            reason = MATERIAL_UNVERIFIED
    await set_material_hold(db, item, reason)
    return reason is not None


async def final_material_hold(db, item, path, plate_id, model, status, mapping, options) -> str | None:
    owner_id = await queue_owner_id(db, item.id)
    allowed = await material_allowlist(db, owner_id)
    if allowed is None:
        return None
    return await _material_hold_reason(allowed, item, path, plate_id, model, status, mapping, options)
