"""Manager for smart plug automation and delayed turn-off."""

import asyncio
import logging
import time
from datetime import date, datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.tasks import spawn_background_task
from backend.app.services.drying_ownership import has_drying_reservation, printer_operation
from backend.app.services.drying_telemetry import invalidate_drying_availability, printer_has_active_drying
from backend.app.services.homeassistant import homeassistant_service
from backend.app.services.preheat_ownership import preheat_ownership
from backend.app.services.printer_manager import printer_manager
from backend.app.services.rest_smart_plug import rest_smart_plug_service
from backend.app.services.smart_plug_selection import can_be_switched, is_script_plug
from backend.app.services.smart_plug_telemetry import SmartPlugTelemetry
from backend.app.services.tasmota import tasmota_service
from backend.app.utils.local_time import next_local_hour, to_naive_utc, utcnow_naive
from backend.app.utils.minute_clock import minutes_since_last_check, seconds_to_next_minute

if TYPE_CHECKING:
    from backend.app.models.smart_plug import SmartPlug

logger = logging.getLogger(__name__)
_SCRIPT_SWITCH_GRACE = 120.0


class SmartPlugManager:
    """Manages smart plug automation and delayed turn-off."""

    def __init__(self):
        self._pending_off: dict[int, asyncio.Task] = {}  # plug_id -> task
        self._loop: asyncio.AbstractEventLoop | None = None
        self._scheduler_task: asyncio.Task | None = None
        self._snapshot_task: asyncio.Task | None = None
        self._telemetry_task: asyncio.Task | None = None
        self._telemetry = SmartPlugTelemetry()
        self._last_schedule_check: dict[tuple[int, bool], date] = {}
        self._last_schedule_scan: datetime | None = None
        self._last_power_scripts: dict[int, tuple[bool, float]] = {}

    @staticmethod
    def _power_off_blocked(printer_id: int | None) -> bool:
        return bool(
            printer_id is not None
            and (preheat_ownership.blocks_power_off(printer_id) or printer_manager.is_print_active(printer_id))
        )

    @staticmethod
    def _cooldown_temperature(printer_id: int, source: str) -> float | None:
        if source == "bed":
            return printer_manager.get_cooldown_bed_temperature(printer_id)
        if source == "nozzle":
            return printer_manager.get_cooldown_nozzle_temperature(printer_id)
        return None

    def _is_cool(self, printer_id: int | None, source: str, threshold: int | None) -> bool:
        if threshold is None:
            return True
        temperature = self._cooldown_temperature(printer_id, source) if printer_id is not None else None
        return temperature is not None and temperature < threshold

    async def _turn_off_if_safe(
        self,
        service,
        plug,
        printer_id: int | None,
        controls_printer_power=True,
        db=None,
        *,
        temp_threshold: int | None = None,
        temp_source: str = "nozzle",
    ) -> bool:
        if self._power_off_blocked(printer_id) or printer_id in preheat_ownership.power_off_in_progress:
            return False
        if not printer_id or not controls_printer_power:
            if getattr(plug, "id", None) is not None and await self.is_mqtt_meter(plug.id, db):
                return False
            if (
                self._power_off_blocked(printer_id)
                or printer_id in preheat_ownership.power_off_in_progress
                or not self._is_cool(printer_id, temp_source, temp_threshold)
            ):
                return False
            with preheat_ownership.power_off_window(printer_id):
                return await service.turn_off(plug)
        if db is None:
            from backend.app.core.database import async_session

            async with async_session() as session:
                result = await self._turn_off_if_safe(
                    service,
                    plug,
                    printer_id,
                    controls_printer_power,
                    session,
                    temp_threshold=temp_threshold,
                    temp_source=temp_source,
                )
                await session.commit()
                return result
        async with printer_operation(db, printer_id):
            if (
                await has_drying_reservation(db, printer_id)
                or (getattr(plug, "id", None) is not None and await self.is_mqtt_meter(plug.id, db))
                or self._power_off_blocked(printer_id)
                or printer_has_active_drying(printer_manager.get_status(printer_id))
                or printer_id in preheat_ownership.power_off_in_progress
            ):
                logger.info("Deferring power-off: drying or heater ownership reserves printer %s", printer_id)
                return False
            if not self._is_cool(printer_id, temp_source, temp_threshold):
                return False
            # Exclude heater acquisition while the hardware service awaits its reply.
            with preheat_ownership.power_off_window(printer_id):
                try:
                    result = await service.turn_off(plug)
                finally:
                    state = printer_manager.get_status(printer_id)
                    if getattr(state, "drying_telemetry", None) is not None:
                        invalidate_drying_availability(state)
                await db.commit()
            return result

    async def is_mqtt_meter(self, plug_id: int, db: AsyncSession | None = None) -> bool:
        """Check the persisted type before a delayed or previously selected switch."""
        from backend.app.core.database import async_session
        from backend.app.models.smart_plug import SmartPlug

        statement = select(SmartPlug.plug_type).where(SmartPlug.id == plug_id)
        if db is not None:
            return (await db.scalar(statement)) == "mqtt"
        async with async_session() as session:
            return (await session.scalar(statement)) == "mqtt"

    async def get_service_for_plug(self, plug: "SmartPlug", db: AsyncSession | None = None):
        """Get the appropriate service for the plug type.

        For HA plugs, configures the service with current settings from DB.
        """
        if plug.plug_type == "homeassistant":
            # Configure HA service with current settings
            await self._configure_ha_service(db)
            return homeassistant_service
        if plug.plug_type == "rest":
            return rest_smart_plug_service
        if plug.plug_type == "mqtt":
            raise ValueError("MQTT plugs are monitor-only")
        return tasmota_service

    async def turn_on_plug(self, plug: "SmartPlug", db: AsyncSession, *, service=None) -> bool:
        if service is None:
            service = await self.get_service_for_plug(plug, db)
        if await self.is_mqtt_meter(plug.id, db):
            return False
        return await service.turn_on(plug)

    async def on_plug_switched(
        self, plug: "SmartPlug", on: bool, db: AsyncSession, *, automatic: bool, run_scripts: bool = True
    ) -> None:
        """Publish successful switch commands and run scripts linked to printer power."""
        if is_script_plug(plug):
            return
        printer_id = plug.printer_id
        run_linked = False
        if run_scripts and printer_id is not None and plug.controls_printer_power:
            now = time.monotonic()
            previous = self._last_power_scripts.get(printer_id)
            run_linked = (
                not automatic or previous is None or previous[0] != on or now - previous[1] >= _SCRIPT_SWITCH_GRACE
            )
            if run_linked:
                self._last_power_scripts[printer_id] = (on, now)
        await self._publish_switch(plug, on, db)
        if run_linked:
            await self._run_linked_scripts(printer_id, on, db)

    async def _publish_switch(self, plug: "SmartPlug", on: bool, db: AsyncSession) -> None:
        from backend.app.models.printer import Printer
        from backend.app.services.mqtt_relay import mqtt_relay

        if not mqtt_relay.enabled or not mqtt_relay.connected:
            return
        try:
            printer_name = None
            if plug.printer_id is not None:
                printer_name = await db.scalar(select(Printer.name).where(Printer.id == plug.printer_id))
            await mqtt_relay.on_smart_plug_state(
                plug_id=plug.id,
                plug_name=plug.name,
                state="on" if on else "off",
                printer_id=plug.printer_id,
                printer_name=printer_name,
            )
        except Exception:
            logger.debug("Could not publish state for plug %s", plug.id, exc_info=True)

    async def _run_linked_scripts(self, printer_id: int, on: bool, db: AsyncSession) -> None:
        try:
            plugs = await self._get_plugs_for_printer(printer_id, db)
        except Exception:
            logger.warning("Could not find power scripts for printer %s", printer_id, exc_info=True)
            return
        for plug in plugs:
            if not plug.enabled or not is_script_plug(plug) or not (plug.auto_on if on else plug.auto_off):
                continue
            try:
                if not await self.turn_on_plug(plug, db):
                    logger.warning("Could not run power script %s", plug.id)
            except Exception:
                logger.warning("Could not run power script %s", plug.id, exc_info=True)

    async def _configure_ha_service(self, db: AsyncSession | None = None):
        """Configure the HA service with URL and token from settings."""
        from backend.app.api.routes.settings import get_homeassistant_settings

        try:
            if db:
                # Use provided session
                ha_settings = await get_homeassistant_settings(db)
            else:
                # Create new session
                from backend.app.core.database import async_session

                async with async_session() as session:
                    ha_settings = await get_homeassistant_settings(session)

            homeassistant_service.configure(ha_settings["ha_url"], ha_settings["ha_token"])
        except Exception as e:
            logger.warning("Failed to configure HA service: %s", e)

    def set_event_loop(self, loop: asyncio.AbstractEventLoop):
        """Set the event loop for async operations."""
        self._loop = loop

    def start_scheduler(self):
        """Start the background scheduler for time-based plug control."""
        if self._scheduler_task is None:
            self._scheduler_task = asyncio.create_task(self._schedule_loop())
            logger.info("Smart plug scheduler started")
        if self._snapshot_task is None:
            self._snapshot_task = asyncio.create_task(self._snapshot_loop())
            logger.info("Smart plug energy snapshot loop started")
        if self._telemetry_task is None:
            self._telemetry_task = asyncio.create_task(self._telemetry.run(self))

    def stop_scheduler(self):
        """Stop the background scheduler."""
        if self._scheduler_task:
            self._scheduler_task.cancel()
            self._scheduler_task = None
            logger.info("Smart plug scheduler stopped")
        if self._snapshot_task:
            self._snapshot_task.cancel()
            self._snapshot_task = None
            logger.info("Smart plug energy snapshot loop stopped")
        if self._telemetry_task is not None:
            self._telemetry_task.cancel()
            self._telemetry_task = None

    async def _schedule_loop(self):
        """Background loop that checks scheduled on/off times every minute."""
        while True:
            try:
                await self._check_schedules()
            except Exception as e:
                logger.error("Error in schedule check: %s", e)

            # Sleep to the next minute boundary; the check catches up any minute it missed.
            await asyncio.sleep(seconds_to_next_minute(datetime.now()))

    async def _snapshot_loop(self):
        """Background loop that captures each plug's lifetime energy counter hourly.

        Powers date-range queries in "total consumption" energy mode (#941). Takes
        a snapshot shortly after startup so the first bucket isn't empty, then
        every hour.
        """
        # Short warm-up delay so other services finish booting; still gives us
        # an initial snapshot well before the first hour mark.
        await asyncio.sleep(30)
        while True:
            try:
                await self._capture_energy_snapshots()
            except Exception as e:
                logger.error("Error in energy snapshot capture: %s", e)
            now_utc = datetime.now(timezone.utc)
            sleep_until = next_local_hour(now_utc)
            sleep_for = max(60.0, (sleep_until - now_utc).total_seconds())
            await asyncio.sleep(sleep_for)

    async def _capture_energy_snapshots(self):
        """Capture one energy snapshot row per plug with a usable lifetime counter."""
        from backend.app.core.database import async_session
        from backend.app.models.smart_plug import SmartPlug
        from backend.app.models.smart_plug_energy_snapshot import SmartPlugEnergySnapshot

        async with async_session() as db:
            plugs_result = await db.execute(select(SmartPlug).where(SmartPlug.enabled.is_(True)))
            plugs = list(plugs_result.scalars().all())
            if not plugs:
                return

            now = utcnow_naive()
            captured = 0
            for plug in plugs:
                # MQTT plugs only publish a "today" counter that resets at midnight —
                # they can never feed cumulative snapshots, so skip them outright to
                # avoid a noisy tasmota-service fallback attempt on an IP-less plug.
                if plug.plug_type == "mqtt":
                    continue
                try:
                    service = await self.get_service_for_plug(plug, db)
                    energy = await service.get_energy(plug)
                except Exception as e:
                    logger.debug("Snapshot: failed to read energy from plug %s: %s", plug.id, e)
                    continue
                if not energy:
                    continue
                lifetime = energy.get("total")
                if lifetime is None:
                    # MQTT / REST plugs that only expose "today" can't be used for
                    # cumulative snapshots — skip them.
                    continue
                db.add(
                    SmartPlugEnergySnapshot(
                        plug_id=plug.id,
                        recorded_at=now,
                        lifetime_kwh=float(lifetime),
                    )
                )
                captured += 1

            if captured:
                await db.commit()
                logger.info("Captured %d energy snapshot(s)", captured)

    async def _check_schedules(self):
        """Check all plugs for the scheduled minutes since the last check."""
        from backend.app.core.database import async_session
        from backend.app.models.smart_plug import SmartPlug

        current = datetime.now()
        minutes = minutes_since_last_check(self._last_schedule_scan, current)
        self._last_schedule_scan = current
        if not minutes:
            return

        async with async_session() as db:
            result = await db.execute(
                select(SmartPlug).where(
                    SmartPlug.enabled.is_(True),
                    SmartPlug.schedule_enabled.is_(True),
                )
            )
            plugs = result.scalars().all()
            switched = []

            for plug in plugs:
                if plug.plug_type == "mqtt":
                    continue
                due = [
                    minute
                    for minute in minutes
                    if minute.strftime("%H:%M") in (plug.schedule_on_time, plug.schedule_off_time)
                ]
                if not due:
                    continue
                service = await self.get_service_for_plug(plug, db)

                # Caught-up minutes are handled oldest first, so an on/off pair
                # keeps its scheduled order. Each minute carries its own date:
                # the day marker must not move a 23:59 switch to the next day.
                for minute in due:
                    at, day = minute.strftime("%H:%M"), minute.date()
                    if plug.schedule_on_time == at:
                        if self._last_schedule_check.get((plug.id, True)) != day:
                            logger.info("Schedule: Turning on plug '%s' at %s", plug.name, at)
                            if await self.turn_on_plug(plug, db, service=service):
                                plug.last_state = "ON"
                                plug.last_checked = utcnow_naive()
                                self._last_schedule_check[plug.id, True] = day
                                switched.append((plug, True))

                    if plug.schedule_off_time == at and not self._power_off_blocked(plug.printer_id):
                        if self._last_schedule_check.get((plug.id, False)) != day:
                            logger.info("Schedule: Turning off plug '%s' at %s", plug.name, at)
                            success = await self._turn_off_if_safe(
                                service, plug, plug.printer_id, plug.controls_printer_power, db
                            )
                            if success:
                                plug.last_state = "OFF"
                                plug.last_checked = utcnow_naive()
                                self._last_schedule_check[plug.id, False] = day
                                switched.append((plug, False))
                                # Mark printer offline only if this plug feeds printer power.
                                if plug.printer_id and plug.controls_printer_power:
                                    printer_manager.mark_printer_offline(plug.printer_id)

            await db.commit()
            for plug, on in switched:
                await self.on_plug_switched(plug, on, db, automatic=True)

    async def _get_plugs_for_printer(self, printer_id: int, db: AsyncSession) -> list["SmartPlug"]:
        """Get all smart plugs linked to a printer for automation control."""
        from backend.app.models.smart_plug import SmartPlug

        result = await db.execute(select(SmartPlug).where(SmartPlug.printer_id == printer_id))
        return list(result.scalars().all())

    async def on_print_start(self, printer_id: int, db: AsyncSession):
        """Called when a print starts - turn on all plugs linked to this printer."""
        plugs = await self._get_plugs_for_printer(printer_id, db)

        if not plugs:
            return

        switched = []
        for plug in plugs:
            if not plug.enabled:
                logger.debug("Smart plug '%s' is disabled, skipping auto-on", plug.name)
                continue

            # Cancel any pending off task FIRST — a re-print must abort a
            # scheduled auto-off regardless of the plug's auto_on setting
            # (#1890). Previously this lived behind the auto_on gate, so a plug
            # with auto_on disabled kept its pending off and cut power mid-print.
            self._cancel_pending_off(plug.id)

            if plug.plug_type == "mqtt":
                continue
            if not plug.auto_on:
                logger.debug("Smart plug '%s' auto_on is disabled", plug.name)
                continue

            # Turn on the plug
            logger.info("Print started on printer %s, turning on plug '%s'", printer_id, plug.name)
            try:
                if await self.turn_on_plug(plug, db):
                    plug.last_state = "ON"
                    plug.last_checked = utcnow_naive()
                    plug.auto_off_executed = False  # Reset flag when turning on
                    switched.append(plug)
            except Exception as e:
                logger.warning("Failed to turn on plug '%s' for printer %s: %s", plug.name, printer_id, e)

        await db.commit()
        for plug in switched:
            await self.on_plug_switched(plug, True, db, automatic=True, run_scripts=False)

    async def on_print_complete(self, printer_id: int, status: str, db: AsyncSession):
        """Called when a print completes - schedule turn off for all plugs linked to this printer.

        Only triggers auto-off on successful completion (status='completed').
        Failed prints keep the printer powered on for user investigation.
        """
        # Only auto-off on successful completion, not on failures
        if status != "completed":
            logger.info(
                "Print on printer %s ended with status '%s', skipping auto-off to allow investigation",
                printer_id,
                status,
            )
            return

        plugs = await self._get_plugs_for_printer(printer_id, db)

        if not plugs:
            return

        for plug in plugs:
            if not plug.enabled:
                logger.debug("Smart plug '%s' is disabled, skipping auto-off", plug.name)
                continue

            if not plug.auto_off:
                logger.debug("Smart plug '%s' auto_off is disabled", plug.name)
                continue

            if not can_be_switched(plug):
                continue

            logger.info(
                "Print completed successfully on printer %s, scheduling turn-off for plug '%s'",
                printer_id,
                plug.name,
            )

            self._schedule_off_per_mode(plug, printer_id)

    def _schedule_off_per_mode(self, plug: "SmartPlug", printer_id: int):
        """Schedule an auto-off using the plug's configured off strategy.

        Honours the per-plug ``off_delay_mode`` — ``time`` waits
        ``off_delay_minutes``; ``temperature`` waits until the nozzle drops
        below ``off_temp_threshold`` or the bed below ``off_bed_temp_threshold``,
        depending on ``off_temp_source`` (#1890 — the queue/scheduler auto-off
        paths used to hardcode 50°C / 600s and ignore these settings). Both
        branches register a cancellable task in ``_pending_off``, so a re-print
        cancels the pending off via :meth:`on_print_start`.
        """
        if plug.off_delay_mode == "temperature":
            self._schedule_temp_based_off(plug, printer_id, plug.off_temp_threshold)
        else:
            # Default / "time": also the safe fallback for any unexpected value.
            self._schedule_delayed_off(plug, printer_id, plug.off_delay_minutes * 60)

    async def schedule_off_after_queue_job(self, printer_id: int, db: AsyncSession):
        """Schedule auto-off for a printer after a queue job that opted in.

        The print-queue "auto off after this job" toggle (`auto_off_after`) is
        a per-job override, independent of the plug's global ``auto_off`` flag —
        so unlike :meth:`on_print_complete` this does NOT gate on ``plug.auto_off``.
        It still honours ``enabled`` and the ability to switch off, and uses each plug's configured off
        strategy via :meth:`_schedule_off_per_mode`. Replaces the three inline
        ``wait_for_cooldown(50°C, 600s)`` blocks that ignored plug settings,
        fired on the cooldown *timeout* regardless of print state, and could not
        be cancelled by a re-print (#1890).
        """
        plugs = await self._get_plugs_for_printer(printer_id, db)
        for plug in plugs:
            if not plug.enabled:
                logger.debug("Smart plug '%s' is disabled, skipping queue auto-off", plug.name)
                continue
            if not can_be_switched(plug):
                continue
            logger.info(
                "Queue job finished on printer %s, scheduling turn-off for plug '%s'",
                printer_id,
                plug.name,
            )
            self._schedule_off_per_mode(plug, printer_id)

    async def on_drying_complete(self, printer_id: int, db: AsyncSession):
        """Schedule turn-off for plugs flagged ``auto_off_after_drying`` when
        an AMS drying cycle finishes on this printer (#1349).

        Mirrors :meth:`on_print_complete` but uses the drying-specific
        toggle and delay. Iterates every plug linked to the printer and
        fires only on the ones the user has opted-in via the per-plug
        toggle. Always uses the time-delay branch — temperature-based
        cooldown is about the printer's hotend, which isn't meaningful
        after a drying cycle (AMS chamber is the thing that's hot, and
        PrintOps doesn't track its temperature).
        """
        plugs = await self._get_plugs_for_printer(printer_id, db)
        if not plugs:
            return

        for plug in plugs:
            if not plug.enabled:
                logger.debug("Smart plug '%s' is disabled, skipping drying auto-off", plug.name)
                continue

            if not plug.auto_off_after_drying:
                logger.debug("Smart plug '%s' auto_off_after_drying is disabled, skipping", plug.name)
                continue

            if not can_be_switched(plug):
                continue

            logger.info(
                "Drying completed on printer %s, scheduling turn-off for plug '%s' in %d min",
                printer_id,
                plug.name,
                plug.off_delay_after_drying_minutes,
            )
            self._schedule_delayed_off(plug, printer_id, plug.off_delay_after_drying_minutes * 60)

    def _schedule_delayed_off(self, plug: "SmartPlug", printer_id: int, delay_seconds: int):
        """Schedule turn-off after delay."""
        # Cancel any existing task for this plug
        self._cancel_pending_off(plug.id)

        logger.info("Scheduling turn-off for plug '%s' in %s seconds", plug.name, delay_seconds)

        # Mark as pending in database (survives restarts)
        spawn_background_task(self._mark_auto_off_pending(plug.id, True), name=f"plug-auto-off-pending-{plug.id}")

        task = asyncio.create_task(
            self._delayed_off(
                plug.id,
                plug.plug_type,
                plug.ip_address,
                plug.ha_entity_id,
                plug.username,
                plug.password,
                printer_id,
                delay_seconds,
                controls_printer_power=plug.controls_printer_power,
                rest_off_url=plug.rest_off_url if plug.plug_type == "rest" else None,
                rest_off_body=plug.rest_off_body if plug.plug_type == "rest" else None,
                rest_method=plug.rest_method if plug.plug_type == "rest" else None,
                rest_headers=plug.rest_headers if plug.plug_type == "rest" else None,
            )
        )
        self._pending_off[plug.id] = task

    async def _delayed_off(
        self,
        plug_id: int,
        plug_type: str,
        ip_address: str | None,
        ha_entity_id: str | None,
        username: str | None,
        password: str | None,
        printer_id: int,
        delay_seconds: int,
        *,
        controls_printer_power: bool = True,
        rest_off_url: str | None = None,
        rest_off_body: str | None = None,
        rest_method: str | None = None,
        rest_headers: str | None = None,
    ):
        """Wait and turn off."""
        try:
            await asyncio.sleep(delay_seconds)
            if controls_printer_power:
                await self._wait_for_drying(printer_id, delay_seconds)

            # #1890: never cut power while a print is loaded / running. The
            # delay fires unconditionally after N minutes, so if the user
            # re-started (or reprinted) in the meantime, the printer is active
            # again — skip the off and clear the pending flag rather than
            # killing the print mid-way.
            if self._power_off_blocked(printer_id):
                logger.info(
                    "Skipping auto-off for plug %s: printer %s is printing or has preheat ownership (state=%s)",
                    plug_id,
                    printer_id,
                    getattr(printer_manager.get_status(printer_id), "state", "unknown"),
                )
                await self._mark_auto_off_pending(plug_id, False)
                return

            if await self.is_mqtt_meter(plug_id):
                return

            # Create a minimal plug-like object for the service
            class PlugInfo:
                def __init__(self):
                    self.id = plug_id
                    self.plug_type = plug_type
                    self.ip_address = ip_address
                    self.ha_entity_id = ha_entity_id
                    self.username = username
                    self.password = password
                    self.name = f"plug_{plug_id}"
                    # REST fields
                    self.rest_off_url = rest_off_url
                    self.rest_off_body = rest_off_body
                    self.rest_method = rest_method
                    self.rest_headers = rest_headers

            plug_info = PlugInfo()
            service = await self.get_service_for_plug(plug_info)
            if self._power_off_blocked(printer_id):
                await self._mark_auto_off_pending(plug_id, False)
                return
            success = await self._turn_off_if_safe(service, plug_info, printer_id, controls_printer_power)

            if success:
                logger.info("Turned off plug %s after time delay", plug_id)
                await self._mark_auto_off_executed(plug_id)
                if controls_printer_power:
                    printer_manager.mark_printer_offline(printer_id)

        except asyncio.CancelledError:
            logger.debug("Delayed turn-off cancelled for plug %s", plug_id)
        finally:
            if self._pending_off.get(plug_id) is asyncio.current_task():
                self._pending_off.pop(plug_id, None)

    @staticmethod
    async def _wait_for_drying(printer_id: int, after_seconds: int) -> None:
        while printer_has_active_drying(printer_manager.get_status(printer_id)):
            while printer_has_active_drying(printer_manager.get_status(printer_id)):
                await asyncio.sleep(30)
            if after_seconds > 0:
                await asyncio.sleep(after_seconds)

    def _schedule_temp_based_off(self, plug: "SmartPlug", printer_id: int, temp_threshold: int):
        """Monitor temperature and turn off when below threshold."""
        # Cancel any existing task for this plug
        self._cancel_pending_off(plug.id)

        temp_source = plug.off_temp_source or "nozzle"
        if temp_source == "bed":
            temp_threshold = plug.off_bed_temp_threshold
        logger.info(
            "Scheduling temperature-based turn-off for plug '%s' (%s threshold: %s°C)",
            plug.name,
            temp_source,
            temp_threshold,
        )

        # Mark as pending in database (survives restarts)
        spawn_background_task(self._mark_auto_off_pending(plug.id, True), name=f"plug-auto-off-pending-{plug.id}")

        task = asyncio.create_task(
            self._temp_based_off(
                plug.id,
                plug.plug_type,
                plug.ip_address,
                plug.ha_entity_id,
                plug.username,
                plug.password,
                printer_id,
                temp_threshold,
                temp_source=temp_source,
                controls_printer_power=plug.controls_printer_power,
                rest_off_url=plug.rest_off_url if plug.plug_type == "rest" else None,
                rest_off_body=plug.rest_off_body if plug.plug_type == "rest" else None,
                rest_method=plug.rest_method if plug.plug_type == "rest" else None,
                rest_headers=plug.rest_headers if plug.plug_type == "rest" else None,
            )
        )
        self._pending_off[plug.id] = task

    async def _temp_based_off(
        self,
        plug_id: int,
        plug_type: str,
        ip_address: str | None,
        ha_entity_id: str | None,
        username: str | None,
        password: str | None,
        printer_id: int,
        temp_threshold: int,
        *,
        temp_source: str = "nozzle",
        controls_printer_power: bool = True,
        rest_off_url: str | None = None,
        rest_off_body: str | None = None,
        rest_method: str | None = None,
        rest_headers: str | None = None,
    ):
        """Poll temperature until below threshold, then turn off.

        Nozzle mode checks both nozzles on dual-extruder printers.
        """
        try:
            check_interval = 10  # seconds
            max_wait = 3600  # 1 hour max
            elapsed = 0

            while elapsed < max_wait:
                temperature = self._cooldown_temperature(printer_id, temp_source)

                if temperature is not None:
                    logger.info(
                        "Temp check plug %s: %s=%s°C, threshold=%s°C",
                        plug_id,
                        temp_source,
                        temperature,
                        temp_threshold,
                    )
                    if temperature < temp_threshold:
                        # #1890: the nozzle can dip below the threshold between
                        # a finished print and a fresh one starting (e.g. a
                        # touchscreen reprint during the PREPARE/heating phase).
                        # Guard the turn-off so we never cut power on a loaded
                        # print; keep polling until it's genuinely idle again.
                        if preheat_ownership.blocks_power_off(printer_id) or printer_manager.is_print_active(
                            printer_id
                        ):
                            logger.info(
                                "Deferring temp-based auto-off for plug %s: printer %s is printing or has preheat ownership (state=%s)",
                                plug_id,
                                printer_id,
                                getattr(printer_manager.get_status(printer_id), "state", "unknown"),
                            )
                            await asyncio.sleep(check_interval)
                            elapsed += check_interval
                            continue

                        if await self.is_mqtt_meter(plug_id):
                            return
                        if controls_printer_power:
                            await self._wait_for_drying(printer_id, 0)
                            if self._power_off_blocked(printer_id):
                                await asyncio.sleep(check_interval)
                                elapsed += check_interval
                                continue

                        # The selected temperature is below its threshold.
                        class PlugInfo:
                            def __init__(self):
                                self.id = plug_id
                                self.plug_type = plug_type
                                self.ip_address = ip_address
                                self.ha_entity_id = ha_entity_id
                                self.username = username
                                self.password = password
                                self.name = f"plug_{plug_id}"
                                # REST fields
                                self.rest_off_url = rest_off_url
                                self.rest_off_body = rest_off_body
                                self.rest_method = rest_method
                                self.rest_headers = rest_headers

                        plug_info = PlugInfo()
                        service = await self.get_service_for_plug(plug_info)
                        # Drying and resolving the switch may outlast the first temperature sample.
                        temperature = self._cooldown_temperature(printer_id, temp_source)
                        if temperature is None or temperature >= temp_threshold or self._power_off_blocked(printer_id):
                            await asyncio.sleep(check_interval)
                            elapsed += check_interval
                            continue
                        success = await self._turn_off_if_safe(
                            service,
                            plug_info,
                            printer_id,
                            controls_printer_power,
                            temp_threshold=temp_threshold,
                            temp_source=temp_source,
                        )
                        if success:
                            logger.info(
                                "Turned off plug %s after %s temperature dropped to %s°C (threshold: %s°C)",
                                plug_id,
                                temp_source,
                                temperature,
                                temp_threshold,
                            )
                            await self._mark_auto_off_executed(plug_id)
                            if controls_printer_power:
                                printer_manager.mark_printer_offline(printer_id)
                        elif not self._is_cool(printer_id, temp_source, temp_threshold):
                            await asyncio.sleep(check_interval)
                            elapsed += check_interval
                            continue

                        break

                await asyncio.sleep(check_interval)
                elapsed += check_interval

            if elapsed >= max_wait:
                logger.warning("Temperature-based turn-off timed out for plug %s after %ss", plug_id, max_wait)

        except asyncio.CancelledError:
            logger.debug("Temperature-based turn-off cancelled for plug %s", plug_id)
        finally:
            if self._pending_off.get(plug_id) is asyncio.current_task():
                self._pending_off.pop(plug_id, None)

    async def _mark_auto_off_pending(self, plug_id: int, pending: bool):
        """Mark a plug as having a pending auto-off (survives restarts)."""
        try:
            from backend.app.core.database import async_session
            from backend.app.models.smart_plug import SmartPlug

            async with async_session() as db:
                statement = update(SmartPlug).where(SmartPlug.id == plug_id)
                if pending:
                    statement = statement.where(SmartPlug.plug_type != "mqtt")
                await db.execute(
                    statement.values(
                        auto_off_pending=pending,
                        auto_off_pending_since=utcnow_naive() if pending else None,
                    )
                )
                await db.commit()
        except Exception as e:
            logger.warning("Failed to update plug %s pending state: %s", plug_id, e)

    async def _mark_auto_off_executed(self, plug_id: int):
        """Disable auto-off after it was executed (one-shot behavior unless persistent)."""
        try:
            from backend.app.core.database import async_session
            from backend.app.models.smart_plug import SmartPlug

            async with async_session() as db:
                result = await db.execute(select(SmartPlug).where(SmartPlug.id == plug_id))
                plug = result.scalar_one_or_none()
                if plug:
                    if not plug.auto_off_persistent:
                        plug.auto_off = False  # Disable auto-off (one-shot behavior)
                    plug.auto_off_executed = False  # Reset the flag
                    plug.auto_off_pending = False  # Clear pending state
                    plug.auto_off_pending_since = None
                    plug.last_state = "OFF"
                    plug.last_checked = utcnow_naive()
                    await db.commit()
                    await self.on_plug_switched(plug, False, db, automatic=True)
                    if plug.auto_off_persistent:
                        logger.info("Auto-off executed for plug %s (persistent, stays enabled)", plug_id)
                    else:
                        logger.info("Auto-off executed and disabled for plug %s", plug_id)
        except Exception as e:
            logger.warning("Failed to update plug %s after auto-off: %s", plug_id, e)

    def _cancel_pending_off(self, plug_id: int):
        """Cancel any pending off task for this plug."""
        if plug_id in self._pending_off:
            logger.debug("Cancelling pending turn-off for plug %s", plug_id)
            self._pending_off[plug_id].cancel()
            del self._pending_off[plug_id]
            # Clear pending state in database
            spawn_background_task(self._mark_auto_off_pending(plug_id, False), name=f"plug-auto-off-pending-{plug_id}")

    def cancel_pending_off(self, plug_id: int):
        """Cancel any pending off task for this plug."""
        self._cancel_pending_off(plug_id)

    def forget_plug(self, plug_id: int) -> None:
        self._last_schedule_check.pop((plug_id, True), None)
        self._last_schedule_check.pop((plug_id, False), None)
        task = self._pending_off.pop(plug_id, None)
        if task is not None:
            task.cancel()

    def cancel_all_pending(self):
        """Cancel all pending turn-off tasks."""
        for plug_id in list(self._pending_off.keys()):
            self._cancel_pending_off(plug_id)

    async def resume_pending_auto_offs(self):
        """Resume any pending auto-offs that were interrupted by a restart.

        Called on startup to check for plugs that had auto-off pending but
        never completed (e.g., due to service restart).
        """
        try:
            from backend.app.core.database import async_session
            from backend.app.models.smart_plug import SmartPlug

            async with async_session() as db:
                # Find all plugs with pending auto-off
                result = await db.execute(
                    select(SmartPlug).where(
                        SmartPlug.auto_off_pending.is_(True),
                        SmartPlug.printer_id.isnot(None),
                    )
                )
                pending_plugs = result.scalars().all()

                for plug in pending_plugs:
                    printer_id = plug.printer_id
                    if printer_id is None:
                        continue
                    if plug.plug_type == "mqtt":
                        plug.auto_off_pending = False
                        plug.auto_off_pending_since = None
                        await db.commit()
                        continue

                    # Check how long it's been pending (timeout after 2 hours)
                    if plug.auto_off_pending_since:
                        pending_since = plug.auto_off_pending_since
                        pending_since_utc = to_naive_utc(pending_since).replace(tzinfo=timezone.utc)
                        elapsed = (datetime.now(timezone.utc) - pending_since_utc).total_seconds()
                        if elapsed > 7200:  # 2 hours
                            logger.warning(
                                f"Auto-off for plug '{plug.name}' was pending for {elapsed / 60:.0f} minutes, "
                                f"clearing stale pending state"
                            )
                            plug.auto_off_pending = False
                            plug.auto_off_pending_since = None
                            await db.commit()
                            continue

                    logger.info("Resuming pending auto-off for plug '%s' (printer %s)", plug.name, printer_id)

                    # #1890: never resume a power-off onto a live print. If the
                    # printer started a new print during the downtime, the stale
                    # pending off must be dropped, not executed — same guard the
                    # live off-executors use.
                    if preheat_ownership.blocks_power_off(printer_id) or printer_manager.is_print_active(printer_id):
                        logger.info(
                            "Not resuming auto-off for plug '%s': printer %s is printing or has preheat ownership (state=%s); clearing pending",
                            plug.name,
                            printer_id,
                            getattr(printer_manager.get_status(printer_id), "state", "unknown"),
                        )
                        plug.auto_off_pending = False
                        plug.auto_off_pending_since = None
                        await db.commit()
                        continue

                    # Resume the appropriate off mode
                    if plug.off_delay_mode == "temperature":
                        self._schedule_temp_based_off(plug, printer_id, plug.off_temp_threshold)
                    elif plug.controls_printer_power and printer_has_active_drying(
                        printer_manager.get_status(printer_id)
                    ):
                        self._schedule_delayed_off(plug, printer_id, plug.off_delay_minutes * 60)
                    else:
                        # For time mode, just turn off immediately since delay already passed
                        logger.info("Time-based auto-off was pending, turning off plug '%s' now", plug.name)

                        service = await self.get_service_for_plug(plug, db)
                        if self._power_off_blocked(printer_id):
                            plug.auto_off_pending = False
                            plug.auto_off_pending_since = None
                            await db.commit()
                            continue
                        success = await self._turn_off_if_safe(
                            service, plug, printer_id, plug.controls_printer_power, db
                        )
                        if success:
                            await self._mark_auto_off_executed(plug.id)
                            if plug.controls_printer_power:
                                printer_manager.mark_printer_offline(printer_id)

                if pending_plugs:
                    logger.info("Resumed %s pending auto-off(s)", len(pending_plugs))

        except Exception as e:
            logger.warning("Failed to resume pending auto-offs: %s", e)


# Global singleton
smart_plug_manager = SmartPlugManager()
