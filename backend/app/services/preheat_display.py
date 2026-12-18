"""In-flight preheat status owned by the active queue job."""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from backend.app.schemas.preheat_status import QueuePreheatStatus


def _ends_at(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


@dataclass(slots=True)
class _ActivePreheat:
    printer_id: int
    item_id: int
    status: QueuePreheatStatus
    finish_requested: asyncio.Event = field(default_factory=asyncio.Event)

    async def wait(self, seconds: int | float) -> None:
        if self.finish_requested.is_set():
            return
        timer = asyncio.create_task(asyncio.sleep(seconds))
        signal = asyncio.create_task(self.finish_requested.wait())
        try:
            completed, _ = await asyncio.wait((timer, signal), return_when=asyncio.FIRST_COMPLETED)
            if timer in completed:
                await timer
        finally:
            timer.cancel()
            signal.cancel()
            await asyncio.gather(timer, signal, return_exceptions=True)

    def set_soak(self, seconds: int, timed_out: bool) -> None:
        self.status = QueuePreheatStatus(
            stage="soak",
            bed_target=self.status.bed_target,
            chamber_target=self.status.chamber_target,
            ends_at=_ends_at(seconds),
            timed_out=timed_out,
        )
        broadcast_preheat(self.printer_id)


_active: dict[int, _ActivePreheat] = {}


def preheat_for_printer(printer_id: int | None) -> QueuePreheatStatus | None:
    record = _active.get(printer_id) if printer_id is not None else None
    return record.status if record else None


def serialized_preheat_for_printer(printer_id: int | None) -> dict | None:
    status = preheat_for_printer(printer_id)
    return status.model_dump() if status else None


def _for_queue_item(item_id: int) -> _ActivePreheat | None:
    return next((record for record in _active.values() if record.item_id == item_id), None)


def preheat_for_queue_item(item_id: int) -> QueuePreheatStatus | None:
    record = _for_queue_item(item_id)
    return record.status if record else None


def active_preheat_printer_id(item_id: int) -> int | None:
    record = _for_queue_item(item_id)
    return record.printer_id if record else None


def request_finish_preheat(printer_id: int, item_id: int) -> bool:
    record = _active.get(printer_id)
    if record is None or record.item_id != item_id:
        return False
    record.finish_requested.set()
    return True


def broadcast_preheat(printer_id: int) -> None:
    from backend.app.services.printer_manager import printer_manager

    printer_manager.notify_status_update(printer_id)


@contextmanager
def display_preheat(
    printer_id: int, item_id: int, bed_target: int, chamber_target: int, max_wait: int
) -> Iterator[_ActivePreheat]:
    progress = _ActivePreheat(
        printer_id,
        item_id,
        QueuePreheatStatus(
            stage="preheat", bed_target=bed_target, chamber_target=chamber_target, ends_at=_ends_at(max_wait)
        ),
    )
    _active[printer_id] = progress
    try:
        broadcast_preheat(printer_id)
        yield progress
    finally:
        if _active.get(printer_id) is progress:
            del _active[printer_id]
            broadcast_preheat(printer_id)
