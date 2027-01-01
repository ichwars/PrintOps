"""Nozzle-flow eligibility for the queue: which printer may print a file (#438).

A file sliced for a High Flow or E3D High Flow nozzle prints on a printer with
that nozzle without a warning, and on a printer with another flow nozzle with
HMS 0500-803C at the start of the print. The scheduler therefore passes over a
printer whose fitted nozzle proves another flow.

Only proof excludes a printer: a printer that reports the nozzle material
instead of its flow (X1 / P1), a dual-nozzle or tool-changer printer whose
extruders do not share one flow, and unknown telemetry all keep their existing
eligibility. The file states the flow of a single-extruder slice only; a dual
extruder file names one per side, and which side a plate prints from is another
question, so those are left alone rather than guessed.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from sqlalchemy import select

from backend.app.models.archive import PrintArchive
from backend.app.models.library import LibraryFile
from backend.app.models.printer import Printer
from backend.app.services.queue_dispatch_state import edited_since_loaded
from backend.app.services.queue_model_candidates import _sliced_flow, known_nozzle_mismatch


def printer_nozzle_mismatch(
    printer_id: int,
    diameter: float | None,
    flow: str | None,
    model: str | None,
    status_of: Callable[[int], object | None],
) -> bool:
    """Whether the printer's reported nozzle proves it cannot print this file."""
    if diameter is None and flow is None:
        return False
    return known_nozzle_mismatch(diameter, status_of(printer_id), model, flow)


def order_printers_by_nozzle(
    printers: Sequence,
    diameter: float | None,
    flow: str | None,
    model: str | None,
    status_of: Callable[[int], object | None],
) -> list:
    """Printers that fit the file's nozzle first, the given order otherwise."""
    if diameter is None and flow is None:
        return list(printers)
    return sorted(printers, key=lambda printer: known_nozzle_mismatch(diameter, status_of(printer.id), model, flow))


def nozzle_mismatch_reason(
    model: str | None,
    location_suffix: str,
    diameter: float | None,
    flow: str | None,
    printers: Sequence[str],
) -> str:
    """What a job waits for when every printer of its model has another nozzle."""
    wanted = " ".join(part for part in (f"{diameter:g} mm" if diameter is not None else "", flow or "") if part)
    return f"No {model}{location_suffix} has a {wanted} nozzle: " + ", ".join(printers)


async def _filed_flow(db, item) -> str | None:
    """The flow the job's file was sliced for, read from its own row (#438).

    The item's relationships are not loaded in the dispatch session, so the
    archive or library row is read by id, the way the pre-dispatch checks do.
    """
    archive = await db.get(PrintArchive, item.archive_id) if item.archive_id else None
    library_file = None
    if archive is None and item.library_file_id:
        library_file = await db.get(LibraryFile, item.library_file_id)
    return _sliced_flow(archive, library_file)


async def pinned_nozzle_flow_hold(db, item, manager) -> bool:
    """Hold a job pinned to a printer whose nozzle proves another flow.

    The model-based dispatch passes over such a printer and picks another. A
    pinned job has no other printer to go to, so it waits, named for the nozzle
    it needs, instead of starting a print the printer refuses. Anything the
    file or the printer does not state keeps it eligible, as before.
    """
    if getattr(item, "printer_id", None) is None:
        return False
    status = manager.get_status(item.printer_id)
    if status is None or not getattr(status, "connected", False):
        return False
    flow = await _filed_flow(db, item)
    if flow is None:
        return False
    model = await db.scalar(select(Printer.model).where(Printer.id == item.printer_id))
    if not known_nozzle_mismatch(None, status, model, flow):
        return False
    reason = (
        f"Waiting for a {flow} nozzle: the printer reports another one. "
        "Fit that nozzle, or slice the file for the fitted one."
    )
    if item.waiting_reason != reason and not await edited_since_loaded(db, item):
        item.waiting_reason = reason
        await db.commit()
    return True
