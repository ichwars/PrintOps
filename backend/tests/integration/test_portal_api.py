"""The customer portal is a second credential path, and this file proves it (#641).

What is asserted here is the promise from the issue — "a portal user sees only
their own documents" — plus the separation that makes it structural: the portal
ignores internal credentials, foreign documents answer 404 rather than 403, and
a block or a password change ends every live session at once.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from hashlib import sha256

import pytest
from sqlalchemy import select

from backend.app.core.auth import create_access_token, get_password_hash
from backend.app.models.auth_ephemeral import PortalSession, PortalToken
from backend.app.models.business_profile import BusinessProfile
from backend.app.models.commercial_document import CommercialDocument, DocumentArtifact, DocumentPayment
from backend.app.models.customer import (
    Customer,
    CustomerAddress,
    CustomerContact,
    CustomerTask,
    PortalAccount,
)

BASE = "/api/v1/portal"
STAFF = "/api/v1/portal-accounts"
# Mutating portal routes refuse a request that did not come from the portal page.
ORIGIN = {"Origin": "http://test"}
PASSWORD = "PortalPass1!"  # noqa: S105
PDF_BYTES = b"%PDF-1.4\n% portal test\n"


async def _profile(db_session) -> BusinessProfile:
    profile = BusinessProfile(
        name="Portal profile",
        legal_name="Portal GmbH",
        country_code="DE",
        default_currency="EUR",
        default_locale="de-DE",
    )
    db_session.add(profile)
    await db_session.commit()
    return profile


async def _customer(db_session, name: str, *, status: str = "active") -> Customer:
    customer = Customer(kind="person", display_name=name, status=status, preferred_locale="de")
    db_session.add(customer)
    await db_session.commit()
    return customer


async def _document(
    db_session,
    *,
    profile: BusinessProfile,
    customer: Customer,
    number: str,
    total: str = "119.00",
    technical_status: str = "issued",
    paid: str = "0.00",
) -> CommercialDocument:
    amount = Decimal(total)
    document = CommercialDocument(
        document_type="invoice",
        business_profile_id=profile.id,
        customer_id=customer.id,
        language="de-DE",
        currency="EUR",
        technical_status=technical_status,
        payment_status="unpaid" if Decimal(paid) == 0 else "partially_paid",
        issue_date=date(2026, 7, 1),
        due_date=date(2026, 7, 15),
        number=number,
        subtotal_amount=amount,
        tax_amount=Decimal("0.00"),
        total_amount=amount,
        open_amount=amount - Decimal(paid),
    )
    db_session.add(document)
    await db_session.flush()
    if Decimal(paid) > 0:
        db_session.add(
            DocumentPayment(
                document_id=document.id,
                amount=Decimal(paid),
                currency="EUR",
                paid_at=date(2026, 7, 10),
                method="bank_transfer",
            )
        )
    await db_session.commit()
    return document


async def _artifact(
    db_session,
    document: CommercialDocument,
    *,
    content: bytes = PDF_BYTES,
    declared_sha256: str | None = None,
) -> DocumentArtifact:
    artifact = DocumentArtifact(
        document_id=document.id,
        kind="pdf",
        content_type="application/pdf",
        content=content,
        sha256=declared_sha256 or sha256(content).hexdigest(),
        validation_status="valid",
    )
    db_session.add(artifact)
    await db_session.commit()
    return artifact


async def _account(
    db_session,
    customer: Customer,
    *,
    email: str = "kunde@example.test",
    activated: bool = True,
) -> PortalAccount:
    account = PortalAccount(
        customer_id=customer.id,
        email=email,
        password_hash=get_password_hash(PASSWORD) if activated else None,
    )
    db_session.add(account)
    await db_session.commit()
    return account


async def _login(client, email: str = "kunde@example.test", password: str = PASSWORD) -> None:
    response = await client.post(
        f"{BASE}/login",
        json={"email": email, "password": password, "persistent": False},
        headers=ORIGIN,
    )
    assert response.status_code == 200, response.text


async def test_documents_show_only_the_own_customer(async_client, db_session) -> None:
    profile = await _profile(db_session)
    mine = await _customer(db_session, "Jonas Berger")
    other = await _customer(db_session, "Fremde Firma GmbH")
    await _document(db_session, profile=profile, customer=mine, number="RE-2026-0001")
    await _document(db_session, profile=profile, customer=mine, number="RE-2026-0002", technical_status="draft")
    await _document(db_session, profile=profile, customer=other, number="RE-2026-9001")
    await _account(db_session, mine)

    await _login(async_client)
    response = await async_client.get(f"{BASE}/documents")

    assert response.status_code == 200, response.text
    numbers = [item["number"] for item in response.json()["items"]]
    assert numbers == ["RE-2026-0001"]
    assert response.headers["cache-control"] == "no-store"


async def test_foreign_document_answers_not_found(async_client, db_session) -> None:
    profile = await _profile(db_session)
    mine = await _customer(db_session, "Jonas Berger")
    other = await _customer(db_session, "Fremde Firma GmbH")
    foreign = await _document(db_session, profile=profile, customer=other, number="RE-2026-9001")
    await _artifact(db_session, foreign)
    await _account(db_session, mine)

    await _login(async_client)
    response = await async_client.get(f"{BASE}/documents/{foreign.id}/pdf")

    # 404, not 403: a forbidden answer would confirm that the number exists.
    assert response.status_code == 404


async def test_own_pdf_is_delivered(async_client, db_session) -> None:
    profile = await _profile(db_session)
    mine = await _customer(db_session, "Jonas Berger")
    document = await _document(db_session, profile=profile, customer=mine, number="RE-2026-0001")
    await _artifact(db_session, document)
    await _account(db_session, mine)

    await _login(async_client)
    response = await async_client.get(f"{BASE}/documents/{document.id}/pdf")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.content == PDF_BYTES


async def test_broken_artifact_is_refused(async_client, db_session) -> None:
    profile = await _profile(db_session)
    mine = await _customer(db_session, "Jonas Berger")
    document = await _document(db_session, profile=profile, customer=mine, number="RE-2026-0001")
    # The artifact is written once and never altered; a record whose hash does
    # not match its bytes is exactly the broken state the download must refuse.
    await _artifact(db_session, document, declared_sha256="0" * 64)
    await _account(db_session, mine)

    await _login(async_client)
    response = await async_client.get(f"{BASE}/documents/{document.id}/pdf")

    assert response.status_code == 409


async def test_internal_credentials_do_not_open_the_portal(async_client, db_session) -> None:
    profile = await _profile(db_session)
    mine = await _customer(db_session, "Jonas Berger")
    await _document(db_session, profile=profile, customer=mine, number="RE-2026-0001")
    await _account(db_session, mine)

    internal = create_access_token(data={"sub": "someone-internal"})
    response = await async_client.get(f"{BASE}/session", headers={"Authorization": f"Bearer {internal}"})

    # The portal reads its own cookie only, so an internal bearer is meaningless here.
    assert response.status_code == 401


async def test_portal_cookie_cannot_be_used_as_a_bearer(async_client, db_session) -> None:
    profile = await _profile(db_session)
    mine = await _customer(db_session, "Jonas Berger")
    await _document(db_session, profile=profile, customer=mine, number="RE-2026-0001")
    await _account(db_session, mine)

    await _login(async_client)
    cookie_value = async_client.cookies.get("printops_portal_session")
    assert cookie_value

    async_client.cookies.clear()
    response = await async_client.get(f"{BASE}/session", headers={"Authorization": f"Bearer {cookie_value}"})

    assert response.status_code == 401


async def test_blocked_account_is_signed_out_immediately(async_client, db_session) -> None:
    profile = await _profile(db_session)
    mine = await _customer(db_session, "Jonas Berger")
    await _document(db_session, profile=profile, customer=mine, number="RE-2026-0001")
    account = await _account(db_session, mine)

    await _login(async_client)
    assert (await async_client.get(f"{BASE}/session")).status_code == 200

    account.is_active = False
    await db_session.commit()

    assert (await async_client.get(f"{BASE}/session")).status_code == 401


async def test_blocked_customer_cannot_sign_in(async_client, db_session) -> None:
    profile = await _profile(db_session)
    mine = await _customer(db_session, "Jonas Berger", status="blocked")
    await _document(db_session, profile=profile, customer=mine, number="RE-2026-0001")
    await _account(db_session, mine, email="gesperrt@example.test")

    response = await async_client.post(
        f"{BASE}/login",
        json={"email": "gesperrt@example.test", "password": PASSWORD, "persistent": False},
        headers=ORIGIN,
    )

    assert response.status_code == 401


async def test_password_change_ends_existing_sessions(async_client, db_session) -> None:
    profile = await _profile(db_session)
    mine = await _customer(db_session, "Jonas Berger")
    await _document(db_session, profile=profile, customer=mine, number="RE-2026-0001")
    await _account(db_session, mine)

    await _login(async_client)
    response = await async_client.post(
        f"{BASE}/me/password",
        json={"current_password": PASSWORD, "new_password": "ZweitesPasswort1!"},
        headers=ORIGIN,
    )
    assert response.status_code == 204, response.text

    assert (await async_client.get(f"{BASE}/session")).status_code == 401


async def test_change_request_becomes_a_task_and_leaves_the_address_alone(async_client, db_session) -> None:
    mine = await _customer(db_session, "Jonas Berger")
    address = CustomerAddress(
        customer_id=mine.id,
        kind="billing",
        street="Lindenstraße 14",
        postal_code="50823",
        city="Köln",
        country_code="DE",
        is_default=True,
    )
    db_session.add(address)
    await db_session.commit()
    await _account(db_session, mine)

    await _login(async_client)
    response = await async_client.post(
        f"{BASE}/me/change-request",
        json={"kind": "billing", "street": "Neue Straße 7", "postal_code": "50667", "city": "Köln"},
        headers=ORIGIN,
    )

    assert response.status_code == 202, response.text
    await db_session.refresh(address)
    assert address.street == "Lindenstraße 14"
    task = await db_session.scalar(select(CustomerTask).where(CustomerTask.customer_id == mine.id))
    assert task is not None
    assert "Neue Straße 7" in (task.details or "")


async def test_phone_saves_at_once_on_the_own_contact(async_client, db_session) -> None:
    mine = await _customer(db_session, "Jonas Berger")
    other = await _customer(db_session, "Fremde Firma")
    own_contact = CustomerContact(customer_id=mine.id, phone="0221 111", is_primary=True)
    foreign_contact = CustomerContact(customer_id=other.id, phone="0221 999", is_primary=True)
    db_session.add_all([own_contact, foreign_contact])
    await db_session.commit()
    await _account(db_session, mine)

    await _login(async_client)
    response = await async_client.put(f"{BASE}/me/phone", json={"phone": "0221 222"}, headers=ORIGIN)

    assert response.status_code == 204, response.text
    await db_session.refresh(own_contact)
    await db_session.refresh(foreign_contact)
    assert own_contact.phone == "0221 222"
    assert foreign_contact.phone == "0221 999"


async def test_closing_access_keeps_the_documents(async_client, db_session) -> None:
    profile = await _profile(db_session)
    mine = await _customer(db_session, "Jonas Berger")
    document = await _document(db_session, profile=profile, customer=mine, number="RE-2026-0001")
    account = await _account(db_session, mine)

    await _login(async_client)
    response = await async_client.post(f"{BASE}/me/close", json={"password": PASSWORD}, headers=ORIGIN)

    assert response.status_code == 204, response.text
    await db_session.refresh(account)
    assert account.closed_at is not None
    assert account.is_active is False
    assert await db_session.get(CommercialDocument, document.id) is not None


async def test_invite_token_is_single_use(async_client, db_session) -> None:
    from backend.app.core import portal_auth

    mine = await _customer(db_session, "Jonas Berger")
    account = await _account(db_session, mine, email="einladung@example.test", activated=False)

    raw = await portal_auth.issue_token(db_session, account, portal_auth.PURPOSE_INVITE)
    first = await async_client.post(
        f"{BASE}/invite/accept",
        json={"token": raw, "new_password": "ErstesPasswort1!"},
        headers=ORIGIN,
    )
    assert first.status_code == 204, first.text

    second = await async_client.post(
        f"{BASE}/invite/accept",
        json={"token": raw, "new_password": "ZweitesPasswort1!"},
        headers=ORIGIN,
    )
    assert second.status_code == 400

    stored = await db_session.scalar(select(PortalToken).where(PortalToken.account_id == account.id))
    assert stored is not None and stored.used_at is not None


async def test_mutating_route_requires_the_portal_origin(async_client, db_session) -> None:
    profile = await _profile(db_session)
    mine = await _customer(db_session, "Jonas Berger")
    await _document(db_session, profile=profile, customer=mine, number="RE-2026-0001")
    await _account(db_session, mine)

    response = await async_client.post(
        f"{BASE}/login",
        json={"email": "kunde@example.test", "password": PASSWORD, "persistent": False},
    )

    # No Origin header: a form post from elsewhere must not be able to sign in.
    assert response.status_code == 403


async def test_login_is_rate_limited(async_client, db_session) -> None:
    profile = await _profile(db_session)
    mine = await _customer(db_session, "Jonas Berger")
    await _document(db_session, profile=profile, customer=mine, number="RE-2026-0001")
    await _account(db_session, mine, email="bremse@example.test")

    statuses = []
    for _ in range(6):
        response = await async_client.post(
            f"{BASE}/login",
            json={"email": "bremse@example.test", "password": "falsch", "persistent": False},
            headers=ORIGIN,
        )
        statuses.append(response.status_code)

    assert statuses[:5] == [401] * 5
    assert statuses[5] == 429


async def test_portal_session_rows_are_hashed(async_client, db_session) -> None:
    profile = await _profile(db_session)
    mine = await _customer(db_session, "Jonas Berger")
    await _document(db_session, profile=profile, customer=mine, number="RE-2026-0001")
    await _account(db_session, mine, email="hash@example.test")

    await _login(async_client, email="hash@example.test")
    cookie_value = async_client.cookies.get("printops_portal_session")
    assert cookie_value

    stored = (await db_session.scalars(select(PortalSession))).all()
    assert stored
    assert all(row.key_hash != cookie_value for row in stored)
    assert any(row.key_hash == sha256(cookie_value.encode()).hexdigest() for row in stored)


class TestPortalGatewayExemption:
    """The portal keeps working when internal login is switched on (#641).

    `auth_middleware()` rejects every `/api/` path it does not know, before a
    route's own dependencies run. Without the exempted prefix a customer with a
    perfectly valid portal cookie would get the gateway's 401 instead of the
    portal's answer — and the staff endpoints must stay behind internal auth.
    """

    @pytest.fixture
    async def internal_auth_enabled(self, async_client) -> None:
        response = await async_client.post(
            "/api/v1/auth/setup",
            json={
                "auth_enabled": True,
                "admin_username": "portaladmin",
                "admin_password": "AdminPass1!",
            },
        )
        assert response.status_code in (200, 201), response.text

    async def test_portal_route_is_reachable_without_an_internal_token(
        self, async_client, internal_auth_enabled
    ) -> None:
        response = await async_client.post(
            f"{BASE}/password/forgot",
            json={"email": "unbekannt@example.test"},
            headers=ORIGIN,
        )

        assert response.status_code == 204, response.text

    async def test_staff_endpoint_stays_behind_internal_auth(self, async_client, internal_auth_enabled) -> None:
        response = await async_client.get(STAFF)

        assert response.status_code in (401, 403), response.text
