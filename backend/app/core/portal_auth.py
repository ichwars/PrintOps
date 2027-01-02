"""Customer-portal credentials, kept structurally apart from internal auth (#641).

Why a second module instead of a role on ``User``: ``core.auth`` reads exactly
two things — the ``Authorization`` header and the internal ``printops_session``
cookie. Neither can carry one of these sessions, so an internal endpoint cannot
authorise a portal visitor even if a route forgets a permission check. In the
other direction ``require_portal_account`` reads only the portal cookie, so an
internal user never lands in a portal route. The separation is the shape of the
code, not a rule someone has to remember.

Everything here is deliberately small and boring: hashed cookie values, hashed
single-use links, and the same sliding-window rate limiting the internal login
uses (``AuthRateLimitEvent``) with portal-specific event types.
"""

from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import URL

from backend.app.core.auth import (
    _TRUSTED_PROXY_IPS,
    _cookie_secure,
    dummy_hash,
    get_password_hash,
    verify_password,
)
from backend.app.core.config import settings
from backend.app.core.database import DB_SESSION
from backend.app.models.auth_ephemeral import AuthRateLimitEvent, EventType, PortalSession, PortalToken
from backend.app.models.customer import Customer, PortalAccount

PORTAL_COOKIE = "printops_portal_session"
# `__Host-` would require Path=/, and the portal cookie is deliberately scoped to
# the portal API; `__Secure-` still pins the cookie to HTTPS and allows the path.
SECURE_PORTAL_COOKIE = "__Secure-printops_portal_session"
COOKIE_VALUE_RE = re.compile(r"[A-Za-z0-9_-]{43}")

# A customer looks at invoices a few times a month, so a default session that
# ends the same evening is plenty; "stay signed in" is the 30-day option.
PORTAL_SESSION_HOURS = 12
PORTAL_PERSISTENT_DAYS = 30

PURPOSE_INVITE = "invite"
PURPOSE_RESET = "reset"
INVITE_TTL = timedelta(days=14)
RESET_TTL = timedelta(minutes=60)

PORTAL_LOGIN_ATTEMPTS = 5
PORTAL_LOGIN_IP_ATTEMPTS = 20
PORTAL_MAIL_ATTEMPTS = 3
PORTAL_LOCKOUT_WINDOW = timedelta(minutes=15)
PORTAL_MAIL_WINDOW = timedelta(minutes=10)

MEMORY_LIMITER_HINT = "sliding window over auth_rate_limit_events"


def _utc(value: datetime | None) -> datetime | None:
    """Treat stored timestamps as UTC; SQLite hands them back naive."""
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def portal_cookie_path() -> str:
    """Scope the cookie to the portal API only.

    ``api_prefix`` is configurable, so the path is derived instead of hardcoded:
    a fixed ``/api/v1`` would silently stop sending the cookie in an
    installation that moved the prefix.
    """
    return f"{settings.api_prefix.rstrip('/')}/portal"


def portal_cookie_name(request: Request) -> str:
    return SECURE_PORTAL_COOKIE if _cookie_secure(request) else PORTAL_COOKIE


def client_ip(request: Request) -> str:
    """Client address, honouring ``X-Forwarded-For`` only behind a trusted proxy."""
    peer = request.client.host if request.client else "unknown"
    if peer in _TRUSTED_PROXY_IPS:
        forwarded = request.headers.get("X-Forwarded-For", "")
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    return peer


def _hash(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def _new_secret() -> str:
    return secrets.token_urlsafe(32)


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Portalanmeldung erforderlich",
    )


def _origin(value: str) -> tuple[str, str, int] | None:
    """Reduce an ``Origin`` header to (scheme, host, port), or None if unusable."""
    try:
        url = URL(value)
        if url.scheme not in {"http", "https"} or not url.hostname:
            return None
        if url.username is not None or url.path or url.query or url.fragment:
            return None
        port = url.port if url.port is not None else (443 if url.scheme == "https" else 80)
        return url.scheme, url.hostname, port
    except ValueError:
        return None


def request_origin(request: Request) -> tuple[str, str, int] | None:
    scheme = "https" if portal_cookie_name(request) == SECURE_PORTAL_COOKIE else "http"
    try:
        port = request.url.port
    except ValueError:
        return None
    host = request.url.hostname
    if not host:
        return None
    if settings.printops_public_origin:
        # A declared public origin is authoritative; an unparsable value fails closed.
        return _origin(settings.printops_public_origin)
    return scheme, host, port if port is not None else (443 if scheme == "https" else 80)


def portal_same_origin(request: Request) -> bool:
    site = request.headers.get("Sec-Fetch-Site")
    if site is not None and site != "same-origin":
        return False
    origin = _origin(request.headers.get("Origin", ""))
    if origin is None:
        return False
    expected = request_origin(request)
    return expected is not None and origin == expected


async def require_portal_origin(request: Request) -> None:
    """Reject a mutating portal request that did not come from our own page."""
    if not portal_same_origin(request):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Ungültiger Ursprung")


async def check_limit(
    db: AsyncSession,
    key: str,
    event_type: EventType,
    *,
    max_events: int,
    window: timedelta,
) -> None:
    cutoff = datetime.now(timezone.utc) - window
    result = await db.execute(
        select(AuthRateLimitEvent.id).where(
            AuthRateLimitEvent.username == key.lower(),
            AuthRateLimitEvent.event_type == event_type,
            AuthRateLimitEvent.occurred_at > cutoff,
        )
    )
    if len(result.scalars().all()) >= max_events:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Zu viele Versuche. Bitte später erneut versuchen.",
        )


async def record_limit(db: AsyncSession, key: str, event_type: EventType) -> None:
    db.add(AuthRateLimitEvent(username=key.lower(), event_type=event_type))
    await db.commit()


async def clear_limit(db: AsyncSession, key: str, event_type: EventType) -> None:
    await db.execute(
        delete(AuthRateLimitEvent).where(
            AuthRateLimitEvent.username == key.lower(),
            AuthRateLimitEvent.event_type == event_type,
        )
    )
    await db.commit()


async def find_account_by_email(db: AsyncSession, email: str) -> PortalAccount | None:
    from backend.app.core.text_normalization import normalize_case_insensitive_key

    return await db.scalar(
        select(PortalAccount).where(PortalAccount.email_key == normalize_case_insensitive_key(email))
    )


async def verify_account_password(account: PortalAccount | None, password: str) -> bool:
    """Verify without leaking whether the address exists.

    A missing account or a not-yet-activated one (no hash) burns the same
    PBKDF2 work as a wrong password, so response time cannot be used to
    enumerate customers.
    """
    if account is None or not account.password_hash:
        verify_password(password, dummy_hash())
        return False
    return verify_password(password, account.password_hash)


async def account_may_sign_in(db: AsyncSession, account: PortalAccount | None) -> bool:
    """Account flags plus the customer's block state, for the sign-in decision.

    A blocked customer keeps a valid account row; without this check the portal
    would hand out a cookie for a customer the internal app refuses to serve.
    """
    if account is None or not account.is_active or account.closed_at is not None:
        return False
    if not account.password_hash:
        return False
    customer = await db.get(Customer, account.customer_id)
    return customer is not None and customer.status != "blocked"


def _set_cookie(response: Response, request: Request, value: str, lifetime: timedelta | None) -> None:
    response.set_cookie(
        key=portal_cookie_name(request),
        value=value,
        max_age=int(lifetime.total_seconds()) if lifetime is not None else None,
        httponly=True,
        secure=_cookie_secure(request),
        samesite="lax",
        path=portal_cookie_path(),
    )


async def start_session(
    db: AsyncSession,
    account: PortalAccount,
    request: Request,
    response: Response,
    *,
    persistent: bool = False,
) -> datetime:
    """Mint an opaque session, store its hash, and hand the cookie out once."""
    now = datetime.now(timezone.utc)
    lifetime = timedelta(days=PORTAL_PERSISTENT_DAYS) if persistent else timedelta(hours=PORTAL_SESSION_HOURS)
    expires_at = now + lifetime
    raw = _new_secret()
    db.add(
        PortalSession(
            key_hash=_hash(raw),
            account_id=account.id,
            created_at=now,
            last_seen_at=now,
            expires_at=expires_at,
            client_ip=client_ip(request)[:64],
            user_agent=(request.headers.get("user-agent") or "")[:255] or None,
        )
    )
    account.last_login_at = now
    await db.commit()
    _set_cookie(response, request, raw, lifetime if persistent else None)
    return expires_at


async def end_session(db: AsyncSession, request: Request, response: Response) -> None:
    raw = request.cookies.get(portal_cookie_name(request))
    if raw and COOKIE_VALUE_RE.fullmatch(raw):
        await db.execute(delete(PortalSession).where(PortalSession.key_hash == _hash(raw)))
        await db.commit()
    response.delete_cookie(
        key=portal_cookie_name(request),
        path=portal_cookie_path(),
        httponly=True,
        secure=_cookie_secure(request),
        samesite="lax",
    )


async def drop_account_sessions(db: AsyncSession, account: PortalAccount) -> None:
    await db.execute(delete(PortalSession).where(PortalSession.account_id == account.id))
    await db.commit()


async def set_password(db: AsyncSession, account: PortalAccount, password: str) -> None:
    """Set a password and cut every live session and pending link at once."""
    now = datetime.now(timezone.utc)
    account.password_hash = get_password_hash(password)
    account.password_changed_at = now
    account.sessions_invalidated_at = now
    await db.execute(delete(PortalSession).where(PortalSession.account_id == account.id))
    await db.execute(
        delete(PortalToken).where(
            PortalToken.account_id == account.id,
            PortalToken.purpose == PURPOSE_RESET,
        )
    )
    await db.commit()


async def issue_token(
    db: AsyncSession,
    account: PortalAccount,
    purpose: str,
    *,
    issued_by_user_id: int | None = None,
) -> str:
    """Create a single-use link value; only its hash is stored."""
    now = datetime.now(timezone.utc)
    ttl = INVITE_TTL if purpose == PURPOSE_INVITE else RESET_TTL
    raw = _new_secret()
    await db.execute(
        delete(PortalToken).where(
            PortalToken.account_id == account.id,
            PortalToken.purpose == purpose,
            PortalToken.used_at.is_(None),
        )
    )
    db.add(
        PortalToken(
            token_hash=_hash(raw),
            account_id=account.id,
            purpose=purpose,
            issued_by_user_id=issued_by_user_id,
            created_at=now,
            expires_at=now + ttl,
        )
    )
    if purpose == PURPOSE_INVITE:
        account.invited_at = now
    await db.commit()
    return raw


async def consume_token(db: AsyncSession, raw: str, purpose: str) -> PortalAccount:
    """Spend a link value and return its account, or refuse."""
    now = datetime.now(timezone.utc)
    token = await db.scalar(select(PortalToken).where(PortalToken.token_hash == _hash(raw)))
    invalid = HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Dieser Link ist ungültig oder abgelaufen.",
    )
    if token is None or token.purpose != purpose or token.used_at is not None:
        raise invalid
    expires_at = _utc(token.expires_at)
    if expires_at is None or expires_at <= now:
        raise invalid
    account = await db.get(PortalAccount, token.account_id)
    if account is None or account.closed_at is not None or not account.is_active:
        raise invalid
    token.used_at = now
    await db.commit()
    return account


async def purge_expired(db: AsyncSession) -> None:
    """Drop expired sessions and links; called on login, so it cannot pile up."""
    now = datetime.now(timezone.utc)
    await db.execute(delete(PortalSession).where(PortalSession.expires_at <= now))
    await db.execute(delete(PortalToken).where(PortalToken.expires_at <= now))
    await db.commit()


async def require_portal_account(
    request: Request,
    db: AsyncSession = DB_SESSION,
) -> PortalAccount:
    """Resolve the signed-in portal account from the portal cookie alone.

    The account's ``customer_id`` returned here is the only source a portal
    query may filter on; taking it from the path or the body would be an IDOR.
    """
    raw = request.cookies.get(portal_cookie_name(request))
    if not raw or not COOKIE_VALUE_RE.fullmatch(raw):
        raise _unauthorized()

    session = await db.scalar(select(PortalSession).where(PortalSession.key_hash == _hash(raw)))
    now = datetime.now(timezone.utc)
    if session is None:
        raise _unauthorized()
    expires_at = _utc(session.expires_at)
    if expires_at is None or expires_at <= now:
        raise _unauthorized()

    account = await db.get(PortalAccount, session.account_id)
    if account is None or not account.is_active or account.closed_at is not None:
        raise _unauthorized()

    invalidated_at = _utc(account.sessions_invalidated_at)
    if invalidated_at is not None and (_utc(session.created_at) or now) <= invalidated_at:
        raise _unauthorized()

    customer = await db.get(Customer, account.customer_id)
    if customer is None or customer.status == "blocked":
        raise _unauthorized()
    request.state.portal_expires_at = expires_at
    return account


async def close_account(db: AsyncSession, account: PortalAccount) -> None:
    """Close the login for good.

    Documents are untouched on purpose: retention decides their fate, not the
    customer's wish to stop signing in.
    """
    now = datetime.now(timezone.utc)
    account.is_active = False
    account.closed_at = now
    account.sessions_invalidated_at = now
    await db.execute(delete(PortalSession).where(PortalSession.account_id == account.id))
    await db.commit()


PortalAuth = Annotated[PortalAccount, Depends(require_portal_account)]
PortalOrigin = Annotated[None, Depends(require_portal_origin)]
