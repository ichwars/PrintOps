"""Hotend-rack discovery for Bambu Studio profile-driven slices (#709)."""

from __future__ import annotations

import json
import logging
import math
import re
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.printer import Printer
from backend.app.services.printer_manager import printer_manager
from backend.app.utils.printer_models import (
    PRINTER_MODEL_ID_MAP,
    is_hotend_rack_model,
    normalize_printer_model,
    normalize_printer_model_id,
)

logger = logging.getLogger(__name__)

STANDARD = "Standard"
HIGH_FLOW = "High Flow"

_MOUNTED_NOZZLE_ID = 0
_RACK_NOZZLE_ID_BASE = 16
_RACK_HOTEND_TYPES = {
    "S": STANDARD,
    "H": HIGH_FLOW,
    "E": HIGH_FLOW,
    "U": "TPU High Flow",
    "T": "TPU285",
    "B": "E3D High Flow",
}


@dataclass(frozen=True, slots=True)
class HotendRack:
    """The hotends of one toolchanger, in rack-position order."""

    volume_types: tuple[str, ...]
    diameters: tuple[str, ...]


def _rack_size(printer_json: str) -> int | None:
    """Read the single extruder's hotend count from a resolved printer profile."""
    try:
        profile = json.loads(printer_json)
        counts = profile.get("extruder_max_nozzle_count")
    except (ValueError, TypeError, AttributeError, RecursionError):
        return None
    if not isinstance(counts, list) or len(counts) != 1:
        return None
    try:
        size = int(str(counts[0]))
    except (ValueError, TypeError):
        return None
    return size if size > 1 else None


def hotend_rack(status: object, size: int | None = None) -> HotendRack | None:
    """Return a completely reported rack, or None when any position is unclear.

    Docked hotends use IDs 16 + position. The hotend on the toolhead reports
    ID 0 and its home position in ``addr_id``. Missing positions, unknown type
    codes and invalid diameters invalidate the whole rack rather than risking
    a filament being assigned to the wrong hotend.
    """
    try:
        entries = getattr(status, "nozzle_rack", None) or []
        if not isinstance(entries, (list, tuple)):
            return None
        by_position: dict[int, dict] = {}
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            nozzle_id = entry.get("id")
            addr_id = entry.get("addr_id")
            if type(nozzle_id) is int and nozzle_id == _MOUNTED_NOZZLE_ID and type(addr_id) is int and addr_id >= 0:
                by_position[addr_id] = entry
            elif type(nozzle_id) is int and nozzle_id >= _RACK_NOZZLE_ID_BASE:
                by_position.setdefault(nozzle_id - _RACK_NOZZLE_ID_BASE, entry)

        if size is None:
            size = max(by_position, default=-1) + 1
        if type(size) is not int or size < 2:
            return None

        types: list[str] = []
        diameters: list[str] = []
        for position in range(size):
            entry = by_position.get(position)
            if entry is None:
                return None
            code = str(entry.get("type") or "").strip().upper()
            volume_type = _RACK_HOTEND_TYPES.get(code[1:2])
            diameter = str(entry.get("diameter") or "").strip()
            if volume_type is None or not re.fullmatch(r"\d+(?:\.\d+)?", diameter):
                return None
            numeric_diameter = float(diameter)
            if not math.isfinite(numeric_diameter) or numeric_diameter <= 0:
                return None
            types.append(volume_type)
            diameters.append(diameter)
        return HotendRack(tuple(types), tuple(diameters))
    except Exception as exc:
        logger.warning("Hotend rack report could not be read; slicing for one hotend: %s", exc)
        return None


async def auto_hotend_rack(
    db: AsyncSession,
    *,
    target_model: str | None,
    printer_json: str,
    allows: Callable[[int], bool],
) -> HotendRack | None:
    """Return the first complete rack among allowed, connected target printers.

    Telemetry and database failures leave the slice unchanged. A profile stub
    without ``extruder_max_nozzle_count`` uses the positions reported by the
    printer instead.
    """
    if not is_hotend_rack_model(target_model):
        return None
    size = _rack_size(printer_json)
    try:
        model = normalize_printer_model(target_model) or str(target_model)
        model = normalize_printer_model_id(model) or model
        model_names = {model.lower(), str(target_model).lower()}
        model_names.update(code.lower() for code, name in PRINTER_MODEL_ID_MAP.items() if name == model)
        query = (
            select(Printer)
            .where(func.lower(Printer.model).in_(sorted(model_names)))
            .where(Printer.is_active.is_(True))
            .order_by(Printer.name)
        )
        for printer in (await db.execute(query)).scalars().all():
            if not allows(printer.id):
                continue
            status = printer_manager.get_status(printer.id)
            if status is None or not getattr(status, "connected", False):
                continue
            rack = hotend_rack(status, size)
            if rack is not None:
                logger.info("Hotend rack %s from printer %s", ",".join(rack.volume_types), printer.id)
                return rack
    except Exception as exc:
        logger.warning("Hotend rack not read from the printers, slicing for one hotend: %s", exc)
    return None
