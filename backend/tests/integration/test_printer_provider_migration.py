"""Legacy printer previews are adopted into the shared registry with their own provider."""

import pytest
from sqlalchemy import select

from backend.app.core.printer_provider_migration import backfill_preview_printer_ids
from backend.app.models.printer import OctoPrintPrinter, PrinterIdentity, PrusaLinkPrinter
from backend.app.models.printer_preview import PrinterPreview

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def _legacy_preview(db, provider: str) -> PrinterPreview:
    """Stage a preview row that predates the shared printer registry."""
    preview = PrinterPreview(
        name=f"Legacy {provider} preview",
        provider=provider,
        url=f"http://{provider}.lan:7125",
        address="192.168.21.15",
        encrypted_key="fernet:fixture",
    )
    db.add(preview)
    await db.commit()
    assert preview.printer_id is None
    return preview


@pytest.mark.parametrize(
    ("provider", "printer_type"), [("prusalink", PrusaLinkPrinter), ("octoprint", OctoPrintPrinter)]
)
async def test_backfill_keeps_the_provider_of_a_legacy_preview(db_session, test_engine, provider, printer_type):
    """The preview row owns the provider; assuming Moonraker hides the device."""
    preview = await _legacy_preview(db_session, provider)
    async with test_engine.begin() as conn:
        await backfill_preview_printer_ids(conn)
    await db_session.refresh(preview)
    assert preview.printer_id is not None
    identity = await db_session.get(PrinterIdentity, preview.printer_id)
    assert isinstance(identity, printer_type)
    assert identity.provider == provider
    assert identity.serial_number.startswith(f"{provider}:")
    assert preview.encrypted_key == "fernet:fixture"


@pytest.mark.parametrize("provider", ["prusalink", "octoprint"])
async def test_repeated_backfill_adopts_a_legacy_preview_once(db_session, test_engine, provider):
    """A second startup must reuse the allocated identity, not add another one."""
    preview = await _legacy_preview(db_session, provider)
    async with test_engine.begin() as conn:
        await backfill_preview_printer_ids(conn)
    await db_session.refresh(preview)
    allocated = preview.printer_id
    async with test_engine.begin() as conn:
        await backfill_preview_printer_ids(conn)
    await db_session.refresh(preview)
    assert preview.printer_id == allocated
    assert (await db_session.scalars(select(PrinterIdentity.id))).all() == [allocated]
