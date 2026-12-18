"""Add shipped colour defaults once while retaining local edits and deletions."""

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.catalog_defaults import DEFAULT_COLOR_CATALOG
from backend.app.core.catalog_studio_colors import STUDIO_COLOR_CATALOG
from backend.app.models.color_catalog import ColorCatalogEntry
from backend.app.models.settings import Settings

STUDIO_CATALOG_SEED_KEY = "_seed_studio_colors_02090262"


def _identity(manufacturer: str, material: str | None, color_name: str) -> tuple[str, str, str]:
    return manufacturer.strip().casefold(), (material or "").strip().casefold(), color_name.strip().casefold()


def default_color_catalog_entries(*, include_legacy: bool = True) -> list[ColorCatalogEntry]:
    entries = (
        [
            ColorCatalogEntry(
                manufacturer=maker, color_name=name, hex_color=hex_color, material=material, is_default=True
            )
            for maker, name, hex_color, material in DEFAULT_COLOR_CATALOG
        ]
        if include_legacy
        else []
    )
    existing = {_identity(entry.manufacturer, entry.material, entry.color_name) for entry in entries}
    for maker, name, hex_color, material, stops, effect in STUDIO_COLOR_CATALOG:
        key = _identity(maker, material, name)
        if key in existing:
            continue
        existing.add(key)
        entries.append(
            ColorCatalogEntry(
                manufacturer=maker,
                color_name=name,
                hex_color=hex_color,
                material=material,
                extra_colors=stops,
                effect_type=effect,
                is_default=True,
            )
        )
    return entries


async def seed_color_catalog_entries(session: AsyncSession) -> int:
    insert = postgres_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
    claim = (
        insert(Settings)
        .values(key=STUDIO_CATALOG_SEED_KEY, value="true")
        .on_conflict_do_nothing(index_elements=[Settings.key])
        .returning(Settings.key)
    )
    if await session.scalar(claim) is None:
        return 0

    rows = await session.execute(
        select(ColorCatalogEntry.manufacturer, ColorCatalogEntry.material, ColorCatalogEntry.color_name)
    )
    known = {_identity(maker, material, name) for maker, material, name in rows}
    missing = [
        entry
        for entry in default_color_catalog_entries(include_legacy=not known)
        if _identity(entry.manufacturer, entry.material, entry.color_name) not in known
    ]
    session.add_all(missing)
    return len(missing)
