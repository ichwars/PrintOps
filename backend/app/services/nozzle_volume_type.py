"""The nozzle flow a slice is cut for: Standard, High Flow or E3D High Flow.

Sliced with profiles, the slicer CLI sets every extruder to Standard unless
``--nozzle-volume-type`` says otherwise. A printer with a High Flow nozzle
fitted then gets a file for a Standard nozzle, slices it with the Standard
speeds, and warns at the start of the print that "the current nozzle setting
does not match the slicing file" (HMS 0500-803C). The same holds for an E3D
High Flow nozzle (``HB``), which both slicers take as a flow of its own.

The flow is read from the printers: H2-series and P2S report the fitted
nozzle's type as a flow code, ``HH01`` (High Flow), ``HS01`` (Standard) or
``HB01`` (E3D High Flow). X1 / P1 report the nozzle material instead, which
says nothing about flow, so they never decide it. The first printer of the
model, by name, whose nozzles all report a flow and match the profile's
nozzle size decides, the same printer the Slice dialog takes its default
from.

Every doubt returns ``None``/``False``: an unreadable profile, a nozzle that
does not state its flow or size, a dual-nozzle profile whose extruders cannot
be matched to the printer's nozzles, and a nozzle-rack printer (H2C) whose
fitted nozzle changes during the print. A caller that gets ``None`` slices
exactly as before, for Standard.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.printer import Printer
from backend.app.services.nozzle_fit import profile_extruders
from backend.app.services.printer_manager import printer_manager
from backend.app.utils.printer_models import canonical_printer_model

logger = logging.getLogger(__name__)

STANDARD = "Standard"
HIGH_FLOW = "High Flow"
E3D_HIGH_FLOW = "E3D High Flow"

NOZZLE_VOLUME_TYPES = (STANDARD, HIGH_FLOW, E3D_HIGH_FLOW)

# A rack or tool changer swaps the hotend during the print, so the nozzle
# fitted now is not the one every part prints with. Short names only: the
# internal codes are resolved first, so an N10 is the H3C it reports as.
_MULTI_HOTEND_MODELS = frozenset({"H2C", "H3C", "O1C", "O1C2"})


def _model_key(model: str | None) -> str:
    key = (canonical_printer_model(model) or "").strip().upper().replace(" ", "").replace("-", "")
    return key[len("BAMBULAB") :] if key.startswith("BAMBULAB") else key


def derives_flow_from_rack(model: str | None) -> bool:
    """Whether the model's flow comes from its hotend rack, not from one list.

    An H2C's six and an H3C's nine hotends each print with their own flow,
    which the sidecar reads from the rack (#709) and prefers over a per-extruder
    ``nozzleVolumeType``. Sending one list would override that, so these models
    send none — whether the rack is complete or not, and whoever asked for a
    flow.
    """
    from backend.app.services.filament_map import is_nozzle_rack_model

    return is_nozzle_rack_model(model) or _model_key(model) in _MULTI_HOTEND_MODELS


@dataclass(frozen=True, slots=True)
class FittedNozzle:
    """One nozzle as the printer reports it. ``extruder_id`` is the MQTT id."""

    extruder_id: int
    diameter: str | None
    flow: str | None  # STANDARD, HIGH_FLOW, E3D_HIGH_FLOW, or None when the printer does not say


def flow_of(nozzle_type: object) -> str | None:
    """The flow a reported nozzle type names, or None for a material or nothing."""
    code = str(nozzle_type or "").strip().upper()[:2]
    if code == "HH":
        return HIGH_FLOW
    if code == "HS":
        return STANDARD
    if code == "HB":
        return E3D_HIGH_FLOW
    return None


# PrintOps' ``PrinterState.nozzles`` is ordered [left, right], while the MQTT
# extruder ids (as in ``physical_extruder_map``) are the other way round: 1 is
# the left nozzle, 0 the right/main one. A single-nozzle printer has only the
# profile's one extruder, id 0.
_STATE_INDEX_TO_EXTRUDER_ID = (1, 0)


def fitted_nozzles(status: object, nozzle_count: int) -> list[FittedNozzle]:
    """The nozzles a printer has fitted, from its live status.

    ``status.nozzles`` always has two entries, so a single-nozzle printer's
    second one is ignored. ``extruder_id`` is the MQTT id.
    """
    nozzles = getattr(status, "nozzles", None) or []
    out: list[FittedNozzle] = []
    for state_index, nozzle in enumerate(nozzles[: max(1, nozzle_count)]):
        if nozzle_count <= 1:
            extruder_id = 0
        else:
            extruder_id = _STATE_INDEX_TO_EXTRUDER_ID[state_index] if state_index < 2 else state_index
        diameter = str(getattr(nozzle, "nozzle_diameter", "") or "").strip() or None
        out.append(FittedNozzle(extruder_id, diameter, flow_of(getattr(nozzle, "nozzle_type", None))))
    return out


def _same_size(a: object, b: object) -> bool:
    try:
        return abs(float(str(a)) - float(str(b))) < 1e-6
    except (TypeError, ValueError):
        return False


def plan_nozzle_volume_type(
    printer_json: str, nozzles: Sequence[FittedNozzle], model: str | None = None
) -> list[str] | None:
    """One flow per slicer extruder for this profile, read from ``nozzles``.

    ``model`` lets a stock ``inherits`` stub take its extruder count from the
    printer model (``nozzle_fit.profile_extruders``). ``None`` when the
    profile cannot be read, or when any extruder's nozzle does not report a
    flow or is not the size the profile is for: a 0.4 High Flow nozzle says
    nothing about a job sliced for 0.6.
    """
    extruders = profile_extruders(printer_json, model)
    if not extruders:
        return None
    by_id = {n.extruder_id: n for n in nozzles}
    flows: list[str] = []
    for size, mqtt_id in extruders:
        nozzle = by_id.get(mqtt_id)
        if nozzle is None or nozzle.flow is None or not _same_size(nozzle.diameter, size):
            return None
        flows.append(nozzle.flow)
    return flows


def _model_names(model: str, raw_model: str | None) -> list[str]:
    """Every spelling a printer row may store for this model: short name, raw input, codes."""
    from backend.app.utils.printer_models import PRINTER_MODEL_ID_MAP

    names = {model.lower(), str(raw_model or "").strip().lower()}
    names.update(code.lower() for code, name in PRINTER_MODEL_ID_MAP.items() if name == model)
    names.discard("")
    return sorted(names)


async def auto_nozzle_volume_type(
    db: AsyncSession,
    *,
    target_model: str | None,
    printer_json: str,
    allows: Callable[[int], bool],
) -> list[str] | None:
    """The flows of the first connected printer of the model that states them.

    ``allows`` is the caller's printer scope, narrowed to the target printer
    when the caller names one. Never raises: anything that stops this leaves
    the slice as it was, Standard.
    """
    from backend.app.utils.printer_models import supports_nozzle_flow_type

    if target_model is None or not supports_nozzle_flow_type(target_model):
        return None
    # A rack machine (H2C) or tool changer (H3C) changes hotends during the
    # print, so the nozzle on an extruder now is not the one each part prints
    # with.
    if derives_flow_from_rack(target_model):
        return None

    try:
        model = canonical_printer_model(target_model) or target_model
        query = (
            select(Printer)
            .where(func.lower(Printer.model).in_(_model_names(model, target_model)))
            .where(Printer.is_active == True)  # noqa: E712
            .order_by(Printer.name)
        )
        for printer in (await db.execute(query)).scalars().all():
            if not allows(printer.id):
                continue
            status = printer_manager.get_status(printer.id)
            if status is None or not status.connected:
                continue
            flows = plan_nozzle_volume_type(printer_json, fitted_nozzles(status, printer.nozzle_count), model)
            if flows:
                logger.info("Nozzle flow %s from printer %s", ",".join(flows), printer.id)
                return flows
    except Exception as exc:
        logger.warning("Nozzle flow not read from the printers, slicing as Standard: %s", exc)
    return None


def expected_nozzle_volume_type(requested: Sequence[str] | None, profile_json: str | None) -> list[str] | None:
    """The flow a slice result must carry, given the request and its profile.

    ``requested`` wins: a caller that names a flow overrides the machine
    profile's own ``nozzle_volume_type``. Without a request, an imported
    Orca High Flow machine profile keeps its declared flow, which the slicer
    writes into the result itself. ``None`` means the result is not checked.
    """
    if requested:
        return list(requested)
    if not profile_json:
        return None
    try:
        profile = json.loads(profile_json)
    except (TypeError, ValueError):
        return None
    if not isinstance(profile, dict):
        return None
    declared = profile.get("nozzle_volume_type")
    if isinstance(declared, str):
        declared = [declared]
    if not isinstance(declared, list) or not declared:
        return None
    names = [str(value) for value in declared if str(value) in NOZZLE_VOLUME_TYPES]
    return names if len(names) == len(declared) else None
