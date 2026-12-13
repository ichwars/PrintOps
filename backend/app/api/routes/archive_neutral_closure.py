"""Explicit, run-scoped closure after the printer lost its connection."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import OwnershipAccess, require_ownership_permission
from backend.app.core.database import DB_SESSION
from backend.app.core.permissions import Permission
from backend.app.core.printer_lifecycle import lock_existing_printer
from backend.app.core.websocket import ws_manager
from backend.app.models.archive import PrintArchive
from backend.app.models.print_log import INCLUDE_OPEN_RUNS, RUN_OPEN, RUN_OUTCOME_UNKNOWN, PrintLogEntry
from backend.app.services.archive_scope import ensure_archive_owner
from backend.app.services.neutral_print_closure import close_run_without_outcome
from backend.app.services.print_log_run import run_visibility_conditions
from backend.app.services.print_usage_lifecycle import is_completing, printer_outcome_lock
from backend.app.services.printer_manager import printer_manager

router = APIRouter()
_EDIT_ARCHIVE = Depends(
    require_ownership_permission(Permission.ARCHIVES_UPDATE_ALL, Permission.ARCHIVES_UPDATE_OWN, include_api_key=True)
)


class ClosableRun(BaseModel):
    id: int
    printer_name: str | None
    started_at: datetime | None


class ClosedRun(BaseModel):
    id: int
    status: str


async def _visible_archive(db, archive_id, access):
    archive = await db.get(PrintArchive, archive_id, populate_existing=True)
    return ensure_archive_owner(archive if archive is not None and archive.deleted_at is None else None, access)


def _scoped_runs(archive_id, access):
    return (
        select(PrintLogEntry)
        .where(PrintLogEntry.archive_id == archive_id, *run_visibility_conditions(access))
        .execution_options(**{INCLUDE_OPEN_RUNS: True})
    )


def _printer_offline(printer_id):
    state = printer_manager.get_status(printer_id)
    return state is None or not state.connected


@router.get("/{archive_id}/closable-runs", response_model=list[ClosableRun])
async def list_closable_runs(archive_id: int, db: AsyncSession = DB_SESSION, access: OwnershipAccess = _EDIT_ARCHIVE):
    await _visible_archive(db, archive_id, access)
    runs = await db.scalars(_scoped_runs(archive_id, access).where(PrintLogEntry.status == RUN_OPEN))
    return [
        ClosableRun(id=run.id, printer_name=run.printer_name, started_at=run.started_at)
        for run in runs
        if run.printer_id is not None and _printer_offline(run.printer_id) and not is_completing(run.printer_id)
    ]


@router.post("/{archive_id}/runs/{run_id}/close-unknown", response_model=ClosedRun)
async def close_unknown_run(
    archive_id: int, run_id: int, db: AsyncSession = DB_SESSION, access: OwnershipAccess = _EDIT_ARCHIVE
):
    await _visible_archive(db, archive_id, access)
    statement = _scoped_runs(archive_id, access).where(PrintLogEntry.id == run_id)
    printer_id = await db.scalar(statement.with_only_columns(PrintLogEntry.printer_id))
    if printer_id is None:
        raise HTTPException(404, "Print run not found")

    async with printer_outcome_lock(printer_id):
        if not await lock_existing_printer(db, printer_id):
            raise HTTPException(404, "Printer not found")
        archive = await _visible_archive(db, archive_id, access)
        run = await db.scalar(statement)
        if run is None or run.printer_id != printer_id:
            raise HTTPException(404, "Print run not found")
        if run.status == RUN_OUTCOME_UNKNOWN:
            return ClosedRun(id=run_id, status=RUN_OUTCOME_UNKNOWN)
        if run.status != RUN_OPEN or not _printer_offline(printer_id) or is_completing(printer_id):
            raise HTTPException(409, "Print run is no longer waiting for an offline outcome")
        from backend.app.main import unbind_active_print

        await close_run_without_outcome(db, archive, run)
        unbind_active_print(printer_id, archive_id)
    await ws_manager.send_archive_updated({"id": archive_id})
    return ClosedRun(id=run_id, status=RUN_OUTCOME_UNKNOWN)
