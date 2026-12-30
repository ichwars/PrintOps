"""Queue API preflights that share dispatch's source and printer decisions."""

import json
import logging

from fastapi import HTTPException

from backend.app.core.auth import is_auth_enabled
from backend.app.core.permissions import Permission
from backend.app.core.row_visibility import RowVisibility
from backend.app.services.filament_deficit import compute_deficit_for_queue_item
from backend.app.services.queue_source_metadata import active_printer_model

logger = logging.getLogger(__name__)


def require_model_target_scope(visibility: RowVisibility) -> None:
    if not visibility.can_use_model_target:
        raise HTTPException(400, "This API key must target a specific printer")


async def require_active_model(db, model: str, printer_ids: set[int] | None = None) -> str:
    active_model = await active_printer_model(db, model, printer_ids)
    if active_model is None:
        raise HTTPException(400, f"No active printers for model: {model}")
    return active_model


async def require_clear_plate_permission(db, actor) -> None:
    """Refuse turning ``clears_plate`` on without printers:clear_plate (#630).

    Confirming a plate and declaring that a file clears it are the same claim
    about the machine, so they share one permission. Turning the flag *off* needs
    nothing: it only ever adds a confirmation.

    ``actor`` is a :class:`RowVisibility` wherever an API key can reach the route,
    because a key's scopes narrow its owner's permissions and the queue create
    path resolves the owner into ``visibility.user``. Checking the owner alone
    would let a ``can_queue``-only key declare plate clearances.
    """
    if not await is_auth_enabled(db):
        return
    if isinstance(actor, RowVisibility):
        allowed = actor.has_permission(Permission.PRINTERS_CLEAR_PLATE)
    else:
        allowed = actor is not None and actor.has_permission(Permission.PRINTERS_CLEAR_PLATE.value)
    if not allowed:
        raise HTTPException(403, f"Missing permission: {Permission.PRINTERS_CLEAR_PLATE.value}")


async def check_missing_start_filament(db, item, deficit: list[dict] | None = None) -> None:
    """Offer the same acknowledgement as dispatch's missing-filament hold.

    ``deficit`` carries the short spools the same Start found (#3966): "Print
    Anyway" skips both checks, so the confirmation has to name both.
    """
    from backend.app.services.print_scheduler import scheduler

    try:
        missing = await scheduler.missing_filament_for_start(db, item)
    except Exception:
        # Dispatch still checks before sending a job; a failed convenience
        # preflight must not leave Start permanently unavailable.
        logger.exception("Queue item %s: filament check before start failed", item.id)
        missing = None
    if missing:
        raise HTTPException(
            status_code=409,
            detail={"code": "unmatched_filament", "missing": missing, "deficit": deficit or []},
        )


async def prepare_start_filament(db, item, *, skip_filament_check: bool, unjudged: bool) -> None:
    """Ask what a released job would print with, and store it (#2799, #3966, #4022).

    The mapping dispatch would print with now is what the questions below are
    about, and it is stored on release: "Print Anyway" keeps a stored mapping
    unchecked, so a stale one (spools moved since) would print a slot from a
    tray nobody was asked about. A mapping that cannot be told, or that belongs
    to a job already released with "Print Anyway" (a deliberate pick), is left
    alone. A convenience, so a failure must not break Start.

    With ``unjudged`` the printer reports no trays, so nothing below can be
    asked; the job is released as it is and dispatch checks it later (#4022).
    """
    from backend.app.services.print_scheduler import scheduler
    from backend.app.services.queue_filament_mapping import _mapping_is_all_unresolved

    try:
        start_mapping = await scheduler.mapping_for_start(db, item)
    except Exception:
        logger.exception("Queue item %s: mapping check before start failed", item.id)
        start_mapping = None

    if not skip_filament_check and not unjudged:
        deficit_rows = [
            d.to_dict()
            for d in await compute_deficit_for_queue_item(
                db, item, ams_mapping=start_mapping if start_mapping else None
            )
        ]
        if not deficit_rows and item.printer_id is None:
            # An "any model" job that waits because the spools on its printers
            # are short (Loaded filament first, #3587) has no printer for the
            # check above; it is asked on each model's printers (#3659, #3966).
            try:
                deficit_rows = await scheduler.model_job_filament_deficit(db, item)
            except Exception:
                logger.exception("Queue item %s: filament check before start failed", item.id)

        # Asked first, and with the short spools in the same question (#3966):
        # "Print Anyway" skips both checks, so a confirmation that named only
        # the short spool would print without a filament nobody was asked about.
        await check_missing_start_filament(db, item, deficit_rows)
        if deficit_rows:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "insufficient_filament",
                    "deficit": deficit_rows,
                },
            )

    if (
        start_mapping
        and not _mapping_is_all_unresolved(start_mapping)
        and json.dumps(start_mapping) != item.ams_mapping
    ):
        item.ams_mapping = json.dumps(start_mapping)
