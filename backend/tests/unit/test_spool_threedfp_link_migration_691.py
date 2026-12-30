import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from backend.app.core.database import load_all_models, run_migrations


@pytest.fixture(autouse=True)
def force_sqlite_dialect(monkeypatch):
    from backend.app.core import database as database_module, db_dialect

    monkeypatch.setattr(db_dialect, "is_sqlite", lambda: True)
    monkeypatch.setattr(db_dialect, "is_postgres", lambda: False)
    monkeypatch.setattr(database_module, "is_sqlite", lambda: True)


@pytest.fixture
async def legacy_engine():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        metadata = load_all_models()
        await conn.run_sync(metadata.create_all)
        await conn.execute(text("ALTER TABLE spool DROP COLUMN core_weight_catalog_id"))
        await conn.execute(text("ALTER TABLE spool DROP COLUMN threedfp_filament_id"))
    yield engine
    await engine.dispose()


async def test_startup_migration_adds_spool_catalog_links_idempotently(legacy_engine):
    async with legacy_engine.begin() as conn:
        await run_migrations(conn)
    async with legacy_engine.begin() as conn:
        await run_migrations(conn)

    async with legacy_engine.connect() as conn:
        columns = {row[1] for row in await conn.execute(text("PRAGMA table_info(spool)"))}

    assert {"core_weight_catalog_id", "threedfp_filament_id"} <= columns
