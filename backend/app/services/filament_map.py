"""Plan the one filament map a slice needs: loaded side (#4074), nozzle size (#729).

The slicer's ``filamentMap`` names the 1-based extruder each filament prints
from. Without it the CLI picks the sides itself: Bambu Studio puts every
filament on extruder 1, OrcaSlicer spreads them over both. Two things therefore
decide the map here, and only one of them applies per slice:

* A dual-nozzle printer whose two extruders are a nozzle rack (the H2C mounts
  the nozzle a part needs from its dock). Which side a single-filament slice
  prints from is not a size decision there but a question of where the spool is
  loaded, so the map follows the live spool report (#4074).
* Every other dual-nozzle printer (H2D, X2D) can carry two nozzle sizes. When
  only one side has the profile's size, every filament belongs on that side,
  even when that is the slicer's own default: left to itself OrcaSlicer may
  still choose the other side (#4054, #729).

``plan_filament_map`` is the single entry point for both, so callers hold one
map variable and apply one fallback rule. The map is derived from printer
telemetry the caller is allowed to read: only printers in the caller's scope,
narrowed to the target printer when the caller names one. Every doubt returns
``None``, which leaves the slice byte-identical to one without a map, and a
slice whose plate the user mapped by hand keeps that map instead.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.permissions import Permission
from backend.app.core.row_visibility import RowVisibility
from backend.app.models.printer import Printer
from backend.app.services.ams_slot_presence import spool_present, tray_for_slot
from backend.app.services.printer_filaments import build_loaded_filaments
from backend.app.services.printer_manager import printer_manager
from backend.app.utils.filament_types import printer_filament_type, support_filament_type
from backend.app.utils.printer_models import (
    PRINTER_MODEL_ID_MAP,
    PRINTER_MODEL_MAP,
    normalize_printer_model,
    normalize_printer_model_id,
)

logger = logging.getLogger(__name__)

# The extruder every filament prints from when no map is given ("1 1").
HOME_EXTRUDER = 1
# The other slicer extruder.
AUX_EXTRUDER = 2

# ``physical_extruder_map`` of every Bambu dual-nozzle profile without a
# nozzle rack: slicer extruder 1 is MQTT id 1 (left), extruder 2 is id 0
# (right). A stock preset arrives as an ``inherits`` stub without the key.
DEFAULT_PHYSICAL_EXTRUDER_MAP = ("1", "0")

# Models whose dual extruders are a nozzle rack (the H2C mounts the nozzle a
# part needs from its dock). No one fitted nozzle is the job's, so the size
# map must not be derived from the live nozzle report there; the loaded side
# decides instead (#4074).
NOZZLE_RACK_MODELS = frozenset({"H2C", "O1C", "O1C2"})

_KNOWN_MODELS = frozenset(PRINTER_MODEL_MAP.values()) | frozenset(PRINTER_MODEL_ID_MAP.values())
_HEX_COLOUR = re.compile(r"[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?")
_MATERIAL_EQUIVALENTS = {"PA12-CF": "PA-CF", "PAHT-CF": "PA-CF"}


def slice_printer_scope(visibility: RowVisibility) -> set[int] | None:
    """Return the telemetry scope only when the caller may read printers.

    ``None`` means every printer (the caller has ``printers:read`` and no row
    restriction); an empty set means none, so a slice by a caller without that
    permission never reads printer telemetry. ``RowVisibility.printer_ids``
    already intersects the user's grants with the API key's printer ids.
    """
    if not visibility.has_permission(Permission.PRINTERS_READ):
        return set()
    return visibility.printer_ids


def _first(value: object) -> object:
    return value[0] if isinstance(value, (list, tuple)) and value else value


def _profile(raw: str) -> dict:
    try:
        value = json.loads(raw)
    except (json.JSONDecodeError, TypeError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _model_name(model: str | None) -> str | None:
    """Canonical model code of a profile name, model field or parent name."""
    if not model:
        return None
    cleaned = model.strip()
    if cleaned.startswith("# "):
        cleaned = cleaned[2:].strip()
    cleaned = re.sub(r"\s+0\.\d+\s+nozzle$", "", cleaned, flags=re.IGNORECASE)
    normalized = normalize_printer_model(cleaned) or cleaned
    return normalize_printer_model_id(normalized) or normalized


def printer_profile_model(printer_json: str) -> str | None:
    """The model a resolved printer profile is for, renamed profiles included.

    A stock preset states ``printer_model``. A user's renamed copy states only
    its own ``name`` and the system preset in ``inherits``, so every one of
    ``printer_model``, ``printer_settings_id``, ``name`` and ``inherits`` is
    read, in that order, and the first known model wins — a renamed H2C stays
    an H2C, and a deliberately renamed P1S is not mistaken for its parent.
    """
    profile = _profile(printer_json)
    if not profile:
        return None
    declared = _first(profile.get("printer_model"))
    for key in ("printer_model", "printer_settings_id", "name", "inherits"):
        value = _first(profile.get(key))
        resolved = _model_name(value if isinstance(value, str) else None)
        if resolved and resolved in _KNOWN_MODELS:
            return resolved
    return _model_name(declared if isinstance(declared, str) else None)


def is_nozzle_rack_model(model: str | None) -> bool:
    """Whether this model's two extruders are a nozzle rack instead of two sides."""
    if not isinstance(model, str) or not model.strip():
        return False
    key = normalize_printer_model_id(model.strip().upper()) or model
    return key.strip().upper().replace(" ", "").replace("-", "") in NOZZLE_RACK_MODELS


def _canonical_material(value: str) -> str:
    material = printer_filament_type(value).strip().upper()
    return _MATERIAL_EQUIVALENTS.get(material, material)


def _profile_material(profile: dict) -> str | None:
    name = profile.get("name") or profile.get("inherits")
    name = name if isinstance(name, str) else None
    declared = _first(profile.get("filament_type"))
    raw = declared if isinstance(declared, str) and declared.strip() else name
    if raw is None or not raw.strip():
        return None
    filament_id = _first(profile.get("filament_id"))
    filament_id = filament_id if isinstance(filament_id, str) else None
    return _canonical_material(support_filament_type(raw.strip(), filament_id, name)) or None


def _spool_material(spool: dict) -> str | None:
    raw = spool.get("type")
    if not isinstance(raw, str) or not raw.strip():
        return None
    tray_info_idx = spool.get("tray_info_idx")
    tray_info_idx = tray_info_idx if isinstance(tray_info_idx, str) else None
    sub_brands = spool.get("tray_sub_brands")
    sub_brands = sub_brands if isinstance(sub_brands, str) else None
    return _canonical_material(support_filament_type(raw.strip(), tray_info_idx, sub_brands)) or None


def _rgb(value: object) -> str | None:
    value = _first(value)
    if not isinstance(value, str):
        return None
    digits = value.strip().removeprefix("#")
    if not _HEX_COLOUR.fullmatch(digits):
        return None
    if digits.lower() == "00000000":
        return "#00000000"
    return f"#{digits[:6].lower()}"


def _normalize_color(value: object) -> str:
    if not isinstance(value, str) or not value:
        return "#808080"
    return value if value.startswith("#") else f"#{value}"


def loaded_side(
    printer_json: str,
    filament_jsons: list[str],
    loaded_spools: list[dict],
    used_slots: set[int] | None = None,
) -> int | None:
    """Return the one unambiguous 1-based slicer extruder, or ``None``."""
    profile = _profile(printer_json)
    if not profile:
        return None
    nozzles = profile.get("nozzle_diameter")
    if isinstance(nozzles, list) and len(nozzles) < 2:
        return None
    physical = profile.get("physical_extruder_map") or list(DEFAULT_PHYSICAL_EXTRUDER_MAP)
    if not isinstance(physical, list) or len(physical) != 2:
        return None
    try:
        side_of_mqtt = {int(mqtt_id): side for side, mqtt_id in enumerate(physical, start=1)}
    except (TypeError, ValueError):
        return None

    printing = [index for index in range(len(filament_jsons)) if used_slots is None or index + 1 in used_slots]
    if len(printing) != 1:
        return None
    filament = _profile(filament_jsons[printing[0]])
    wanted = (_profile_material(filament), _rgb(filament.get("filament_colour")))
    if None in wanted:
        return None

    sides = set()
    for spool in loaded_spools:
        if not isinstance(spool, dict) or (_spool_material(spool), _rgb(spool.get("color"))) != wanted:
            continue
        raw_extruder_id = spool.get("extruder_id")
        if raw_extruder_id is None:
            sides.add(None)
            continue
        try:
            mqtt_id = int(raw_extruder_id)
        except (TypeError, ValueError):
            sides.add(None)
            continue
        sides.add(side_of_mqtt.get(mqtt_id))
    if len(sides) != 1 or None in sides:
        return None
    return sides.pop()


async def loaded_filaments(
    db: AsyncSession,
    target_model: str,
    *,
    allows: Callable[[int], bool],
) -> list[dict]:
    """Read loaded spools from connected, active rack printers allowed to the caller."""
    if not is_nozzle_rack_model(target_model):
        return []
    result = await db.execute(select(Printer).where(Printer.is_active.is_(True)).order_by(Printer.name, Printer.id))
    loaded = []
    for printer in result.scalars().all():
        if not is_nozzle_rack_model(printer.model) or not allows(printer.id):
            continue
        status = printer_manager.get_status(printer.id)
        if status is None or not getattr(status, "connected", False):
            continue
        spools = build_loaded_filaments(status, _normalize_color)
        for spool in spools:
            if spool.get("is_external"):
                tray_id = spool.get("global_tray_id")
                if isinstance(tray_id, int) and not isinstance(tray_id, bool):
                    spool["extruder_id"] = 255 - tray_id
                loaded.append(spool)
                continue
            ams_id = spool.get("ams_id")
            tray_id = spool.get("tray_id")
            if isinstance(ams_id, int) and isinstance(tray_id, int):
                raw_tray = tray_for_slot(status.raw_data, ams_id, tray_id)
                if spool_present(raw_tray) is False:
                    continue
            loaded.append(spool)
    return loaded


async def auto_loaded_side(
    db: AsyncSession,
    *,
    target_model: str | None,
    printer_json: str,
    filament_jsons: list[str],
    allows: Callable[[int], bool],
    used_slots: set[int] | None = None,
) -> int | None:
    """Plan the loaded rack side without ever blocking the slice on telemetry errors."""
    if target_model is None or not is_nozzle_rack_model(target_model):
        return None
    try:
        loaded = await loaded_filaments(db, target_model, allows=allows)
        return loaded_side(printer_json, filament_jsons, loaded, used_slots)
    except Exception as exc:
        logger.warning("Loaded rack side unavailable; keeping the slicer default: %s", exc)
        return None


def _map_with_side(filament_count: int, index: int, side: int) -> list[int]:
    """Every filament on the home extruder, the printing one on ``side``."""
    out = [HOME_EXTRUDER] * filament_count
    out[index] = side
    return out


async def plan_filament_map(
    db: AsyncSession,
    *,
    target_model: str | None,
    printer_json: str,
    filament_jsons: list[str],
    allows: Callable[[int], bool],
    used_slots: set[int] | None = None,
) -> list[int] | None:
    """The one map for this slice, or ``None`` to leave the slicer's default.

    ``target_model`` is the profile's model as a fallback when the resolved
    profile names none. ``allows`` decides which printers' telemetry may be
    read; it is narrowed to the target printer by the caller. ``used_slots``
    are the 1-based slots the plate prints with, ``None`` for all of them
    (a slice-all over plates whose use differs must never be narrowed to one
    plate's choice).
    """
    count = len(filament_jsons)
    if count < 1:
        return None
    model = printer_profile_model(printer_json) or target_model
    if is_nozzle_rack_model(model):
        side = await auto_loaded_side(
            db,
            target_model=model,
            printer_json=printer_json,
            filament_jsons=filament_jsons,
            allows=allows,
            used_slots=used_slots,
        )
        printing = [index for index in range(count) if used_slots is None or index + 1 in used_slots]
        if side is None or side == HOME_EXTRUDER or len(printing) != 1:
            return None
        logger.info("Filament map from the loaded spool: %s on side %d", printing[0] + 1, side)
        return _map_with_side(count, printing[0], side)

    # The nozzle-size fit reads the fitted nozzles of every printer the slice
    # may print on, so it needs the printers database, not just the profile.
    # Imported here: ``nozzle_fit`` reads this module's constants at import.
    from backend.app.services.nozzle_fit import fit_for_printers, fitted_nozzles_for

    printers = await fitted_nozzles_for(db, target_model=model, allows=allows)
    if not printers:
        return None
    planned = fit_for_printers(printer_json, None, count, printers, model=model, used_slots=used_slots)
    if planned is not None:
        logger.info(
            "Filament map from the nozzle sizes of %s: %s",
            ", ".join(name for name, _ in printers),
            planned,
        )
    return planned
