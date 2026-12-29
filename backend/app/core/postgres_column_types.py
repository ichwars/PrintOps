"""Upgrade legacy PostgreSQL column types to the model definitions."""

import json
import logging

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncConnection

from backend.app.core.db_dialect import quote_ident

logger = logging.getLogger(__name__)

_TYPES = (
    ("active_print_sessions", "spool_change_log", "text", "JSON"),
    ("active_print_spoolman", "tray_remain_start", "text", "JSON"),
    ("smart_plugs", "rest_energy_total_multiplier", "real", "DOUBLE PRECISION"),
    ("spool", "weight_used_baseline", "real", "DOUBLE PRECISION"),
    # Encrypted credentials grow beyond the old plaintext column widths.
    ("printers", "access_code", "character varying", "TEXT"),
    ("smart_plugs", "password", "character varying", "TEXT"),
    ("users", "cloud_token", "character varying", "TEXT"),
    ("users", "orca_cloud_refresh_token", "character varying", "TEXT"),
    ("users", "orca_cloud_token", "character varying", "TEXT"),
    ("virtual_printers", "access_code", "character varying", "TEXT"),
)
_JSON_KEYS = {"active_print_sessions": "printer_id", "active_print_spoolman": "id"}
_GET_TYPE = text("""
    SELECT data_type FROM information_schema.columns
    WHERE table_schema = current_schema() AND table_name = :table AND column_name = :column
""")


def _invalid_constant(value: str):
    raise ValueError(f"{value} is not JSON")


async def _convert_active_print_json(conn: AsyncConnection, table: str, column: str) -> None:
    # Identifiers are selected only from _TYPES and _JSON_KEYS.
    key = _JSON_KEYS[table]
    table_sql = quote_ident(conn, table)
    column_sql = quote_ident(conn, column)
    key_sql = quote_ident(conn, key)
    rows = await conn.exec_driver_sql(
        f"SELECT {key_sql}, {column_sql} FROM {table_sql} WHERE {column_sql} IS NOT NULL"  # nosec B608
    )
    invalid_ids = []
    for row_id, value in rows:
        try:
            json.loads(value, parse_constant=_invalid_constant)
        except (ValueError, RecursionError):
            invalid_ids.append(row_id)
    if invalid_ids:
        sql = f"UPDATE {table_sql} SET {column_sql} = NULL WHERE {key_sql} IN :ids"  # nosec B608
        await conn.execute(text(sql).bindparams(bindparam("ids", expanding=True)), {"ids": invalid_ids})
        logger.warning("Cleared %d invalid active-print %s values during PostgreSQL upgrade", len(invalid_ids), column)
    await conn.exec_driver_sql(f"ALTER TABLE {table_sql} ALTER COLUMN {column_sql} DROP DEFAULT")
    await conn.exec_driver_sql(f"ALTER TABLE {table_sql} ALTER COLUMN {column_sql} TYPE JSON USING {column_sql}::json")


async def _widen_float(conn: AsyncConnection, table: str, column: str, new_type: str) -> None:
    table_sql = quote_ident(conn, table)
    column_sql = quote_ident(conn, column)
    previous = await conn.scalar(text("SHOW extra_float_digits"))
    await conn.exec_driver_sql("SET LOCAL extra_float_digits = 1")
    try:
        # PostgreSQL formats real as the shortest decimal that reads back as the
        # same float4. Widen from that decimal without exposing float4 noise.
        async with conn.begin_nested():
            await conn.exec_driver_sql(
                f"ALTER TABLE {table_sql} ALTER COLUMN {column_sql} "
                f"TYPE {new_type} USING {column_sql}::text::double precision"
            )
    finally:
        await conn.execute(text("SELECT set_config('extra_float_digits', :previous, true)"), {"previous": previous})


async def migrate_postgres_column_types(conn: AsyncConnection) -> None:
    if conn.dialect.name != "postgresql":
        return
    for table, column, old_type, new_type in _TYPES:
        params = {"table": table, "column": column}
        if await conn.scalar(_GET_TYPE, params) != old_type:
            continue
        # Another startup can finish the type change while this one waits.
        table_sql = quote_ident(conn, table)
        column_sql = quote_ident(conn, column)
        await conn.exec_driver_sql(f"LOCK TABLE {table_sql} IN ACCESS EXCLUSIVE MODE")
        if await conn.scalar(_GET_TYPE, params) != old_type:
            continue
        if new_type == "JSON":
            await _convert_active_print_json(conn, table, column)
        elif new_type == "TEXT":
            await conn.exec_driver_sql(f"ALTER TABLE {table_sql} ALTER COLUMN {column_sql} TYPE TEXT")
        else:
            await _widen_float(conn, table, column, new_type)
