"""CAMT import over the API: proposal, confirmation and what stays open."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import func, select

from backend.app.core.auth import create_access_token
from backend.app.models.bank_transaction import BankTransaction
from backend.app.models.business_profile import BusinessProfile
from backend.app.models.commercial_document import CommercialDocument, DocumentPayment
from backend.app.models.customer import Customer
from backend.app.models.group import Group
from backend.app.models.user import User

BASE = "/api/v1/bank-transactions"
FINANCE = ["payments:read"]
STATEMENT_NAME = "umsatz-2026-07.xml"


def _statement(*entries: str) -> bytes:
    body = "".join(entries)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.08">'
        "<BkToCstmrStmt><Stmt><Acct><Id><IBAN>DE02120300000000202051</IBAN></Id></Acct>"
        f"{body}"
        "</Stmt></BkToCstmrStmt></Document>"
    ).encode()


def _entry(amount: str, reference: str, booked_on: str = "2026-07-20", currency: str = "EUR") -> str:
    return (
        "<Ntry>"
        f'<Amt Ccy="{currency}">{amount}</Amt>'
        "<CdtDbtInd>CRDT</CdtDbtInd>"
        f"<BookgDt><Dt>{booked_on}</Dt></BookgDt>"
        "<NtryDtls><TxDtls>"
        f"<RmtInf><Ustrd>{reference}</Ustrd></RmtInf>"
        "<RltdPties><Dbtr><Nm>Atelier Nord GmbH</Nm></Dbtr></RltdPties>"
        "</TxDtls></NtryDtls>"
        "</Ntry>"
    )


async def _headers(db_session, username: str, permissions: list[str]) -> dict[str, str]:
    group = Group(name=f"{username}-bank", permissions=permissions)
    user = User(username=username, password_hash="unused", role="user")
    user.groups.append(group)
    db_session.add_all([group, user])
    await db_session.commit()
    token = create_access_token(data={"sub": username})
    return {"Authorization": f"Bearer {token}"}


async def _invoice(db_session, *, number: str, total: str, status: str = "unpaid") -> CommercialDocument:
    profile = BusinessProfile(
        name="Bank profile",
        legal_name="Bank GmbH",
        country_code="DE",
        default_currency="EUR",
        default_locale="de-DE",
    )
    customer = Customer(kind="company", display_name="Atelier Nord GmbH")
    db_session.add_all([profile, customer])
    await db_session.flush()
    document = CommercialDocument(
        document_type="invoice",
        business_profile_id=profile.id,
        customer_id=customer.id,
        language="de-DE",
        currency="EUR",
        technical_status="issued",
        payment_status=status,
        issue_date=date(2026, 7, 1),
        due_date=date(2026, 7, 15),
        number=number,
        subtotal_amount=Decimal(total),
        tax_amount=Decimal("0.00"),
        total_amount=Decimal(total),
        open_amount=Decimal(total),
    )
    db_session.add(document)
    await db_session.commit()
    return document


async def test_an_import_proposes_a_match_without_booking_anything(async_client, db_session):
    document = await _invoice(db_session, number="RE-2026-0001", total="119.00")
    headers = await _headers(db_session, "bank-importer", [*FINANCE, "payments:manage"])

    response = await async_client.post(
        f"{BASE}/camt",
        headers=headers,
        files={"file": (STATEMENT_NAME, _statement(_entry("119.00", "Rechnung RE-2026-0001")), "application/xml")},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["imported"] == 1
    assert body["duplicates"] == 0
    assert body["proposed"] == 1
    assert body["unmatched"] == 0
    entry = body["transactions"][0]
    assert entry["proposed_document_id"] == document.id
    assert entry["proposal_reason"] == "invoice_number_in_remittance"
    assert entry["status"] == "proposed"

    # Nothing is booked by the import itself.
    payments = await db_session.scalar(select(func.count()).select_from(DocumentPayment))
    assert payments == 0
    refreshed = await db_session.get(CommercialDocument, document.id)
    await db_session.refresh(refreshed)
    assert refreshed.payment_status == "unpaid"


async def test_the_same_statement_twice_adds_nothing(async_client, db_session):
    await _invoice(db_session, number="RE-2026-0001", total="119.00")
    headers = await _headers(db_session, "bank-twice", [*FINANCE, "payments:manage"])
    files = {"file": (STATEMENT_NAME, _statement(_entry("119.00", "Rechnung RE-2026-0001")), "application/xml")}

    first = await async_client.post(f"{BASE}/camt", headers=headers, files=files)
    second = await async_client.post(
        f"{BASE}/camt",
        headers=headers,
        files={
            "file": (
                STATEMENT_NAME,
                _statement(_entry("119.00", "Rechnung RE-2026-0001")),
                "application/xml",
            )
        },
    )

    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    assert second.json()["imported"] == 0
    assert second.json()["duplicates"] == 1
    rows = await db_session.scalar(select(func.count()).select_from(BankTransaction))
    assert rows == 1


async def test_a_confirmed_entry_pays_the_invoice(async_client, db_session):
    document = await _invoice(db_session, number="RE-2026-0001", total="119.00")
    headers = await _headers(db_session, "bank-confirm", [*FINANCE, "payments:manage"])
    imported = await async_client.post(
        f"{BASE}/camt",
        headers=headers,
        files={"file": (STATEMENT_NAME, _statement(_entry("119.00", "Rechnung RE-2026-0001")), "application/xml")},
    )
    entry = imported.json()["transactions"][0]

    confirmed = await async_client.post(
        f"{BASE}/{entry['id']}/confirm",
        headers=headers,
        json={"document_id": entry["proposed_document_id"], "note": "bestätigt"},
    )

    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["status"] == "confirmed"
    assert body["confirmed_document_id"] == document.id
    assert body["payment_id"] is not None

    refreshed = await db_session.get(CommercialDocument, document.id)
    await db_session.refresh(refreshed)
    assert refreshed.payment_status == "paid"
    assert refreshed.open_amount == Decimal("0.00")
    payments = (await db_session.scalars(select(DocumentPayment))).all()
    assert len(payments) == 1
    assert payments[0].amount == Decimal("119.00")
    assert payments[0].paid_at == date(2026, 7, 20)


async def test_a_confirmed_entry_cannot_be_booked_twice(async_client, db_session):
    document = await _invoice(db_session, number="RE-2026-0001", total="119.00")
    headers = await _headers(db_session, "bank-double-confirm", [*FINANCE, "payments:manage"])
    imported = await async_client.post(
        f"{BASE}/camt",
        headers=headers,
        files={"file": (STATEMENT_NAME, _statement(_entry("119.00", "Rechnung RE-2026-0001")), "application/xml")},
    )
    entry = imported.json()["transactions"][0]
    payload = {"document_id": document.id}

    first = await async_client.post(f"{BASE}/{entry['id']}/confirm", headers=headers, json=payload)
    second = await async_client.post(f"{BASE}/{entry['id']}/confirm", headers=headers, json=payload)

    assert first.status_code == 200, first.text
    assert second.status_code == 422, second.text
    payments = await db_session.scalar(select(func.count()).select_from(DocumentPayment))
    assert payments == 1


async def test_an_entry_without_a_match_stays_visible(async_client, db_session):
    await _invoice(db_session, number="RE-2026-0001", total="119.00")
    headers = await _headers(db_session, "bank-unmatched", [*FINANCE, "payments:manage"])
    imported = await async_client.post(
        f"{BASE}/camt",
        headers=headers,
        files={"file": (STATEMENT_NAME, _statement(_entry("77.77", "Zahlung ohne Bezug")), "application/xml")},
    )
    assert imported.json()["unmatched"] == 1
    entry = imported.json()["transactions"][0]
    assert entry["status"] == "unmatched"
    assert entry["proposed_document_id"] is None

    listed = await async_client.get(f"{BASE}", headers=headers, params={"status": "unmatched"})

    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()] == [entry["id"]]


async def test_listing_needs_the_read_permission_and_import_needs_manage(async_client, db_session):
    researcher = await _headers(db_session, "bank-researcher", ["commercial_documents:read"])
    reader = await _headers(db_session, "bank-reader", FINANCE)

    with patch("backend.app.core.auth.is_auth_enabled", return_value=True):
        listing = await async_client.get(f"{BASE}", headers=reader)
        denied_listing = await async_client.get(f"{BASE}", headers=researcher)
        denied_import = await async_client.post(
            f"{BASE}/camt",
            headers=reader,
            files={"file": (STATEMENT_NAME, _statement(_entry("1.00", "egal")), "application/xml")},
        )

    assert listing.status_code == 200
    assert denied_listing.status_code == 403
    assert denied_import.status_code == 403


async def test_an_unreadable_statement_is_refused(async_client, db_session):
    headers = await _headers(db_session, "bank-broken", [*FINANCE, "payments:manage"])

    response = await async_client.post(
        f"{BASE}/camt",
        headers=headers,
        files={"file": (STATEMENT_NAME, b"<html>kein Auszug</html>", "application/xml")},
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "bank_statement_invalid"


async def test_confirming_across_currencies_is_refused(async_client, db_session):
    document = await _invoice(db_session, number="RE-2026-0001", total="119.00")
    headers = await _headers(db_session, "bank-currency", [*FINANCE, "payments:manage"])
    imported = await async_client.post(
        f"{BASE}/camt",
        headers=headers,
        files={
            "file": (STATEMENT_NAME, _statement(_entry("119.00", "Rechnung RE-2026-0001", currency="USD")), "text/xml")
        },
    )
    entry = imported.json()["transactions"][0]
    assert entry["currency"] == "USD"

    confirmed = await async_client.post(
        f"{BASE}/{entry['id']}/confirm",
        headers=headers,
        json={"document_id": document.id},
    )

    assert confirmed.status_code == 422, confirmed.text
    assert "currenc" in confirmed.json()["detail"]["message"].lower()
    payments = await db_session.scalar(select(func.count()).select_from(DocumentPayment))
    assert payments == 0


async def test_confirming_a_missing_invoice_answers_not_found(async_client, db_session):
    await _invoice(db_session, number="RE-2026-0001", total="119.00")
    headers = await _headers(db_session, "bank-missing-doc", [*FINANCE, "payments:manage"])
    imported = await async_client.post(
        f"{BASE}/camt",
        headers=headers,
        files={"file": (STATEMENT_NAME, _statement(_entry("119.00", "Rechnung RE-2026-0001")), "text/xml")},
    )
    entry = imported.json()["transactions"][0]

    confirmed = await async_client.post(
        f"{BASE}/{entry['id']}/confirm",
        headers=headers,
        json={"document_id": 999_999},
    )

    assert confirmed.status_code == 404, confirmed.text
    assert confirmed.json()["detail"]["code"] == "document_not_found"


async def test_confirming_a_draft_answers_a_state_conflict(async_client, db_session):
    draft = await _invoice(db_session, number="RE-2026-0001", total="119.00")
    draft.technical_status = "draft"
    await db_session.commit()
    headers = await _headers(db_session, "bank-draft", [*FINANCE, "payments:manage"])
    imported = await async_client.post(
        f"{BASE}/camt",
        headers=headers,
        files={"file": (STATEMENT_NAME, _statement(_entry("119.00", "ohne Bezug")), "text/xml")},
    )
    entry = imported.json()["transactions"][0]

    confirmed = await async_client.post(
        f"{BASE}/{entry['id']}/confirm",
        headers=headers,
        json={"document_id": draft.id},
    )

    assert confirmed.status_code == 409, confirmed.text
    assert confirmed.json()["detail"]["code"] == "document_state_conflict"


async def test_entries_stay_reachable_by_offset_and_by_id(async_client, db_session):
    await _invoice(db_session, number="RE-2026-0001", total="119.00")
    headers = await _headers(db_session, "bank-paging", [*FINANCE, "payments:manage"])
    entries = [
        _entry("11.00", "erste Zahlung", booked_on="2026-07-01"),
        _entry("22.00", "zweite Zahlung", booked_on="2026-07-02"),
        _entry("33.00", "dritte Zahlung", booked_on="2026-07-03"),
    ]
    imported = await async_client.post(
        f"{BASE}/camt",
        headers=headers,
        files={"file": (STATEMENT_NAME, _statement(*entries), "text/xml")},
    )
    assert imported.json()["imported"] == 3

    first_page = await async_client.get(f"{BASE}", headers=headers, params={"limit": 2})
    second_page = await async_client.get(f"{BASE}", headers=headers, params={"limit": 2, "offset": 2})

    assert len(first_page.json()) == 2
    assert len(second_page.json()) == 1
    oldest = second_page.json()[0]
    assert oldest["booked_on"] == "2026-07-01"

    detail = await async_client.get(f"{BASE}/{oldest['id']}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["id"] == oldest["id"]
