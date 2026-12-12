"""Bambu Studio catalog additions preserve local data and later deletions."""

import pytest
from sqlalchemy import select

from backend.app.core.color_catalog_seed import seed_color_catalog_entries
from backend.app.models.color_catalog import ColorCatalogEntry

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_existing_catalog_receives_only_new_studio_colors(db_session):
    custom = ColorCatalogEntry(
        manufacturer="bambu lab",
        material="pla basic",
        color_name="arctic whisper",
        hex_color="#112233",
        is_default=False,
    )
    db_session.add(custom)
    await db_session.commit()

    await seed_color_catalog_entries(db_session)
    await db_session.commit()
    entries = (await db_session.scalars(select(ColorCatalogEntry))).all()
    same_name = [entry for entry in entries if entry.color_name.casefold() == "arctic whisper"]
    assert [(entry.hex_color, entry.is_default) for entry in same_name] == [("#112233", False)]
    gradient = next(entry for entry in entries if entry.color_name == "Ocean to Meadow")
    assert gradient.extra_colors and gradient.effect_type == "gradient"
    assert not any(entry.color_name == "Jade White" for entry in entries)

    await db_session.delete(gradient)
    await db_session.commit()
    await seed_color_catalog_entries(db_session)
    await db_session.commit()
    assert (
        await db_session.scalar(select(ColorCatalogEntry.id).where(ColorCatalogEntry.color_name == "Ocean to Meadow"))
        is None
    )


async def test_fresh_catalog_and_explicit_reset_include_studio_colors(async_client, db_session):
    await seed_color_catalog_entries(db_session)
    await db_session.commit()

    async def find(name):
        return await db_session.scalar(select(ColorCatalogEntry).where(ColorCatalogEntry.color_name == name))

    assert await find("Jade White") is not None
    gradient = await find("Ocean to Meadow")
    assert gradient is not None
    await db_session.delete(gradient)
    await db_session.commit()

    response = await async_client.post("/api/v1/inventory/colors/reset")
    assert response.status_code == 200
    await db_session.rollback()
    restored = await find("Ocean to Meadow")
    assert restored is not None and restored.effect_type == "gradient"
