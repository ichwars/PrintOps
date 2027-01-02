"""Endpoints of the mailbox intake: status, a manual run and a connection test.

The configuration itself lives in the application settings, so the password is
masked and re-entered exactly like every other stored credential. These routes
only read the state of the last run and trigger one.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import RequirePermissionIfAuthEnabled
from backend.app.core.database import DB_SESSION
from backend.app.core.permissions import Permission
from backend.app.models.user import User
from backend.app.services.incoming_mail import (
    check_connection,
    guarded_run,
    read_settings,
    read_state,
)

router = APIRouter(prefix="/incoming-documents/mail", tags=["incoming-documents"])


class IncomingMailStatusRead(BaseModel):
    """The mailbox configuration without its secret, plus how the last run went."""

    enabled: bool
    host: str
    port: int
    security: Literal["ssl", "starttls", "none"]
    username: str
    folder: str
    interval_minutes: int
    password_set: bool
    last_run_at: datetime | None = None
    last_status: str = "never"
    last_error: str | None = None
    last_result: dict | None = None


class IncomingMailRunRead(BaseModel):
    """What one run did: how many mails were read and what became of them."""

    status: str
    error: str | None = None
    trigger: str
    messages_read: int = 0
    messages_filed: int = 0
    messages_skipped: int = 0
    documents_imported: int = 0
    documents_existing: int = 0
    attachments_refused: int = 0
    messages: list[dict] = Field(default_factory=list)


class IncomingMailTestRead(BaseModel):
    """The answer of the connection test, with the reason when it failed."""

    ok: bool
    code: str | None = None
    message: str | None = None


@router.get("/status", response_model=IncomingMailStatusRead)
async def incoming_mail_status(
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.SETTINGS_READ),
) -> IncomingMailStatusRead:
    """Show the mailbox settings and the outcome of the last run.

    The password itself is never read out, only whether one is stored.
    """
    settings = await read_settings(db)
    state = await read_state(db)
    return IncomingMailStatusRead(
        enabled=settings.enabled,
        host=settings.host,
        port=settings.port,
        security=settings.security,
        username=settings.username,
        folder=settings.folder,
        interval_minutes=settings.interval_minutes,
        password_set=bool(settings.password),
        last_run_at=state["last_run_at"],
        last_status=state["last_status"],
        last_error=state["last_error"],
        last_result=state["last_result"],
    )


@router.post("/test", response_model=IncomingMailTestRead)
async def test_incoming_mail(
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.SETTINGS_UPDATE),
) -> IncomingMailTestRead:
    """Open the mailbox with the stored settings and close it again."""
    settings = await read_settings(db)
    if not settings.usable:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "INCOMING_MAIL_INCOMPLETE", "message": "The mailbox settings are incomplete"},
        )
    return IncomingMailTestRead(**await asyncio.to_thread(check_connection, settings))


@router.post("/fetch", response_model=IncomingMailRunRead)
async def fetch_incoming_mail_now(
    db: AsyncSession = DB_SESSION,
    actor: User | None = RequirePermissionIfAuthEnabled(Permission.INCOMING_DOCUMENTS_IMPORT),
    _: User | None = RequirePermissionIfAuthEnabled(Permission.SETTINGS_UPDATE),
) -> IncomingMailRunRead:
    """Read the mailbox now instead of waiting for the next interval."""
    report = await guarded_run(db, trigger="manual", actor_id=actor.id if actor is not None else None)
    return IncomingMailRunRead(**report)


__all__ = ["router"]
