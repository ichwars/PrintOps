"""Resume pending local assignments on the next live X1C AMS report."""

from collections.abc import Callable
from functools import partial

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from backend.app.core.database import async_session
from backend.app.models.spool import Spool
from backend.app.models.spool_assignment import SpoolAssignment
from backend.app.services.ams_assignment_lock import get_ams_assignment_lock
from backend.app.services.ams_slot_presence import spool_present
from backend.app.services.bambu_ams_telemetry import _mqtt_int
from backend.app.services.drying_telemetry import printer_has_active_drying
from backend.app.services.inventory_mode import spoolman_owns_assignments
from backend.app.services.spool_assignment_cloud import assignment_preset_user
from backend.app.services.spool_assignment_tray import assignment_tray
from backend.app.services.weighed_spool_presence import IDLE_STATES

Slot = tuple[int, int]


def _explicitly_untagged(tray: dict) -> bool:
    tags = (tray.get("tag_uid"), tray.get("tray_uuid"))
    return all(isinstance(tag, str) and not tag.strip().strip("0") for tag in tags)


def _observed_slots(ams: dict) -> set[Slot]:
    raw_mask = ams.get("tray_exist_bits")
    try:
        mask = raw_mask if type(raw_mask) is int else int(str(raw_mask), 16)
    except ValueError:
        return set()
    units = ams.get("ams")
    if mask <= 0 or not isinstance(units, list):
        return set()
    slots = set()
    for unit in units:
        ams_id = _mqtt_int(unit.get("id")) if isinstance(unit, dict) else None
        if ams_id is None or ams_id not in range(4) or not isinstance(unit.get("tray"), list):
            continue
        for tray in unit["tray"]:
            tray_id = _mqtt_int(tray.get("id")) if isinstance(tray, dict) else None
            if (
                tray_id is not None
                and tray_id in range(4)
                and mask & (1 << (ams_id * 4 + tray_id))
                and str(tray.get("tray_type") or "").strip()
                and _explicitly_untagged(tray)
            ):
                slots.add((ams_id, tray_id))
    return slots


class LocalAmsReconnect:
    def __init__(self, replay: Callable[[int, set[Slot]], None]) -> None:
        self.replay = replay
        self.generation = 0
        self.seen: set[Slot] = set()

    def capture(self, state, report: dict) -> set[Slot]:
        """Use explicit tray fields before the MQTT client merges its cache."""
        generation = state.connection_generation
        if generation != self.generation:
            self.generation = generation
            self.seen.clear()
        ams = report.get("ams")
        if report.get("command") not in (None, "push_status") or not isinstance(ams, dict):
            return set()
        gcode = state.weighed_spool_presence.gcode
        if gcode not in ((generation, mode) for mode in IDLE_STATES):
            return set()
        slots = _observed_slots(ams) - self.seen
        self.seen.update(slots)
        return slots

    def allows(self, state, slot: Slot) -> bool:
        tray = assignment_tray(state, *slot)
        return (
            state.connection_generation == self.generation
            and slot in self.seen
            and tray is not None
            and _explicitly_untagged(tray)
        )


async def replay_local_ams_assignments(printer_id: int, client, generation: int, slots: set[Slot]) -> None:
    from backend.app.api.routes.inventory import apply_spool_to_slot_via_mqtt
    from backend.app.services.printer_manager import printer_manager

    state = client.state

    def ready(ams_id: int, tray_id: int) -> bool:
        tray = assignment_tray(state, ams_id, tray_id)
        return (
            printer_manager.get_client(printer_id) is client
            and state.connected
            and state.connection_generation == generation
            and state.state in IDLE_STATES
            and state.weighed_spool_presence.gcode == (generation, state.state)
            and not printer_has_active_drying(state)
            and tray is not None
            and spool_present(tray) is True
            and _explicitly_untagged(tray)
        )

    async with get_ams_assignment_lock(printer_id), async_session() as db:
        if await spoolman_owns_assignments(db):
            return
        assignments = await db.scalars(
            select(SpoolAssignment)
            .where(SpoolAssignment.printer_id == printer_id)
            .options(selectinload(SpoolAssignment.spool).selectinload(Spool.k_profiles))
        )
        for assignment in assignments:
            ams_id, tray_id = assignment.ams_id, assignment.tray_id
            if (ams_id, tray_id) not in slots or (assignment.fingerprint_type or "").strip():
                continue
            tray = assignment_tray(state, ams_id, tray_id)
            if (
                tray is None
                or not ready(ams_id, tray_id)
                or assignment.spool is None
                or assignment.spool.archived_at is not None
            ):
                continue
            await apply_spool_to_slot_via_mqtt(
                db=db,
                current_user=await assignment_preset_user(db, assignment),
                orca_generic_fallback=False,
                spool=assignment.spool,
                printer_id=printer_id,
                ams_id=ams_id,
                tray_id=tray_id,
                current_tray_info_idx=tray.get("tray_info_idx", ""),
                current_tray_type=tray.get("tray_type", ""),
                current_tray_sub_brands=tray.get("tray_sub_brands", ""),
                assignment=assignment,
                before_send=partial(ready, ams_id, tray_id),
            )
        await db.commit()
