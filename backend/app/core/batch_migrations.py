"""Schema upgrades for existing print batches, queue items and run attribution."""

from sqlalchemy import text
from sqlalchemy.exc import OperationalError, ProgrammingError


async def migrate_print_batch_schema(conn, safe_execute, *, sqlite: bool) -> None:
    # Migration: Add batch_id column to print_queue for batch grouping
    try:
        async with conn.begin_nested():
            await conn.execute(
                text(
                    "ALTER TABLE print_queue ADD COLUMN batch_id INTEGER REFERENCES print_batches(id) ON DELETE SET NULL"
                )
            )
    except (OperationalError, ProgrammingError):
        pass

    # Migration (#342): batch orders — planning metadata on print_batches. The
    # per-plate target rows live in their own table, created by create_all().
    await safe_execute(
        conn, "ALTER TABLE print_batches ADD COLUMN project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL"
    )
    await safe_execute(conn, "ALTER TABLE print_batches ADD COLUMN notes TEXT")
    await safe_execute(conn, "ALTER TABLE print_batches ADD COLUMN run_in_order BOOLEAN NOT NULL DEFAULT FALSE")
    await safe_execute(conn, "ALTER TABLE print_queue ADD COLUMN batch_position INTEGER")
    await safe_execute(conn, "ALTER TABLE print_queue ADD COLUMN batch_step_skipped BOOLEAN NOT NULL DEFAULT FALSE")
    if sqlite:
        await safe_execute(conn, "ALTER TABLE print_batches ADD COLUMN due_date DATETIME")
        await safe_execute(conn, "ALTER TABLE print_batches ADD COLUMN completed_at DATETIME")
    else:
        await safe_execute(conn, "ALTER TABLE print_batches ADD COLUMN due_date TIMESTAMP")
        await safe_execute(conn, "ALTER TABLE print_batches ADD COLUMN completed_at TIMESTAMP")

    # Migration (#342): attribute a logged run to the queue item that produced
    # it, so batch cost/energy can be summed without guessing from archive_id.
    await safe_execute(
        conn,
        "ALTER TABLE print_log_entries ADD COLUMN queue_item_id INTEGER REFERENCES print_queue(id) ON DELETE SET NULL",
    )
    await safe_execute(
        conn, "CREATE INDEX IF NOT EXISTS ix_print_log_entries_queue_item_id ON print_log_entries (queue_item_id)"
    )

    # Migration (#632): link a batch to its customer order. RESTRICT so an
    # order with production batches cannot be deleted out from under them.
    await safe_execute(
        conn,
        "ALTER TABLE print_batches ADD COLUMN order_id INTEGER REFERENCES customer_orders(id) ON DELETE RESTRICT",
    )
    await safe_execute(conn, "CREATE INDEX IF NOT EXISTS ix_print_batches_order_id ON print_batches (order_id)")
    # Partial unique index: at most one non-cancelled batch per order. A
    # cancelled batch keeps its row but releases the assignment, so the order
    # can be queued again. 'completed' still locks — the work was done.
    await safe_execute(
        conn,
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_print_batches_active_order "
        "ON print_batches (order_id) WHERE order_id IS NOT NULL AND status != 'cancelled'",
    )
