"""Resolve a queue slot's configured inventory spool against fresh RFID evidence."""

import json

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.permissions import Permission
from backend.app.models.settings import Settings
from backend.app.models.spool import Spool
from backend.app.utils.tag_normalization import normalize_tag_uid, normalize_tray_uuid

PINNED_SPOOL_UNAVAILABLE = "pinned_spool_unavailable"


def queue_spool_ids(overrides: str | list | None) -> dict[int, int]:
    if isinstance(overrides, str):
        try:
            overrides = json.loads(overrides)
        except ValueError:
            return {}
    if not isinstance(overrides, list):
        return {}
    return {
        item["slot_id"]: item["inventory_spool_id"]
        for item in overrides
        if isinstance(item, dict)
        and type(item.get("slot_id")) is int
        and type(item.get("inventory_spool_id")) is int
        and item["slot_id"] > 0
        and item["inventory_spool_id"] > 0
    }


def spool_identity(values: tuple[str | None, str | None]) -> tuple[str, str]:
    uuid, uid = normalize_tray_uuid(values[0]), normalize_tag_uid(values[1])
    return uuid if len(uuid) == 32 and uuid.strip("0") else "", uid if len(uid) == 16 and uid.strip("0") else ""


async def _spool_identities(db: AsyncSession, spool_ids) -> dict[int, tuple[str, str]]:
    rows = await db.execute(
        select(Spool.id, Spool.tray_uuid, Spool.tag_uid).where(Spool.id.in_(spool_ids), Spool.archived_at.is_(None))
    )
    return {row.id: spool_identity((row.tray_uuid, row.tag_uid)) for row in rows}


async def require_queue_spool_selection(db, user, overrides, *, supported: bool) -> None:
    if not overrides or not any(isinstance(item, dict) and "inventory_spool_id" in item for item in overrides):
        return
    selected = queue_spool_ids(overrides)
    claimed_count = sum(isinstance(item, dict) and "inventory_spool_id" in item for item in overrides)
    if not supported or len(selected) != claimed_count or len(set(selected.values())) != len(selected):
        raise HTTPException(422, "Choose one distinct inventory spool per slot for a model queue job using AMS")
    if user is not None and not user.has_permission(Permission.INVENTORY_READ.value):
        raise HTTPException(403, "Inventory access is required to choose a spool")
    mode = await db.scalar(select(Settings.value).where(Settings.key == "spoolman_enabled"))
    if (mode or "").lower() == "true":
        raise HTTPException(422, "Selecting a specific spool requires local inventory")
    identities = await _spool_identities(db, set(selected.values()))
    if any(not any(identities.get(spool_id, ("", ""))) for spool_id in selected.values()):
        raise HTTPException(422, "The selected spool needs an active readable RFID tag in local inventory")


def _same_spool(needed: tuple[str, str], observed: tuple[str, str]) -> bool:
    comparable = [want == actual for want, actual in zip(needed, observed, strict=True) if want and actual]
    return bool(comparable) and all(comparable)


async def identify_queue_spools(db, status, loaded, selected):
    if not selected or status is None or not status.connected or not loaded:
        return {}
    evidence = getattr(status, "material_feed_evidence", None)
    if evidence is None:
        return {}
    report = evidence.ams
    identities = await _spool_identities(db, set(selected.values()))
    found: dict[int, list[int]] = {}
    for tray in loaded:
        if tray.get("is_external"):
            continue
        identifiers = report.get_identity(status.connection_generation, tray["ams_id"], tray["tray_id"])
        if identifiers is None:
            continue
        observed = spool_identity(identifiers)
        matching = [spool_id for spool_id, identity in identities.items() if _same_spool(identity, observed)]
        if len(matching) == 1:
            found.setdefault(matching[0], []).append(tray["global_tray_id"])
    return {trays[0]: spool_id for spool_id, trays in found.items() if len(trays) == 1}


async def has_selected_spools(db, item, status, mapping):
    selected = queue_spool_ids(getattr(item, "filament_overrides", None))
    if not selected:
        return True
    if item.use_ams is False or not mapping:
        return False

    from backend.app.services.printer_filaments import build_loaded_filaments

    loaded = build_loaded_filaments(status, lambda color: color) if status and status.connected else []
    at_tray = await identify_queue_spools(db, status, loaded, selected)
    return all(
        slot <= len(mapping) and at_tray.get(mapping[slot - 1]) == spool_id for slot, spool_id in selected.items()
    )
