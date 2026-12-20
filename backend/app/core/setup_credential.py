"""Local operator proof for initial setup and authentication recovery."""

import asyncio
import hashlib
import os
import re
import secrets
import tempfile
from pathlib import Path

from fastapi import HTTPException, status
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import settings
from backend.app.models.settings import Settings

SETUP_CODE_HEADER = "X-PrintOps-Setup-Code"
_CODE_FORMAT = re.compile(r"[A-Za-z0-9_-]{43}")
_USED_SETUP_CODE = "setup_code_used"


def setup_code_path() -> Path:
    configured = os.environ.get("PRINTOPS_SETUP_CODE_FILE")
    return Path(configured) if configured else settings.base_dir / ".setup-code"


def provision_setup_code(*, replace: bool = False) -> Path:
    """Create the private setup code locally, preserving an existing code by default."""
    path = setup_code_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if not replace:
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            return path
        with os.fdopen(descriptor, "w", encoding="ascii") as output:
            output.write(secrets.token_urlsafe(32) + "\n")
        return path

    with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
    try:
        temporary.write_text(secrets.token_urlsafe(32) + "\n", encoding="ascii")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def _read_setup_code() -> str:
    try:
        with setup_code_path().open(encoding="ascii") as source:
            return source.read(64).strip()
    except (FileNotFoundError, UnicodeError):
        return ""


async def is_setup_completed(db: AsyncSession) -> bool:
    value = await db.scalar(select(Settings.value).where(Settings.key == "setup_completed"))
    return bool(value and value.lower() == "true")


async def _setup_flags(db: AsyncSession) -> dict[str, str]:
    result = await db.execute(
        select(Settings.key, Settings.value).where(Settings.key.in_(("auth_enabled", "setup_completed")))
    )
    return dict(result.tuples().all())


async def require_completed_setup_for_restore(db: AsyncSession) -> None:
    flags = await _setup_flags(db)
    await db.rollback()  # Release the connection before full restore replaces the database.
    if flags.get("auth_enabled", "").lower() == "true" or flags.get("setup_completed", "").lower() != "true":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Complete initial setup or sign in before restoring a backup")


async def require_setup_credential(db: AsyncSession, supplied: str | None, *, enabling: bool) -> None:
    """Consume the operator code in the same transaction as the setup changes."""
    if not supplied or not _CODE_FORMAT.fullmatch(supplied):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="A valid local setup code is required")
    expected = await asyncio.to_thread(_read_setup_code)
    if not _CODE_FORMAT.fullmatch(expected) or not secrets.compare_digest(supplied, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="A valid local setup code is required")

    # The unique setting serializes competing requests in SQLite and PostgreSQL.
    # The claim rolls back if any part of setup fails.
    fingerprint = hashlib.sha256(supplied.encode("ascii")).hexdigest()
    claimed = await db.execute(
        text(
            "INSERT INTO settings (key, value) VALUES (:key, :fingerprint) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value "
            "WHERE settings.value <> excluded.value RETURNING key"
        ),
        {"key": _USED_SETUP_CODE, "fingerprint": fingerprint},
    )
    if claimed.scalar_one_or_none() is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This setup code has already been used")

    flags = await _setup_flags(db)
    if flags.get("auth_enabled", "").lower() == "true":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Authentication is already configured. Use the admin panel to modify auth settings.",
        )
    if not enabling and flags.get("setup_completed", "").lower() == "true":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Initial setup has already been completed")


if __name__ == "__main__":
    print(f"New operator setup code stored in {provision_setup_code(replace=True)}")
