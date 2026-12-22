"""Server-side authorization of factors on a short-lived MFA challenge."""

import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth_issuers import bind_login_step, load_login_step_user
from backend.app.models.auth_ephemeral import AuthEphemeralToken, TokenType
from backend.app.models.settings import Settings
from backend.app.models.user import User
from backend.app.models.user_totp import UserTOTP

PRE_AUTH_TOKEN_TTL = timedelta(minutes=5)


async def email_factor_enabled(db: AsyncSession, user_id: int, *, for_update: bool = False) -> bool:
    query = select(Settings.value).where(Settings.key == f"user_{user_id}_email_2fa_enabled")
    if for_update:
        query = query.with_for_update()
    value = await db.scalar(query)
    return value is not None and value.lower() == "true"


async def login_mfa_methods(db: AsyncSession, user_id: int) -> list[str]:
    totp_enabled = await db.scalar(select(UserTOTP.is_enabled).where(UserTOTP.user_id == user_id))
    methods = ["totp"] if totp_enabled else []
    if await email_factor_enabled(db, user_id):
        methods.append("email")
    if totp_enabled:
        methods.append("backup")
    return methods


async def create_pre_auth_token(db: AsyncSession, user: User, *, challenge_id: str | None, methods: list[str]) -> str:
    now = datetime.now(timezone.utc)
    await db.execute(
        delete(AuthEphemeralToken).where(
            AuthEphemeralToken.token_type == TokenType.PRE_AUTH,
            AuthEphemeralToken.expires_at <= now,
        )
    )
    token = secrets.token_urlsafe(32)
    row = AuthEphemeralToken.new_pre_auth(
        token=token,
        username=user.username,
        challenge_id=challenge_id,
        methods=methods,
        expires_at=now + PRE_AUTH_TOKEN_TTL,
    )
    bind_login_step(row, user)
    db.add(row)
    await db.commit()
    return token


async def peek_pre_auth_token(db: AsyncSession, token: str, *, challenge_id: str | None, method: str) -> User:
    row = await db.scalar(select(AuthEphemeralToken).where(*_pending_mfa_token(token)))
    user, _ = await _authorize_factor(db, row, challenge_id, method)
    return user


async def consume_pre_auth_token(
    db: AsyncSession, token: str, *, challenge_id: str | None, method: str
) -> tuple[User, list[str]]:
    """Claim the token and lock the issuing account for the caller's transaction."""
    row = await db.scalar(delete(AuthEphemeralToken).where(*_pending_mfa_token(token)).returning(AuthEphemeralToken))
    try:
        return await _authorize_factor(db, row, challenge_id, method, for_update=True)
    except HTTPException:
        await db.rollback()
        raise


def _pending_mfa_token(token: str) -> tuple[ColumnElement[bool], ...]:
    return (
        AuthEphemeralToken.token == token,
        AuthEphemeralToken.token_type == TokenType.PRE_AUTH,
        AuthEphemeralToken.expires_at > datetime.now(timezone.utc),
    )


async def _authorize_factor(
    db: AsyncSession,
    row: AuthEphemeralToken | None,
    challenge_id: str | None,
    method: str,
    *,
    for_update: bool = False,
) -> tuple[User, list[str]]:
    # Challenges from older processes have no recorded methods and must be restarted.
    if row is None or not row.code_verifier or not row.challenge_id or row.challenge_id != challenge_id:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired pre-auth token")
    user = await load_login_step_user(db, row, for_update=for_update)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired pre-auth token")
    methods = row.code_verifier.split(",")
    if method not in methods:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This verification method is unavailable for this challenge")
    return user, methods
