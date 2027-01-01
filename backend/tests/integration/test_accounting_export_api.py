"""The accounting export over the API: what a file contains and what it adds up to."""

from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import select

from backend.app.core.auth import create_access_token
from backend.app.models.bank_transaction import BankTransaction
from backend.app.models.business_profile import BusinessProfile
from backend.app.models.commercial_document import CommercialDocument, DocumentPayment
from backend.app.models.customer import Customer
from backend.app.models.group import Group
from backend.app.models.user import User

BASE = "/api/v1/accounting-export"
OPEN_ITEMS = "/api/v1/commercial-documents/open-items"
FINANCE = ["commercial_documents:read", "payments:read"]


def _table(response) -> list[dict[str, str]]:
    """Read a CSV answer as rows addressed by their header."""
    text = response.content.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text), delimiter=";"))
    header = rows[0]
    return [dict(zip(header, row, strict=True)) for row in rows[1:]]


def _amount(value: str) -> Decimal:
    return Decimal(value.replace(",", "."))


async def _headers(db_session, username: str, permissions: list[str]) -> dict[str, str]:
    group = Group(name=f"{username}-export", permissions=permissions)
    user = User(username=username, password_hash="unused", role="user")
    user.groups.append(group)
    db_session.add_all([group, user])
    await db_session.commit()
    token = create_access_token(data={"sub": username})
    return {"Authorization": f"Bearer {token}"}


async def _profile(db_session) -> tuple[BusinessProfile, Customer]:
    profile = BusinessProfile(
        name="Export profile",
        legal_name="Export GmbH",
        country_code="DE",
        default_currency="EUR",
        default_locale="de-DE",
    )
    customer = Customer(kind="company", display_name="Atelier Nord GmbH")
    db_session.add_all([profile, customer])
    await db_session.commit()
    return profile, customer


async def _invoice(
    db_session,
    *,
    profile: BusinessProfile,
    customer: Customer,
    number: str,
    total: str,
    paid: str = "0.00",
    issue_date: date = date(2026, 7, 1),
    payment_status: str | None = None,
) -> CommercialDocument:
    total_amount = Decimal(total)
    paid_amount = Decimal(paid)
    settled = total_amount - paid_amount
    document = CommercialDocument(
        document_type="invoice",
        business_profile_id=profile.id,
        customer_id=customer.id,
        language="de-DE",
        currency="EUR",
        technical_status="issued",
        payment_status=payment_status or ("unpaid" if paid_amount == 0 else "partially_paid"),
        issue_date=issue_date,
        due_date=issue_date.replace(day=28),
        number=number,
        subtotal_amount=total_amount,
        tax_amount=Decimal("0.00"),
        total_amount=total_amount,
        open_amount=settled,
    )
    db_session.add(document)
    await db_session.flush()
    if paid_amount > 0:
        db_session.add(
            DocumentPayment(
                document_id=document.id,
                amount=paid_amount,
                discount_amount=Decimal("0.00"),
                currency="EUR",
                paid_at=issue_date,
                method="bank_transfer",
                reference=f"Rechnung {number}",
            )
        )
    await db_session.commit()
    return document


async def test_the_exported_documents_add_up_to_the_open_items(async_client, db_session):
    profile, customer = await _profile(db_session)
    await _invoice(db_session, profile=profile, customer=customer, number="RE-2026-0001", total="119.00")
    await _invoice(
        db_session,
        profile=profile,
        customer=customer,
        number="RE-2026-0002",
        total="119.00",
        paid="40.00",
    )
    await _invoice(
        db_session,
        profile=profile,
        customer=customer,
        number="RE-2026-0003",
        total="59.50",
        paid="59.50",
        payment_status="paid",
    )
    headers = await _headers(db_session, "export-reader", FINANCE)

    exported = await async_client.get(f"{BASE}/documents.csv", headers=headers)
    open_items = await async_client.get(OPEN_ITEMS, headers=headers)

    assert exported.status_code == 200, exported.text
    assert open_items.status_code == 200, open_items.text
    rows = _table(exported)
    assert [row["Belegnummer"] for row in rows] == ["RE-2026-0001", "RE-2026-0002", "RE-2026-0003"]
    exported_open = sum((_amount(row["Offen"]) for row in rows if row["Waehrung"] == "EUR"), Decimal("0.00"))
    totals = {entry["currency"]: entry for entry in open_items.json()["totals"]}
    assert exported_open == Decimal(totals["EUR"]["open_amount"])
    assert exported_open == Decimal("198.00")
    # The settled invoice is still a document of the period, it just owes nothing.
    assert _amount(rows[2]["Offen"]) == Decimal("0.00")


async def test_the_period_decides_which_documents_are_exported(async_client, db_session):
    profile, customer = await _profile(db_session)
    await _invoice(
        db_session,
        profile=profile,
        customer=customer,
        number="RE-2026-0100",
        total="10.00",
        issue_date=date(2026, 6, 30),
    )
    await _invoice(
        db_session,
        profile=profile,
        customer=customer,
        number="RE-2026-0101",
        total="20.00",
        issue_date=date(2026, 7, 15),
    )
    headers = await _headers(db_session, "export-period", FINANCE)

    july = await async_client.get(
        f"{BASE}/documents.csv",
        headers=headers,
        params={"from_date": "2026-07-01", "to_date": "2026-07-31"},
    )
    empty = await async_client.get(
        f"{BASE}/documents.csv",
        headers=headers,
        params={"from_date": "2026-09-01", "to_date": "2026-09-30"},
    )

    assert [row["Belegnummer"] for row in _table(july)] == ["RE-2026-0101"]
    # A file without rows keeps its header, so an import does not have to guess.
    assert _table(empty) == []
    assert empty.content.decode("utf-8-sig").startswith("Belegnummer;")
    assert "19.07.2026" not in empty.text


async def test_a_payment_names_the_bank_entry_it_came_from(async_client, db_session):
    profile, customer = await _profile(db_session)
    document = await _invoice(
        db_session,
        profile=profile,
        customer=customer,
        number="RE-2026-0200",
        total="119.00",
        paid="119.00",
        payment_status="paid",
    )
    stored = (await db_session.scalars(select(DocumentPayment))).all()
    payment_id = stored[0].id
    db_session.add(
        BankTransaction(
            fingerprint="a" * 64,
            account_iban="DE02120300000000202051",
            booked_on=date(2026, 7, 20),
            amount=Decimal("119.00"),
            currency="EUR",
            counterparty="Atelier Nord GmbH",
            remittance="Rechnung RE-2026-0200",
            source_file_sha256="b" * 64,
            status="confirmed",
            confirmed_document_id=document.id,
            payment_id=payment_id,
        )
    )
    await db_session.commit()
    headers = await _headers(db_session, "export-payments", FINANCE)

    exported = await async_client.get(
        f"{BASE}/payments.csv",
        headers=headers,
        params={"from_date": "2026-07-01", "to_date": "2026-07-31"},
    )

    assert exported.status_code == 200, exported.text
    rows = _table(exported)
    assert len(rows) == 1
    row = rows[0]
    assert row["Belegnummer"] == "RE-2026-0200"
    assert row["Kunde"] == "Atelier Nord GmbH"
    assert _amount(row["Betrag"]) == Decimal("119.00")
    assert row["Referenz"] == "Rechnung RE-2026-0200"
    assert row["Bankbuchung"] == "20.07.2026"
    assert row["Bankkonto"] == "DE02120300000000202051"


async def test_the_export_needs_the_payment_permission_too(async_client, db_session):
    profile, customer = await _profile(db_session)
    await _invoice(db_session, profile=profile, customer=customer, number="RE-2026-0300", total="10.00")
    researcher = await _headers(db_session, "export-researcher", ["commercial_documents:read"])

    with patch("backend.app.core.auth.is_auth_enabled", return_value=True):
        denied_documents = await async_client.get(f"{BASE}/documents.csv", headers=researcher)
        denied_payments = await async_client.get(f"{BASE}/payments.csv", headers=researcher)

    assert denied_documents.status_code == 403
    assert denied_payments.status_code == 403


async def test_a_document_of_another_profile_stays_out_of_the_file(async_client, db_session):
    profile, customer = await _profile(db_session)
    other = BusinessProfile(
        name="Other profile",
        legal_name="Other GmbH",
        country_code="DE",
        default_currency="EUR",
        default_locale="de-DE",
    )
    db_session.add(other)
    await db_session.commit()
    await _invoice(db_session, profile=profile, customer=customer, number="RE-2026-0400", total="10.00")
    await _invoice(db_session, profile=other, customer=customer, number="RE-2026-0401", total="20.00")
    headers = await _headers(db_session, "export-profile", FINANCE)

    exported = await async_client.get(
        f"{BASE}/documents.csv",
        headers=headers,
        params={"business_profile_id": profile.id},
    )

    assert [row["Belegnummer"] for row in _table(exported)] == ["RE-2026-0400"]


async def test_a_cancellation_keeps_the_invoice_it_reverses(async_client, db_session):
    profile, customer = await _profile(db_session)
    invoice = await _invoice(
        db_session,
        profile=profile,
        customer=customer,
        number="RE-2026-0500",
        total="119.00",
    )
    reversal = CommercialDocument(
        document_type="cancellation_invoice",
        business_profile_id=profile.id,
        customer_id=customer.id,
        language="de-DE",
        currency="EUR",
        technical_status="issued",
        payment_status="not_applicable",
        issue_date=date(2026, 7, 1),
        number="ST-2026-0500",
        subtotal_amount=Decimal("-119.00"),
        tax_amount=Decimal("0.00"),
        total_amount=Decimal("-119.00"),
        open_amount=Decimal("-119.00"),
    )
    invoice.technical_status = "cancelled"
    db_session.add(reversal)
    await db_session.commit()
    headers = await _headers(db_session, "export-cancel", FINANCE)

    exported = await async_client.get(f"{BASE}/documents.csv", headers=headers)
    open_items = await async_client.get(OPEN_ITEMS, headers=headers)

    rows = _table(exported)
    # Both lines stay in the file: without the invoice, the period would only
    # show the reversal and report minus one hundred nineteen euro.
    assert [row["Belegnummer"] for row in rows] == ["RE-2026-0500", "ST-2026-0500"]
    assert sum((_amount(row["Gesamt"]) for row in rows), Decimal("0.00")) == Decimal("0.00")
    assert _amount(rows[1]["Gesamt"]) == Decimal("-119.00")
    # A cancelled document is owed by nobody, so it never counts as open.
    assert sum((_amount(row["Offen"]) for row in rows), Decimal("0.00")) == Decimal("0.00")
    assert open_items.json()["totals"] == []


async def test_a_formula_in_free_text_stays_text(async_client, db_session):
    profile, customer = await _profile(db_session)
    await _invoice(
        db_session,
        profile=profile,
        customer=customer,
        number="RE-2026-0600",
        total="119.00",
        paid="119.00",
        payment_status="paid",
    )
    stored = (await db_session.scalars(select(DocumentPayment))).all()
    stored[0].note = "=cmd|' /C calc'!A0"
    stored[0].reference = "@SUM(A1:A9)"
    await db_session.commit()
    headers = await _headers(db_session, "export-formula", FINANCE)

    exported = await async_client.get(f"{BASE}/payments.csv", headers=headers)

    row = _table(exported)[0]
    # A quoted cell is still evaluated by Excel, so the value itself is defused.
    assert row["Notiz"] == "'=cmd|' /C calc'!A0"
    assert row["Referenz"] == "'@SUM(A1:A9)"
    # An amount keeps its leading minus: that is a number, not a formula.
    documents = await async_client.get(f"{BASE}/documents.csv", headers=headers)
    assert _amount(_table(documents)[0]["Gesamt"]) == Decimal("119.00")
