"""Add shared printer identities and preserve existing Moonraker configurations."""

from typing import cast
from uuid import uuid4

from sqlalchemy import Table, select
from sqlalchemy.ext.asyncio import AsyncConnection

from backend.app.models.printer import PrinterIdentity
from backend.app.models.printer_preview import PrinterPreview


def preview_identity_fields(name: str, provider: str) -> dict:
    # Provider URL and credentials live on the preview configuration. Legacy
    # address and access-code columns are required by the shared table.
    return {
        "provider": provider,
        "name": name,
        "serial_number": f"{provider}:{uuid4().hex}",
        "ip_address": "",
        "access_code": "",
        "is_active": False,
        "auto_archive": False,
    }


def moonraker_identity_fields(name: str) -> dict:
    return preview_identity_fields(name, "moonraker")


async def migrate_printer_provider_columns(conn: AsyncConnection, safe_execute) -> None:
    await safe_execute(conn, "ALTER TABLE printers ADD COLUMN provider VARCHAR(20) NOT NULL DEFAULT 'bambu'")
    await safe_execute(
        conn,
        "ALTER TABLE printer_previews ADD COLUMN printer_id INTEGER REFERENCES printers(id) ON DELETE CASCADE",
    )
    await safe_execute(conn, "ALTER TABLE printer_previews ADD COLUMN raw_gcode_profile JSON")
    await safe_execute(conn, "ALTER TABLE printer_previews ADD COLUMN approved_dispatch_profile_sha256 VARCHAR(64)")
    await safe_execute(conn, "ALTER TABLE printer_previews ADD COLUMN approved_bgcode_profile_sha256 VARCHAR(64)")
    await safe_execute(conn, "ALTER TABLE provider_dispatch_attempts ADD COLUMN remote_file_alias VARCHAR(20)")
    await safe_execute(
        conn, "ALTER TABLE provider_dispatch_attempts ADD COLUMN approval_revoked BOOLEAN NOT NULL DEFAULT FALSE"
    )
    await conn.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_printer_previews_printer_id ON printer_previews (printer_id)"
    )


async def backfill_preview_printer_ids(conn: AsyncConnection) -> None:
    """Allocate from the existing registry after its ID floors are repaired."""
    previews = cast(Table, PrinterPreview.__table__)
    registry = cast(Table, PrinterIdentity.__table__)
    old = await conn.execute(
        select(previews.c.id, previews.c.name, previews.c.provider)
        .where(previews.c.printer_id.is_(None))
        .order_by(previews.c.id)
        .with_for_update()
    )
    # The preview row owns the provider. Assuming Moonraker here would silently
    # register a PrusaLink/OctoPrint preview with the wrong provider, and the
    # device would then be invisible to every provider-scoped query.
    for preview_id, name, provider in old:
        result = await conn.execute(
            registry.insert().values(**preview_identity_fields(name, provider)).returning(registry.c.id)
        )
        await conn.execute(previews.update().where(previews.c.id == preview_id).values(printer_id=result.scalar_one()))
