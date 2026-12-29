"""A restored backup carries no reference that points at nothing (#628).

Backup and restore is the one path with no way back: a restore that silently
drops ``NOT NULL`` or ``FOREIGN KEY`` leaves rows that reference rows which are
not there - a booking without its spool, an invoice without its customer, an
archive without its file. The unit test for the portable export covers the
saved schema; this one walks a real backup through a real restore and counts
what is orphaned afterwards, per category.

The three categories follow the issue: a usage booking without its spool, a
commercial document without its customer, and an archive whose file is missing
after the restore.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import UploadFile

from backend.app.api.routes.settings import create_backup_zip, restore_backup
from backend.app.core import auth_sessions, database
from backend.app.core.config import settings

pytestmark = [pytest.mark.integration, pytest.mark.sqlite_only]

ARCHIVE_NAME = "Bracket.gcode.3mf"
ARCHIVE_BYTES = b"gcode fixture"


def _seed(source: Path) -> None:
    """Rows that reference each other, the way the application writes them."""
    with closing(sqlite3.connect(source)) as writer:
        writer.executescript(
            """
            CREATE TABLE spool (id INTEGER PRIMARY KEY, label TEXT);
            CREATE TABLE spool_usage_history (
                id INTEGER PRIMARY KEY,
                spool_id INTEGER REFERENCES spool (id),
                weight_used REAL NOT NULL
            );
            CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
            CREATE TABLE commercial_documents (
                id INTEGER PRIMARY KEY,
                customer_id INTEGER NOT NULL REFERENCES customers (id),
                number TEXT NOT NULL UNIQUE
            );
            CREATE TABLE print_archives (id INTEGER PRIMARY KEY, filename TEXT NOT NULL);
            """
        )
        writer.execute("INSERT INTO spool VALUES (1, 'PLA matte')")
        writer.execute("INSERT INTO spool_usage_history VALUES (1, 1, 42.5)")
        writer.execute("INSERT INTO customers VALUES (1, 'Kunde Eins')")
        writer.execute("INSERT INTO commercial_documents VALUES (1, 1, 'RE-2026-0001')")
        writer.execute("INSERT INTO print_archives VALUES (1, ?)", (ARCHIVE_NAME,))
        writer.commit()


def _orphans(connection: sqlite3.Connection) -> dict[str, int]:
    """Reference orphans per table, as SQLite itself reports them."""
    counts: dict[str, int] = {}
    for table, _rowid, parent, _fk in connection.execute("PRAGMA foreign_key_check"):
        category = f"{table} -> {parent}"
        counts[category] = counts.get(category, 0) + 1
    return counts


async def _backup_and_restore(tmp_path: Path, monkeypatch) -> tuple[dict[str, int], Path]:
    """Back up seeded data, wipe it, restore it, and count the orphans."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    archive = tmp_path / "archive"
    archive.mkdir()
    archive_file = archive / ARCHIVE_NAME
    archive_file.write_bytes(ARCHIVE_BYTES)
    source = data_dir / "printops.db"
    url = f"sqlite+aiosqlite:///{source}"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setattr(settings, "database_url", url)
    monkeypatch.setattr(settings, "base_dir", data_dir)
    monkeypatch.setattr(settings, "archive_dir", archive)
    monkeypatch.setattr(settings, "plate_calibration_dir", data_dir / "plate_calibration")
    engine = database._create_engine(url)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "reinitialize_database", AsyncMock())
    monkeypatch.setattr(database, "init_db", AsyncMock())
    monkeypatch.setattr(auth_sessions, "handle_restored_sessions", AsyncMock())

    try:
        _seed(source)
        backup_path, _filename, _missing = await create_backup_zip(tmp_path)
        await engine.dispose()

        # Everything the restored database has to stand on its own goes away.
        source.unlink()
        archive_file.unlink()

        with backup_path.open("rb") as backup:
            restored = await restore_backup(file=UploadFile(backup, filename=backup_path.name))
        assert restored["success"] is True
        assert archive_file.read_bytes() == ARCHIVE_BYTES
    finally:
        await engine.dispose()

    with closing(sqlite3.connect(source)) as restored_db:
        assert restored_db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        orphans = _orphans(restored_db)
    return orphans, source


async def test_a_restore_leaves_no_orphaned_reference(tmp_path, monkeypatch):
    orphans, _source = await _backup_and_restore(tmp_path, monkeypatch)

    # No booking without its spool, no invoice without its customer.
    assert orphans == {}


async def test_the_restored_rows_still_reach_their_parents(tmp_path, monkeypatch):
    _orphans_by_table, source = await _backup_and_restore(tmp_path, monkeypatch)

    with closing(sqlite3.connect(source)) as restored:
        assert restored.execute(
            "SELECT spool.label FROM spool_usage_history JOIN spool ON spool.id = spool_usage_history.spool_id"
        ).fetchall() == [("PLA matte",)]
        assert restored.execute(
            "SELECT customers.name FROM commercial_documents "
            "JOIN customers ON customers.id = commercial_documents.customer_id"
        ).fetchall() == [("Kunde Eins",)]
        # The archive row survived and its file came back with the backup.
        assert restored.execute("SELECT filename FROM print_archives").fetchall() == [(ARCHIVE_NAME,)]


async def test_the_restored_schema_still_refuses_a_dangling_reference(tmp_path, monkeypatch):
    _orphans_by_table, source = await _backup_and_restore(tmp_path, monkeypatch)

    with closing(sqlite3.connect(source)) as restored:
        restored.execute("PRAGMA foreign_keys = ON")
        # The constraint is in force in the restored file, not only in the backup.
        with pytest.raises(sqlite3.IntegrityError):
            restored.execute("INSERT INTO commercial_documents VALUES (2, 99, 'RE-2026-0002')")
