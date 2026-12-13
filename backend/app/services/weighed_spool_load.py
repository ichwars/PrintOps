"""Reserve one H2C AMS insertion for the local spool selected at SpoolBuddy."""

import asyncio
import logging
import time
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import OwnershipAccess, _api_key_expired, is_auth_enabled
from backend.app.core.database import async_session
from backend.app.core.permissions import Permission
from backend.app.models.api_key import APIKey
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import Printer
from backend.app.models.spool import Spool
from backend.app.models.spool_assignment import SpoolAssignment
from backend.app.models.spoolbuddy_device import SpoolBuddyDevice
from backend.app.models.user import User
from backend.app.schemas.spool import SpoolAssignmentCreate
from backend.app.services.bambu_state import PrinterState
from backend.app.services.drying_ownership import has_drying_reservation, lock_printer_row, printer_operation
from backend.app.services.drying_telemetry import printer_has_active_drying
from backend.app.services.inventory_mode import spoolman_owns_assignments
from backend.app.services.spool_relocation import SpoolAssignmentChecks
from backend.app.services.spool_slot_release import lock_spools
from backend.app.services.weighed_spool_presence import IDLE_STATES, PresenceReport, Slot
from backend.app.utils.printer_models import normalize_printer_model, normalize_printer_model_id

logger = logging.getLogger(__name__)

WAIT_SECONDS = 120
RECEIPT_SECONDS = 300
SETTLE_SECONDS = 1.0
WEIGHED_SECONDS = 180
DEVICE_ONLINE_SECONDS = 30

Status = Literal["waiting", "armed", "settling", "assigning", "assigned", "failed", "cancelled", "expired"]
_ACTIVE = ("waiting", "armed", "settling", "assigning")


def _utc(timestamp: datetime) -> datetime:
    return timestamp.replace(tzinfo=timezone.utc) if timestamp.tzinfo is None else timestamp


def _recent(timestamp: datetime | None, seconds: int) -> bool:
    if timestamp is None:
        return False
    elapsed = datetime.now(timezone.utc) - _utc(timestamp)
    return timedelta() <= elapsed <= timedelta(seconds=seconds)


@dataclass
class Load:
    id: UUID
    device_id: str
    printer_id: int
    spool_id: int
    weighed_at: datetime
    scale_weight: int
    state: PrinterState
    generation: int
    auth_enabled: bool
    user_name: str | None
    user_id: int | None
    key_id: int | None
    expires_at: float
    status: Status = "waiting"
    reason: str | None = None
    latest: PresenceReport | None = None
    selected: Slot | None = None
    ready_at: float | None = None
    claim_revision: int | None = None
    assignment_key: tuple[int, datetime] | None = None
    configured: bool = False
    task: asyncio.Task | None = None

    def response(self) -> dict:
        return {
            "id": self.id,
            "status": self.status,
            "reason": self.reason,
            "remaining_s": max(0, int(self.expires_at - time.monotonic())) if self.status in _ACTIVE else 0,
            "ams_id": self.selected[0] if self.selected is not None else None,
            "tray_id": self.selected[1] if self.selected is not None else None,
            "configured": self.configured,
        }

    def belongs_to(self, device: str, access: OwnershipAccess) -> bool:
        return (
            self.device_id == device
            and self.user_id == (access.user.id if access.user else None)
            and self.key_id == (access.api_key.id if access.api_key else None)
            and access.allows_printer(self.printer_id)
        )


class WeighedSpoolLoads:
    def __init__(self) -> None:
        self.loads: dict[UUID, Load] = {}

    async def create(
        self, db: AsyncSession, device_id: str, printer_id: int, spool_id: int, access: OwnershipAccess
    ) -> Load:
        from backend.app.services.printer_manager import printer_manager

        if not access.allows_printer(printer_id):
            raise HTTPException(404, "Printer not found")
        printer = await db.get(Printer, printer_id)
        device = await db.scalar(select(SpoolBuddyDevice).where(SpoolBuddyDevice.device_id == device_id))
        spool = await db.get(Spool, spool_id)
        if printer is None or device is None or spool is None or spool.archived_at is not None:
            raise HTTPException(404, "Printer, SpoolBuddy device or spool not found")
        if await spoolman_owns_assignments(db):
            raise HTTPException(409, "local_inventory_required")
        model = normalize_printer_model(normalize_printer_model_id(printer.model))
        state = printer_manager.get_status(printer_id)
        if model != "H2C" or state is None or not self._printer_ready(state) or await _printer_reserved(db, printer_id):
            raise HTTPException(409, "printer_not_ready")
        if not device.has_scale or not _recent(device.last_seen, DEVICE_ONLINE_SECONDS):
            raise HTTPException(409, "scale_offline")
        weighed_at, scale_weight = spool.last_weighed_at, spool.last_scale_weight
        if (
            weighed_at is None
            or not scale_weight
            or not spool.weight_locked
            or not _recent(weighed_at, WEIGHED_SECONDS)
        ):
            raise HTTPException(409, "fresh_weight_required")
        if await db.scalar(select(SpoolAssignment.id).where(SpoolAssignment.spool_id == spool_id).limit(1)) is not None:
            raise HTTPException(409, "spool_already_assigned")

        auth_enabled = await is_auth_enabled(db)
        if auth_enabled != (access.user is not None or access.api_key is not None):
            raise HTTPException(403, "Authorization changed")
        now = time.monotonic()
        self.loads = {
            load_id: load
            for load_id, load in self.loads.items()
            if now <= load.expires_at + RECEIPT_SECONDS or load.status in _ACTIVE
        }
        if any(
            load.status in _ACTIVE
            and (load.device_id == device_id or load.printer_id == printer_id or load.spool_id == spool_id)
            for load in self.loads.values()
        ):
            raise HTTPException(409, "load_already_pending")
        load = Load(
            uuid4(),
            device_id,
            printer_id,
            spool_id,
            weighed_at,
            scale_weight,
            state,
            state.connection_generation,
            auth_enabled,
            access.user.username if access.user else None,
            access.user.id if access.user else None,
            access.api_key.id if access.api_key else None,
            now + WAIT_SECONDS,
        )
        self.loads[load.id] = load
        loop = asyncio.get_running_loop()

        def deliver(report: PresenceReport | None) -> None:
            with suppress(RuntimeError):
                loop.call_soon_threadsafe(self.observe, load, report)

        state.weighed_spool_presence.listener = deliver
        load.task = asyncio.create_task(self._run(load))
        return load

    def get(self, device: str, load_id: UUID, access: OwnershipAccess) -> Load:
        load = self.loads.get(load_id)
        if load is None or not load.belongs_to(device, access):
            raise HTTPException(404, "SpoolBuddy load not found")
        return load

    def cancel(self, load: Load) -> None:
        if load.status in ("waiting", "armed", "settling"):
            self._finish(load, "cancelled")

    def observe(self, load: Load, report: PresenceReport | None) -> None:
        if load.status not in _ACTIVE:
            return
        if report is None or report.generation != load.generation:
            self._invalidate(load, "presence_changed")
            return
        previous = load.latest
        load.latest = report
        if previous is None:
            load.status = "armed"
            return
        if previous.slots != report.slots or previous.candidates != report.candidates:
            self._invalidate(load, "presence_changed")
            return

        inserted = report.present - previous.present
        if inserted:
            if load.selected is not None or len(inserted) != 1 or not inserted <= report.candidates:
                self._invalidate(load, "ambiguous_slot")
                return
            load.selected = next(iter(inserted))
            load.status = "settling"

        selected = load.selected
        if selected is not None:
            if selected not in report.present or selected in report.tagged:
                self._invalidate(load, "slot_not_untagged")
            elif selected in report.settled:
                if load.ready_at is None:
                    load.ready_at = time.monotonic() + SETTLE_SECONDS
            else:
                load.ready_at = None

    async def _run(self, load: Load) -> None:
        from backend.app.api.routes.inventory import assign_local_spool
        from backend.app.services.printer_manager import printer_manager

        try:
            while load.status in ("waiting", "armed", "settling"):
                now = time.monotonic()
                if now >= load.expires_at:
                    self._finish(load, "expired")
                    return
                if (
                    load.state.connection_generation != load.generation
                    or printer_manager.get_status(load.printer_id) is not load.state
                    or not self._printer_ready(load.state)
                ):
                    self._finish(load, "failed", "printer_not_ready")
                    return
                if load.selected is not None and load.ready_at is not None and now >= load.ready_at:
                    ams_id, tray_id = load.selected
                    async with async_session() as db:
                        access = await _current_access(db, load)
                        response = await assign_local_spool(
                            SpoolAssignmentCreate(
                                spool_id=load.spool_id, printer_id=load.printer_id, ams_id=ams_id, tray_id=tray_id
                            ),
                            db,
                            access,
                            checks=SpoolAssignmentChecks(
                                claim=lambda: self._claim(db, load),
                                before_commit=lambda assignment: self._before_commit(db, load, assignment),
                                before_preset=lambda assignment: self._before_preset(db, load, assignment),
                                slot_ready=lambda: self._slot_ready(load),
                            ),
                            slot_operation=lambda: printer_operation(db, load.printer_id),
                        )
                    if response.configured or await self._assigned(load):
                        load.configured = response.configured
                        self._finish(load, "assigned")
                    else:
                        self._finish(load, "failed", "assignment_refused")
                    return
                await asyncio.sleep(0.25)
        except Exception:
            # Assignment may already have committed before the preset or notification failed.
            logger.info("SpoolBuddy load %s could not finish normally", load.id, exc_info=True)
            with suppress(SQLAlchemyError):
                if load.status == "assigning" and await self._assigned(load):
                    self._finish(load, "assigned")
                    return
            if load.status in _ACTIVE:
                self._finish(load, "failed", load.reason or "assignment_refused")

    async def _claim(self, db: AsyncSession, load: Load) -> None:
        # The printer mutex is already held. Archive takes only spool row locks.
        spools = await lock_spools(db, [load.spool_id])
        spool = spools[0] if spools else None
        if (
            spool is None
            or spool.archived_at is not None
            or not spool.material.strip()
            or not spool.weight_locked
            or spool.last_weighed_at is None
            or _utc(spool.last_weighed_at) != _utc(load.weighed_at)
            or spool.last_scale_weight != load.scale_weight
        ):
            raise HTTPException(409, "fresh_weight_required")
        if await db.scalar(select(SpoolAssignment.id).where(SpoolAssignment.spool_id == load.spool_id).limit(1)):
            raise HTTPException(409, "spool_already_assigned")
        await self._validate_access_and_availability(db, load)
        load.claim_revision = load.state.weighed_spool_presence.snapshot[0]
        if load.status != "settling" or not self._slot_ready(load):
            raise HTTPException(409, "load_no_longer_ready")
        load.status = "assigning"

    async def _before_commit(self, db: AsyncSession, load: Load, assignment: SpoolAssignment) -> None:
        await self._validate_access_and_availability(db, load)
        if not self._slot_ready(load):
            raise HTTPException(409, "load_no_longer_ready")
        load.assignment_key = (assignment.id, assignment.created_at)

    async def _before_preset(self, db: AsyncSession, load: Load, assignment: SpoolAssignment) -> None:
        # Reacquire the DB locks released by commit. The in-process locks are still held.
        await lock_printer_row(db, load.printer_id)
        spools = await lock_spools(db, [load.spool_id])
        if (
            (assignment.id, assignment.created_at) != load.assignment_key
            or not spools
            or spools[0].archived_at is not None
            or not await self._assignment_exists(db, load)
        ):
            raise HTTPException(409, "assignment_changed")
        await self._validate_access_and_availability(db, load)

    @staticmethod
    async def _validate_access_and_availability(db: AsyncSession, load: Load) -> None:
        if await spoolman_owns_assignments(db):
            raise HTTPException(409, "local_inventory_required")
        if await _printer_reserved(db, load.printer_id):
            raise HTTPException(409, "printer_reserved")
        await _current_access(db, load)

    def _slot_ready(self, load: Load) -> bool:
        from backend.app.services.printer_manager import printer_manager

        revision, report = load.state.weighed_spool_presence.snapshot
        return (
            load.status in ("settling", "assigning")
            and load.reason is None
            and load.claim_revision == revision
            and report is not None
            and report == load.latest
            and report.generation == load.generation
            and load.selected in report.settled
            and load.ready_at is not None
            and load.ready_at <= time.monotonic() < load.expires_at
            and load.state.connection_generation == load.generation
            and printer_manager.get_status(load.printer_id) is load.state
            and self._printer_ready(load.state)
        )

    @staticmethod
    async def _assignment_exists(db: AsyncSession, load: Load) -> bool:
        if load.selected is None or load.assignment_key is None:
            return False
        assignment_id, created_at = load.assignment_key
        return (
            await db.scalar(
                select(SpoolAssignment.id).where(
                    SpoolAssignment.id == assignment_id,
                    SpoolAssignment.created_at == created_at,
                    SpoolAssignment.spool_id == load.spool_id,
                    SpoolAssignment.printer_id == load.printer_id,
                    SpoolAssignment.ams_id == load.selected[0],
                    SpoolAssignment.tray_id == load.selected[1],
                )
            )
            is not None
        )

    async def _assigned(self, load: Load) -> bool:
        async with async_session() as db:
            return await self._assignment_exists(db, load)

    @staticmethod
    def _printer_ready(state: PrinterState) -> bool:
        return (
            state.connected
            and state.state in IDLE_STATES
            and state.weighed_spool_presence.gcode == (state.connection_generation, state.state)
            and not printer_has_active_drying(state)
        )

    def _invalidate(self, load: Load, reason: str) -> None:
        if load.status == "assigning":
            load.reason = reason
        else:
            self._finish(load, "failed", reason)

    @staticmethod
    def _finish(load: Load, status: Status, reason: str | None = None) -> None:
        load.state.weighed_spool_presence.listener = None
        load.status, load.reason = status, reason


async def _printer_reserved(db: AsyncSession, printer_id: int) -> bool:
    if await has_drying_reservation(db, printer_id):
        return True
    claimed = select(PrintQueueItem.id).where(
        PrintQueueItem.printer_id == printer_id,
        (PrintQueueItem.status == "printing")
        | ((PrintQueueItem.status == "pending") & PrintQueueItem.dispatching_at.is_not(None)),
    )
    return await db.scalar(claimed.limit(1)) is not None


async def _current_access(db: AsyncSession, load: Load) -> OwnershipAccess:
    auth_enabled = await is_auth_enabled(db)
    if auth_enabled != load.auth_enabled:
        raise HTTPException(403, "Authorization changed")
    if not auth_enabled:
        return OwnershipAccess(None, True)
    if load.key_id is not None:
        key = await db.get(APIKey, load.key_id, populate_existing=True)
        if (
            key is not None
            and key.enabled
            and key.can_manage_inventory
            and not _api_key_expired(key, datetime.now(timezone.utc))
        ):
            access = OwnershipAccess(None, True, key)
            if access.allows_printer(load.printer_id):
                return access
    elif load.user_id is not None:
        user = await db.get(User, load.user_id, populate_existing=True)
        if (
            user is not None
            and user.username == load.user_name
            and user.is_active
            and user.has_all_permissions(Permission.INVENTORY_UPDATE.value)
        ):
            access = OwnershipAccess(user, True)
            if access.allows_printer(load.printer_id):
                return access
    raise HTTPException(403, "Authorization changed")


weighed_spool_loads = WeighedSpoolLoads()
