"""Customer-portal API: its own login, its own cookie, its own everything (#641).

Every route here takes :data:`PortalAuth`, which resolves the account from the
portal cookie only. The customer id used for filtering therefore comes from the
session and never from the request, which is what makes the "a customer sees
only their own documents" promise structural rather than a rule.

No route in this module is reachable with an internal credential, and no
internal route accepts the portal cookie.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core import portal_auth
from backend.app.core.database import DB_SESSION
from backend.app.models.auth_ephemeral import EventType
from backend.app.models.customer import Customer, PortalAccount
from backend.app.schemas.portal import (
    PortalChangeRequest,
    PortalCloseAccess,
    PortalDocumentListResponse,
    PortalForgotPassword,
    PortalLoginRequest,
    PortalMeRead,
    PortalOrderRead,
    PortalPasswordChange,
    PortalPaymentRead,
    PortalPhoneUpdate,
    PortalResetPassword,
    PortalSessionRead,
)
from backend.app.services import portal as portal_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/portal", tags=["portal"])

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


async def _session_payload(db: AsyncSession, account_id: int, expires_at: datetime) -> PortalSessionRead:
    account = await db.get(PortalAccount, account_id)
    if account is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Portalanmeldung erforderlich")
    customer = await db.get(Customer, account.customer_id)
    return PortalSessionRead(
        email=account.email,
        display_name=customer.display_name if customer is not None else account.email,
        locale=(customer.preferred_locale if customer is not None else "de") or "de",
        expires_at=expires_at,
    )


@router.post("/login", response_model=PortalSessionRead)
async def portal_login(
    payload: PortalLoginRequest,
    request: Request,
    response: Response,
    _: portal_auth.PortalOrigin,
    db: AsyncSession = DB_SESSION,
) -> PortalSessionRead:
    email_key = payload.email.strip().lower()
    await portal_auth.check_limit(
        db,
        email_key,
        EventType.PORTAL_LOGIN_ATTEMPT,
        max_events=portal_auth.PORTAL_LOGIN_ATTEMPTS,
        window=portal_auth.PORTAL_LOCKOUT_WINDOW,
    )
    await portal_auth.check_limit(
        db,
        portal_auth.client_ip(request),
        EventType.PORTAL_LOGIN_IP,
        max_events=portal_auth.PORTAL_LOGIN_IP_ATTEMPTS,
        window=portal_auth.PORTAL_LOCKOUT_WINDOW,
    )

    account = await portal_auth.find_account_by_email(db, payload.email)
    password_ok = await portal_auth.verify_account_password(account, payload.password)
    # The password is always verified first so a blocked account and a wrong
    # password cost the same time and answer the same.
    usable = await portal_auth.account_may_sign_in(db, account)
    if not password_ok or not usable or account is None:
        await portal_auth.record_limit(db, email_key, EventType.PORTAL_LOGIN_ATTEMPT)
        await portal_auth.record_limit(db, portal_auth.client_ip(request), EventType.PORTAL_LOGIN_IP)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="E-Mail oder Passwort ist falsch",
        )

    await portal_auth.clear_limit(db, email_key, EventType.PORTAL_LOGIN_ATTEMPT)
    await portal_auth.clear_limit(db, portal_auth.client_ip(request), EventType.PORTAL_LOGIN_IP)
    await portal_auth.purge_expired(db)

    refreshed = await db.get(PortalAccount, account.id)
    if refreshed is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Konto nicht verfügbar")
    expires_at = await portal_auth.start_session(
        db,
        refreshed,
        request,
        response,
        persistent=payload.persistent,
    )
    response.headers.update(NO_STORE)
    return await _session_payload(db, refreshed.id, expires_at)


@router.get("/session", response_model=PortalSessionRead)
async def portal_session(
    request: Request,
    response: Response,
    account: portal_auth.PortalAuth,
    db: AsyncSession = DB_SESSION,
) -> PortalSessionRead:
    # ``require_portal_account`` already resolved the session; its expiry is
    # parked on the request state so the route does not read the table twice.
    expires_at = getattr(request.state, "portal_expires_at", None) or datetime.now(timezone.utc)
    response.headers.update(NO_STORE)
    return await _session_payload(db, account.id, expires_at)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def portal_logout(
    request: Request,
    response: Response,
    _: portal_auth.PortalOrigin,
    db: AsyncSession = DB_SESSION,
) -> Response:
    await portal_auth.end_session(db, request, response)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/documents", response_model=PortalDocumentListResponse)
async def portal_documents(
    response: Response,
    account: portal_auth.PortalAuth,
    db: AsyncSession = DB_SESSION,
    kind: str | None = Query(default=None, max_length=32),
) -> PortalDocumentListResponse:
    items, truncated = await portal_service.list_documents(db, account, kind=kind)
    response.headers.update(NO_STORE)
    return PortalDocumentListResponse(items=items, truncated=truncated)


@router.get("/documents/{document_id}/pdf")
async def portal_document_pdf(
    document_id: int,
    account: portal_auth.PortalAuth,
    db: AsyncSession = DB_SESSION,
) -> Response:
    content, number = await portal_service.document_pdf(db, account, document_id)
    safe_number = "".join(character for character in number if character.isalnum() or character in "-._") or "beleg"
    return Response(
        content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{safe_number}.pdf"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@router.get("/orders", response_model=list[PortalOrderRead])
async def portal_orders(
    response: Response,
    account: portal_auth.PortalAuth,
    db: AsyncSession = DB_SESSION,
) -> list[PortalOrderRead]:
    response.headers.update(NO_STORE)
    return await portal_service.list_orders(db, account)


@router.get("/payments", response_model=list[PortalPaymentRead])
async def portal_payments(
    response: Response,
    account: portal_auth.PortalAuth,
    db: AsyncSession = DB_SESSION,
) -> list[PortalPaymentRead]:
    response.headers.update(NO_STORE)
    return await portal_service.list_payments(db, account)


@router.get("/me", response_model=PortalMeRead)
async def portal_me(
    response: Response,
    account: portal_auth.PortalAuth,
    db: AsyncSession = DB_SESSION,
) -> PortalMeRead:
    response.headers.update(NO_STORE)
    return await portal_service.account_me(db, account)


@router.put("/me/phone", status_code=status.HTTP_204_NO_CONTENT)
async def portal_phone(
    payload: PortalPhoneUpdate,
    _origin: portal_auth.PortalOrigin,
    account: portal_auth.PortalAuth,
    db: AsyncSession = DB_SESSION,
) -> None:
    await portal_service.save_phone(db, account, payload.phone)


@router.post("/me/change-request", status_code=status.HTTP_202_ACCEPTED)
async def portal_change_request(
    payload: PortalChangeRequest,
    _origin: portal_auth.PortalOrigin,
    account: portal_auth.PortalAuth,
    db: AsyncSession = DB_SESSION,
) -> dict[str, str]:
    if payload.kind == "email" and not payload.email:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="E-Mail fehlt")
    await portal_service.record_change_request(db, account, payload)
    return {"status": "angenommen"}


@router.post("/me/password", status_code=status.HTTP_204_NO_CONTENT)
async def portal_password(
    payload: PortalPasswordChange,
    _origin: portal_auth.PortalOrigin,
    account: portal_auth.PortalAuth,
    db: AsyncSession = DB_SESSION,
) -> Response:
    if not await portal_auth.verify_account_password(account, payload.current_password):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Aktuelles Passwort ist falsch")
    await portal_auth.set_password(db, account, payload.new_password)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/me/close", status_code=status.HTTP_204_NO_CONTENT)
async def portal_close_access(
    payload: PortalCloseAccess,
    request: Request,
    response: Response,
    _origin: portal_auth.PortalOrigin,
    account: portal_auth.PortalAuth,
    db: AsyncSession = DB_SESSION,
) -> Response:
    """Close the login at once; the documents stay, the retention rule decides them."""
    if not await portal_auth.verify_account_password(account, payload.password):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Passwort ist falsch")
    await portal_auth.close_account(db, account)
    await portal_auth.end_session(db, request, response)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/password/forgot", status_code=status.HTTP_204_NO_CONTENT)
async def portal_forgot_password(
    payload: PortalForgotPassword,
    request: Request,
    _origin: portal_auth.PortalOrigin,
    db: AsyncSession = DB_SESSION,
) -> Response:
    """Always 204: the answer must not tell anyone whether an address exists."""
    email_key = payload.email.strip().lower()
    await portal_auth.check_limit(
        db,
        email_key,
        EventType.PORTAL_MAIL_SEND,
        max_events=portal_auth.PORTAL_MAIL_ATTEMPTS,
        window=portal_auth.PORTAL_MAIL_WINDOW,
    )
    await portal_auth.check_limit(
        db,
        portal_auth.client_ip(request),
        EventType.PORTAL_MAIL_IP,
        max_events=portal_auth.PORTAL_MAIL_ATTEMPTS * 4,
        window=portal_auth.PORTAL_MAIL_WINDOW,
    )
    await portal_auth.record_limit(db, email_key, EventType.PORTAL_MAIL_SEND)
    await portal_auth.record_limit(db, portal_auth.client_ip(request), EventType.PORTAL_MAIL_IP)

    account = await portal_auth.find_account_by_email(db, payload.email)
    if account is not None and account.is_active and account.closed_at is None:
        raw = await portal_auth.issue_token(db, account, portal_auth.PURPOSE_RESET)
        locale = await portal_service.account_locale(db, account)
        await portal_service.send_portal_mail(
            db,
            account,
            purpose=portal_auth.PURPOSE_RESET,
            link=portal_service.portal_link(
                portal_service.public_base_url(request), raw, "/portal", portal_auth.PURPOSE_RESET
            ),
            locale=locale,
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/password/reset", status_code=status.HTTP_204_NO_CONTENT)
async def portal_reset_password(
    payload: PortalResetPassword,
    _origin: portal_auth.PortalOrigin,
    db: AsyncSession = DB_SESSION,
) -> Response:
    account = await portal_auth.consume_token(db, payload.token, portal_auth.PURPOSE_RESET)
    await portal_auth.set_password(db, account, payload.new_password)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/invite/accept", status_code=status.HTTP_204_NO_CONTENT)
async def portal_accept_invite(
    payload: PortalResetPassword,
    _origin: portal_auth.PortalOrigin,
    db: AsyncSession = DB_SESSION,
) -> Response:
    account = await portal_auth.consume_token(db, payload.token, portal_auth.PURPOSE_INVITE)
    await portal_auth.set_password(db, account, payload.new_password)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
