"""Count confirmed print runs independently of the deletable print log."""

from datetime import datetime

from sqlalchemy import DateTime, func, literal, select
from sqlalchemy.dialects.postgresql import insert as insert_postgres
from sqlalchemy.dialects.sqlite import insert as insert_sqlite
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.maintenance import PrinterMaintenancePrint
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
