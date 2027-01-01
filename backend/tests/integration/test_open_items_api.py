"""Open items over the API: what is owed, per document and per customer."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import select

from backend.app.core.auth import create_access_token
from backend.app.models.business_profile import BusinessProfile
from backend.app.models.commercial_document import CommercialDocument, DocumentPayment, DocumentSnapshot
from backend.app.models.customer import Customer
from backend.app.models.document_configuration import DocumentConfiguration, PaymentPolicy
from backend.app.models.group import Group
from backend.app.models.user import User

BASE = "/api/v1/commercial-documents"

READ_AND_FINANCE = ["commercial_documents:read", "payments:read"]


async def _headers(db_session, username: str, permissions: list[str]) -> dict[str, str]:
    group = Group(name=f"{username}-open-items", permissions=permissions)
    user = User(username=username, password_hash="unused", role="user")
    user.groups.append(group)
    db_session.add_all([group, user])
    await db_session.commit()
    token = create_access_token(data={"sub": username})
    return {"Authorization": f"Bearer {token}"}


async def _profile(db_session) -> BusinessProfile:
    profile = BusinessProfile(
        name="Open items profile",
        legal_name="Open Items GmbH",
        country_code="DE",
        default_currency="EUR",
        default_locale="de-DE",
    )
    db_session.add(profile)
    await db_session.commit()
    return profile


def _document(profile, customer, **overrides) -> CommercialDocument:
    fields = {
        "document_type": "invoice",
        "business_profile_id": profile.id,
        "customer_id": customer.id,
        "language": "de-DE",
        "currency": "EUR",
        "technical_status": "issued",
        "payment_status": "unpaid",
        "issue_date": date(2026, 7, 1),
        "due_date": date(2026, 7, 15),
        "total_amount": Decimal("119.00"),
        "open_amount": Decimal("119.00"),
        "tax_amount": Decimal("19.00"),
        "subtotal_amount": Decimal("100.00"),
        "number": "RE-2026-0001",
    }
    fields.update(overrides)
    return CommercialDocument(**fields)


async def test_open_items_carry_due_date_payments_and_the_remaining_balance(async_client, db_session):
    profile = await _profile(db_session)
    customer = Customer(kind="company", display_name="Atelier Nord GmbH")
    db_session.add(customer)
    await db_session.flush()
    unpaid = _document(profile, customer)
    partial = _document(
        profile,
        customer,
        payment_status="partially_paid",
        open_amount=Decimal("19.00"),
        number="RE-2026-0002",
    )
    paid = _document(profile, customer, payment_status="paid", open_amount=Decimal("0.00"), number="RE-2026-0003")
    draft = _document(
        profile,
        customer,
        technical_status="draft",
        payment_status="not_applicable",
        number=None,
    )
    db_session.add_all([unpaid, partial, paid, draft])
    await db_session.flush()
    db_session.add(
        DocumentPayment(
            document_id=partial.id,
            amount=Decimal("100.00"),
            currency="EUR",
            paid_at=date(2026, 7, 10),
            method="bank_transfer",
        )
    )
    await db_session.commit()
    headers = await _headers(db_session, "open-items-reader", READ_AND_FINANCE)

    response = await async_client.get(f"{BASE}/open-items", headers=headers, params={"as_of": "2026-07-20"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["item_count"] == 2
    assert [item["document_id"] for item in body["items"]] == [unpaid.id, partial.id]
    first = body["items"][0]
    assert first["due_date"] == "2026-07-15"
    assert first["open_amount"] == "119.00"
    assert first["paid_amount"] == "0.00"
    assert first["overdue_days"] == 5
    assert first["customer_name"] == "Atelier Nord GmbH"
    second = body["items"][1]
    assert second["open_amount"] == "19.00"
    assert second["paid_amount"] == "100.00"
    assert body["totals"] == [
        {
            "currency": "EUR",
            "item_count": 2,
            "overdue_count": 2,
            "open_amount": "138.00",
            "overdue_amount": "138.00",
        }
    ]


async def test_open_items_filter_to_the_overdue_ones(async_client, db_session):
    profile = await _profile(db_session)
    customer = Customer(kind="company", display_name="Atelier Nord GmbH")
    db_session.add(customer)
    await db_session.flush()
    overdue = _document(profile, customer)
    later = _document(profile, customer, due_date=date(2026, 9, 30), number="RE-2026-0002")
    db_session.add_all([overdue, later])
    await db_session.commit()
    headers = await _headers(db_session, "open-items-overdue", READ_AND_FINANCE)

    response = await async_client.get(
        f"{BASE}/open-items",
        headers=headers,
        params={"as_of": "2026-07-20", "overdue_only": True},
    )

    assert response.status_code == 200, response.text
    assert [item["document_id"] for item in response.json()["items"]] == [overdue.id]


async def test_open_items_are_summarised_per_customer(async_client, db_session):
    profile = await _profile(db_session)
    first = Customer(kind="company", display_name="Atelier Nord GmbH")
    second = Customer(kind="company", display_name="Zweite GmbH")
    db_session.add_all([first, second])
    await db_session.flush()
    db_session.add_all(
        [
            _document(profile, first),
            _document(profile, first, open_amount=Decimal("50.00"), number="RE-2026-0002"),
            _document(profile, second, open_amount=Decimal("20.00"), number="RE-2026-0003"),
        ]
    )
    await db_session.commit()
    headers = await _headers(db_session, "open-items-customers", READ_AND_FINANCE)

    response = await async_client.get(
        f"{BASE}/open-items/by-customer",
        headers=headers,
        params={"as_of": "2026-07-20"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body[0]["customer_name"] == "Atelier Nord GmbH"
    assert body[0]["item_count"] == 2
    assert body[0]["open_amount"] == "169.00"
    assert body[0]["overdue_amount"] == "169.00"
    assert body[1]["customer_name"] == "Zweite GmbH"
    assert body[1]["open_amount"] == "20.00"


async def test_open_items_need_the_payment_permission(async_client, db_session):
    headers = await _headers(db_session, "open-items-outsider", ["commercial_documents:read"])

    with patch("backend.app.core.auth.is_auth_enabled", return_value=True):
        listing = await async_client.get(f"{BASE}/open-items", headers=headers)
        by_customer = await async_client.get(f"{BASE}/open-items/by-customer", headers=headers)

    assert listing.status_code == 403
    assert by_customer.status_code == 403


async def test_a_granted_discount_settles_the_remaining_open_amount(async_client, db_session):
    profile = await _profile(db_session)
    customer = Customer(kind="company", display_name="Atelier Nord GmbH")
    db_session.add(customer)
    await db_session.flush()
    document = _document(profile, customer)
    db_session.add(document)
    await db_session.commit()
    headers = await _headers(db_session, "open-items-payment", ["payments:manage"])

    response = await async_client.post(
        f"{BASE}/{document.id}/payments",
        headers=headers,
        json={
            "amount": "100.00",
            "paid_at": "2026-07-10",
            "method": "bank_transfer",
            "discount_amount": "19.00",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["payment_status"] == "paid"
    assert body["open_amount"] == "0.00"
    assert body["payments"][0]["amount"] == "100.00"
    assert body["payments"][0]["discount_amount"] == "19.00"
    await db_session.refresh(document)
    assert document.payment_status == "paid"
    assert document.open_amount == Decimal("0.00")


async def test_a_discount_above_the_open_amount_is_refused(async_client, db_session):
    profile = await _profile(db_session)
    customer = Customer(kind="company", display_name="Atelier Nord GmbH")
    db_session.add(customer)
    await db_session.flush()
    document = _document(profile, customer)
    db_session.add(document)
    await db_session.commit()
    headers = await _headers(db_session, "open-items-discount", ["payments:manage"])

    response = await async_client.post(
        f"{BASE}/{document.id}/payments",
        headers=headers,
        json={"amount": "1.00", "paid_at": "2026-07-10", "discount_amount": "120.00"},
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "document_command_invalid"


def _configuration(profile, version: int, days: int, percent: str, effective_from: date) -> DocumentConfiguration:
    return DocumentConfiguration(
        business_profile_id=profile.id,
        document_type="invoice",
        language="de-DE",
        version=version,
        status="active",
        effective_from=effective_from,
    )


def _payment_policy(configuration: DocumentConfiguration, days: int, percent: str) -> PaymentPolicy:
    return PaymentPolicy(
        configuration_id=configuration.id,
        early_payment_rules=[{"days": days, "percent": percent}],
    )


async def test_the_discount_follows_the_configuration_the_invoice_was_issued_under(async_client, db_session):
    profile = await _profile(db_session)
    customer = Customer(kind="company", display_name="Atelier Nord GmbH")
    db_session.add(customer)
    await db_session.flush()
    issued_configuration = _configuration(profile, 1, 10, "2.00", date(2026, 1, 1))
    successor = _configuration(profile, 2, 5, "5.00", date(2026, 7, 1))
    db_session.add_all([issued_configuration, successor])
    await db_session.flush()
    db_session.add_all(
        [
            _payment_policy(issued_configuration, 10, "2.00"),
            _payment_policy(successor, 5, "5.00"),
        ]
    )
    document = _document(profile, customer, issue_date=date(2026, 7, 15))
    db_session.add(document)
    await db_session.flush()
    db_session.add(
        DocumentSnapshot(
            document_id=document.id,
            canonical_json="{}",
            sha256="a" * 64,
            configuration_id=issued_configuration.id,
            configuration_version=1,
            tax_rule_version="2026.1",
            issued_at=datetime.now(UTC),
        )
    )
    await db_session.commit()
    headers = await _headers(db_session, "open-items-discount-terms", READ_AND_FINANCE)

    response = await async_client.get(f"{BASE}/open-items", headers=headers, params={"as_of": "2026-07-20"})

    assert response.status_code == 200, response.text
    discount = response.json()["items"][0]["discount"]
    assert discount["percent"] == "2.00"
    assert discount["days"] == 10
    assert discount["amount"] == "2.38"
    assert discount["expired"] is False


async def test_a_snapshot_without_configuration_uses_the_one_in_force(async_client, db_session):
    profile = await _profile(db_session)
    customer = Customer(kind="company", display_name="Atelier Nord GmbH")
    db_session.add(customer)
    await db_session.flush()
    current = _configuration(profile, 2, 5, "5.00", date(2026, 7, 1))
    db_session.add(current)
    await db_session.flush()
    db_session.add(_payment_policy(current, 5, "5.00"))
    document = _document(profile, customer, issue_date=date(2026, 7, 1))
    db_session.add(document)
    await db_session.flush()
    db_session.add(
        DocumentSnapshot(
            document_id=document.id,
            canonical_json="{}",
            sha256="b" * 64,
            configuration_id=None,
            configuration_version=2,
            tax_rule_version="2026.1",
            issued_at=datetime.now(UTC),
        )
    )
    await db_session.commit()
    headers = await _headers(db_session, "open-items-fallback-terms", READ_AND_FINANCE)

    response = await async_client.get(f"{BASE}/open-items", headers=headers, params={"as_of": "2026-07-20"})

    assert response.status_code == 200, response.text
    discount = response.json()["items"][0]["discount"]
    assert discount["percent"] == "5.00"
    assert discount["amount"] == "5.95"
