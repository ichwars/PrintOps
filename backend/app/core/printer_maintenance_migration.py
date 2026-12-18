"""Upgrade printer maintenance baselines and repair duplicate assignments."""

from sqlalchemy import inspect, text


async def migrate_printer_maintenance(conn) -> None:
    if conn.dialect.name == "postgresql":
        await conn.execute(text("LOCK TABLE printer_maintenance IN SHARE ROW EXCLUSIVE MODE"))
    history_columns = await conn.run_sync(lambda sync: inspect(sync).get_columns("maintenance_history"))
    existing = {column["name"] for column in history_columns}
    for column in ("performed_by", "printer_name_at_reset", "task_name_at_reset"):
        if column not in existing:
            await conn.execute(text(f"ALTER TABLE maintenance_history ADD COLUMN {column} VARCHAR(100)"))
    columns = await conn.run_sync(lambda sync: inspect(sync).get_columns("printer_maintenance"))
    if not any(column["name"] == "last_performed_prints" for column in columns):
        await conn.execute(
            text("ALTER TABLE printer_maintenance ADD COLUMN last_performed_prints INTEGER NOT NULL DEFAULT 0")
        )
    rows = (
        await conn.execute(
            text(
                "SELECT id, printer_id, maintenance_type_id FROM printer_maintenance "
                "WHERE (printer_id, maintenance_type_id) IN ("
                "SELECT printer_id, maintenance_type_id FROM printer_maintenance "
                "GROUP BY printer_id, maintenance_type_id HAVING COUNT(*) > 1) "
                "ORDER BY printer_id, maintenance_type_id, "
                "last_performed_at IS NULL, last_performed_at DESC, id DESC"
            )
        )
    ).all()

    retained: dict[tuple[int, int], int] = {}
    for row in rows:
        keeper = retained.setdefault((row.printer_id, row.maintenance_type_id), row.id)
        if row.id == keeper:
            continue
        await conn.execute(
            text(
                "UPDATE maintenance_history SET printer_maintenance_id = :keeper "
                "WHERE printer_maintenance_id = :duplicate"
            ),
            {"keeper": keeper, "duplicate": row.id},
        )
        await conn.execute(text("DELETE FROM printer_maintenance WHERE id = :duplicate"), {"duplicate": row.id})

    await conn.execute(
        text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_printer_maintenance_printer_type "
            "ON printer_maintenance (printer_id, maintenance_type_id)"
        )
    )
