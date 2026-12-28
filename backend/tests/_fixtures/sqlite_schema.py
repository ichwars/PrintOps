"""Cheap replacement for ``Base.metadata.create_all`` on empty SQLite databases."""

import sqlite3

from sqlalchemy import Connection, create_engine
from sqlalchemy.pool import StaticPool

from backend.app.core.database import Base

_templates: dict[frozenset[str], sqlite3.Connection] = {}


def _template() -> sqlite3.Connection:
    # Test modules may register further models after the first template was built.
    tables = frozenset(Base.metadata.tables)
    if tables not in _templates:
        # Copied from on the aiosqlite worker threads.
        template = sqlite3.connect(":memory:", check_same_thread=False)
        Base.metadata.create_all(create_engine("sqlite://", creator=lambda: template, poolclass=StaticPool))
        _templates[tables] = template
    return _templates[tables]


def create_schema(connection: Connection) -> None:
    """Create all tables; use through ``AsyncConnection.run_sync``.

    Building the schema takes a few hundred milliseconds, copying a built one a few.
    A copy replaces the whole database, so anything but an empty SQLite database
    goes through ``create_all``.
    """
    if connection.dialect.name != "sqlite" or connection.exec_driver_sql("SELECT 1 FROM sqlite_master").first():
        Base.metadata.create_all(connection)
        return
    # aiosqlite has no public way to run a call on the thread that owns the target.
    connection.connection.dbapi_connection.run_async(lambda raw: raw._execute(_template().backup, raw._conn))
