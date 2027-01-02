"""Internal surface for portal accounts: create, invite, block, delete (#641).

These routes are the only way an account comes into being, and they sit behind
the ordinary customer permissions — whoever may maintain a customer may also
manage its portal login. Nothing here is reachable with a portal cookie, because
every dependency is one of the internal ones.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core import portal_auth
from backend.app.core.auth import RequirePermissionIfAuthEnabled
from backend.app.core.database import DB_SESSION
from backend.app.core.permissions import Permission
from backend.app.models.auth_ephemeral import PortalSession, PortalToken
from backend.app.models.customer import Customer, PortalAccount
from backend.app.models.user import User
from backend.app.schemas.portal import PortalAccountCreate, PortalAccountRead, PortalInviteResponse
from backend.app.services import portal as portal_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/portal-accounts", tags=["portal"])


def _read(account: PortalAccount) -> PortalAccountRead:
    return PortalAccountRead(
        id=account.id,
        customer_id=account.customer_id,
        email=account.email,
        is_active=account.is_active,
        activated=bool(account.password_hash),
        invited_at=account.invited_at,
        last_login_at=account.last_login_at,
        closed_at=account.closed_at,
        created_at=account.created_at,
    )


async def _account_or_404(db: AsyncSession, account_id: int) -> PortalAccount:
    account = await db.get(PortalAccount, account_id)
    if account is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Portalzugang nicht gefunden")
    return account


@router.get("", response_model=list[PortalAccountRead])
async def list_portal_accounts(
    customer_id: int = Query(gt=0),
    db: AsyncSession = DB_SESSION,
    _actor: User | None = RequirePermissionIfAuthEnabled(Permission.CUSTOMERS_READ),
) -> list[PortalAccountRead]:
    accounts = (
        await db.scalars(
            select(PortalAccount).where(PortalAccount.customer_id == customer_id).order_by(PortalAccount.id)
        )
    ).all()
    return [_read(account) for account in accounts]


@router.post("", response_model=PortalAccountRead, status_code=status.HTTP_201_CREATED)
async def create_portal_account(
    payload: PortalAccountCreate,
    db: AsyncSession = DB_SESSION,
    _actor: User | None = RequirePermissionIfAuthEnabled(Permission.CUSTOMERS_MANAGE),
) -> PortalAccountRead:
    customer = await db.get(Customer, payload.customer_id)
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Kunde nicht gefunden")
    if customer.status == "blocked":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Für einen gesperrten Kunden wird kein Portalzugang angelegt",
        )
    if await portal_auth.find_account_by_email(db, payload.email) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Für diese E-Mail-Adresse gibt es bereits einen Portalzugang",
        )
    account = PortalAccount(customer_id=customer.id, email=payload.email.strip())
    db.add(account)
    await db.commit()
    await db.refresh(account)
    return _read(account)


@router.post("/{account_id}/invite", response_model=PortalInviteResponse)
async def invite_portal_account(
    account_id: int,
    request: Request,
    db: AsyncSession = DB_SESSION,
    actor: User | None = RequirePermissionIfAuthEnabled(Permission.CUSTOMERS_MANAGE),
) -> PortalInviteResponse:
    """Mail a fresh invite link; without SMTP the link comes back for hand-over."""
    account = await _account_or_404(db, account_id)
    if account.closed_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Der Zugang ist geschlossen")
    customer = await db.get(Customer, account.customer_id)
    if customer is None or customer.status == "blocked":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Für einen gesperrten Kunden wird keine Einladung versendet",
        )
    raw = await portal_auth.issue_token(
        db,
        account,
        portal_auth.PURPOSE_INVITE,
        issued_by_user_id=actor.id if actor is not None else None,
    )
    link = portal_service.portal_link(
        portal_service.public_base_url(request), raw, "/portal", portal_auth.PURPOSE_INVITE
    )
    locale = await portal_service.account_locale(db, account)
    mailed = await portal_service.send_portal_mail(
        db,
        account,
        purpose=portal_auth.PURPOSE_INVITE,
        link=link,
        locale=locale,
    )
    if not mailed:
        logger.info("Portal-Einladung für Konto %s nicht versendet; Link wird ausgegeben", account.id)
    return PortalInviteResponse(mailed=mailed, link=None if mailed else link)


@router.post("/{account_id}/block", response_model=PortalAccountRead)
async def block_portal_account(
    account_id: int,
    db: AsyncSession = DB_SESSION,
    _actor: User | None = RequirePermissionIfAuthEnabled(Permission.CUSTOMERS_MANAGE),
) -> PortalAccountRead:
    account = await _account_or_404(db, account_id)
    account.is_active = False
    account.sessions_invalidated_at = datetime.now(timezone.utc)
    await db.execute(delete(PortalSession).where(PortalSession.account_id == account.id))
    await db.commit()
    await db.refresh(account)
    return _read(account)


@router.post("/{account_id}/unblock", response_model=PortalAccountRead)
async def unblock_portal_account(
    account_id: int,
    db: AsyncSession = DB_SESSION,
    _actor: User | None = RequirePermissionIfAuthEnabled(Permission.CUSTOMERS_MANAGE),
) -> PortalAccountRead:
    account = await _account_or_404(db, account_id)
    account.is_active = True
    account.closed_at = None
    account.sessions_invalidated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(account)
    return _read(account)


@router.delete("/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_portal_account(
    account_id: int,
    db: AsyncSession = DB_SESSION,
    _actor: User | None = RequirePermissionIfAuthEnabled(Permission.CUSTOMERS_MANAGE),
) -> Response:
    account = await _account_or_404(db, account_id)
    # Sessions and tokens go first: SQLite does not enforce the FK cascade by
    # default, and a live invite link must not outlive its account — a reused
    # integer id would let it open the next customer's portal.
    await db.execute(delete(PortalSession).where(PortalSession.account_id == account.id))
    await db.execute(delete(PortalToken).where(PortalToken.account_id == account.id))
    await db.delete(account)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
