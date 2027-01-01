"""Count confirmed print runs independently of the deletable print log."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import DateTime, case, func, literal, select
from sqlalchemy.dialects.postgresql import insert as insert_postgres
from sqlalchemy.dialects.sqlite import insert as insert_sqlite
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.maintenance import PrinterMaintenancePrint
from backend.app.models.print_log import PrintLogEntry
from backend.app.models.printer import Printer


def confirmed_prints_count(printer_id):
    return (
        select(func.count())
        .select_from(PrinterMaintenancePrint)
        .where(PrinterMaintenancePrint.printer_id == printer_id)
    )


async def get_confirmed_prints(db: AsyncSession, printer_id: int) -> int:
    return int(await db.scalar(confirmed_prints_count(printer_id)) or 0)


async def register_confirmed_print(db: AsyncSession, printer_id: int, started_at: datetime) -> None:
    insert = insert_postgres if db.get_bind().dialect.name == "postgresql" else insert_sqlite
    active_printer = select(Printer.id, literal(started_at, type_=DateTime())).where(Printer.id == printer_id)
    statement = insert(PrinterMaintenancePrint).from_select(["printer_id", "started_at"], active_printer)
    await db.execute(statement.on_conflict_do_nothing(index_elements=["printer_id", "started_at"]))


@dataclass(frozen=True)
class UncountedPrints:
    """Completed runs the maintenance counter left out, by the reason it did (#865).

    Reasons are mutually exclusive and checked in the order the counter checks
    them, so the parts add up to ``total``.
    """

    ended_offline: int = 0
    unmeasured_duration: int = 0
    unmatched_start: int = 0
    unknown_legacy: int = 0

    @property
    def total(self) -> int:
        return self.ended_offline + self.unmeasured_duration + self.unmatched_start + self.unknown_legacy


async def get_uncounted_prints(db: AsyncSession, printer_id: int) -> UncountedPrints:
    """Completed runs of one printer whose start was never confirmed."""
    reason = case(
        (PrintLogEntry.ended_offline.is_(True), literal("ended_offline")),
        (PrintLogEntry.duration_unmeasured.is_(True), literal("unmeasured_duration")),
        (PrintLogEntry.start_confirmed.is_(None), literal("unknown_legacy")),
        else_=literal("unmatched_start"),
    )
    rows = (
        await db.execute(
            select(reason, func.count())
            .select_from(PrintLogEntry)
            .where(
                PrintLogEntry.printer_id == printer_id,
                PrintLogEntry.status == "completed",
                PrintLogEntry.start_confirmed.is_not(True),
            )
            .group_by(reason)
        )
    ).all()
    counts = {name: int(count) for name, count in rows}
    return UncountedPrints(
        ended_offline=counts.get("ended_offline", 0),
        unmeasured_duration=counts.get("unmeasured_duration", 0),
        unmatched_start=counts.get("unmatched_start", 0),
        unknown_legacy=counts.get("unknown_legacy", 0),
    )
