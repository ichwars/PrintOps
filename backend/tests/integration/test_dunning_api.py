"""Dunning over the API: status, one step per level, and its permissions."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import func, select

from backend.app.core.auth import create_access_token
from backend.app.models.business_profile import BusinessProfile
from backend.app.models.commercial_document import CommercialDocument, DocumentDunningNotice
from backend.app.models.customer import Customer
from backend.app.models.document_configuration import DocumentConfiguration, DunningPolicy, DunningStage
from backend.app.models.group import Group
from backend.app.models.user import User

BASE = "/api/v1/commercial-documents"
FINANCE = ["commercial_documents:read", "payments:read"]


async def _headers(db_session, username: str, permissions: list[str]) -> dict[str, str]:
    group = Group(name=f"{username}-dunning", permissions=permissions)
    user = User(username=username, password_hash="unused", role="user")
    user.groups.append(group)
    db_session.add_all([group, user])
    await db_session.commit()
    token = create_access_token(data={"sub": username})
    return {"Authorization": f"Bearer {token}"}


async def _profile(db_session) -> BusinessProfile:
    profile = BusinessProfile(
        name="Dunning profile",
        legal_name="Dunning GmbH",
        country_code="DE",
        default_currency="EUR",
        default_locale="de-DE",
    )
    db_session.add(profile)
    await db_session.commit()
    return profile


async def _dunned_invoice(db_session, *, wait_days: int = 7) -> tuple[CommercialDocument, DocumentConfiguration]:
    profile = await _profile(db_session)
    customer = Customer(kind="company", display_name="Atelier Nord GmbH")
    db_session.add(customer)
    await db_session.flush()
    configuration = DocumentConfiguration(
        business_profile_id=profile.id,
        document_type="invoice",
        language="de-DE",
        version=1,
        status="active",
        effective_from=date(2026, 1, 1),
    )
    db_session.add(configuration)
    await db_session.flush()
    db_session.add(
        DunningPolicy(
            configuration_id=configuration.id,
            enabled=True,
            annual_interest_rate=Decimal("9.0000"),
            flat_fee=Decimal("5.00"),
        )
    )
    await db_session.flush()
    db_session.add_all(
        [
            DunningStage(
                dunning_policy_id=configuration.id,
                level=1,
                wait_days=wait_days,
                fee=Decimal("5.00"),
                charge_interest=False,
                new_due_days=14,
                body="Bitte zahlen Sie den offenen Betrag.",
            ),
            DunningStage(
                dunning_policy_id=configuration.id,
                level=2,
                wait_days=wait_days,
                fee=Decimal("10.00"),
                charge_interest=True,
                new_due_days=10,
                body="Wir mahnen die offene Forderung an.",
            ),
        ]
    )
    document = CommercialDocument(
        document_type="invoice",
        business_profile_id=profile.id,
        customer_id=customer.id,
        language="de-DE",
        currency="EUR",
        technical_status="issued",
        payment_status="unpaid",
        issue_date=date(2026, 6, 1),
        due_date=date(2026, 6, 15),
        number="RE-2026-0100",
        subtotal_amount=Decimal("100.00"),
        tax_amount=Decimal("19.00"),
        total_amount=Decimal("119.00"),
        open_amount=Decimal("119.00"),
    )
    db_session.add(document)
    await db_session.commit()
    return document, configuration


async def test_the_status_names_the_next_stage_and_its_deadline(async_client, db_session):
    document, _ = await _dunned_invoice(db_session)
    headers = await _headers(db_session, "dunning-reader", FINANCE)

    response = await async_client.get(f"{BASE}/{document.id}/dunning", headers=headers, params={"run_on": "2026-07-01"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["current_level"] == 0
    assert body["next_level"] == 1
    assert body["next_kind"] == "payment_reminder"
    assert body["due_now"] is True
    assert body["overdue_days"] == 16
    assert [stage["level"] for stage in body["stages"]] == [1, 2]
    assert body["next_stage"]["fee"] == "5.00"


async def test_a_stage_is_raised_once_and_repeats_without_a_second_reminder(async_client, db_session):
    document, _ = await _dunned_invoice(db_session)
    headers = await _headers(
        db_session,
        "dunning-manager",
        [*FINANCE, "payments:manage", "commercial_documents:approve"],
    )

    first = await async_client.post(
        f"{BASE}/{document.id}/dunning-notices",
        headers=headers,
        json={"reason": "Zahlungserinnerung", "run_on": "2026-07-01"},
    )
    assert first.status_code == 201, first.text
    notice = first.json()
    assert notice["level"] == 1
    assert notice["kind"] == "payment_reminder"
    assert notice["fee"] == "5.00"
    assert notice["interest"] == "0.00"
    assert notice["new_due_date"] == "2026-07-15"
    assert notice["notice_document_id"] is not None

    reminder = await db_session.get(CommercialDocument, notice["notice_document_id"])
    assert reminder is not None
    assert reminder.document_type == "payment_reminder"
    assert reminder.dunning_level == 1

    draft = await async_client.get(f"{BASE}/{notice['notice_document_id']}", headers=headers)
    assert draft.status_code == 200, draft.text
    body = draft.json()
    assert body["content_options"]["invoice_document_id"] == document.id
    assert body["due_date"] == "2026-07-15"
    assert body["tax_amount"] == "0.00"
    assert body["total_amount"] == "119.00"
    assert len(body["lines"]) == 1
    assert body["lines"][0]["tax_category_code"] == "O"
    assert body["lines"][0]["tax_rate"] == "0.0000"

    # The reminder has to travel the ordinary issuance path without repair.
    ready = await async_client.post(
        f"{BASE}/{notice['notice_document_id']}/ready",
        headers=headers,
        json={"expected_version": body["lock_version"]},
    )
    assert ready.status_code == 200, ready.text
    assert ready.json()["technical_status"] == "ready"

    second = await async_client.post(
        f"{BASE}/{document.id}/dunning-notices",
        headers=headers,
        json={"run_on": "2026-07-02"},
    )
    assert second.status_code == 422, second.text
    assert second.json()["detail"]["code"] == "document_command_invalid"

    notices = await db_session.scalar(select(func.count()).select_from(DocumentDunningNotice))
    reminders = await db_session.scalar(
        select(func.count())
        .select_from(CommercialDocument)
        .where(CommercialDocument.document_type == "payment_reminder")
    )
    assert notices == 1
    assert reminders == 1


async def test_the_next_stage_follows_once_its_deadline_passed(async_client, db_session):
    document, _ = await _dunned_invoice(db_session, wait_days=7)
    headers = await _headers(db_session, "dunning-escalation", [*FINANCE, "payments:manage"])

    first = await async_client.post(
        f"{BASE}/{document.id}/dunning-notices", headers=headers, json={"run_on": "2026-07-01"}
    )
    assert first.status_code == 201, first.text

    status = await async_client.get(f"{BASE}/{document.id}/dunning", headers=headers, params={"run_on": "2026-07-05"})
    assert status.json()["blocked_reason"] == "deadline_not_reached"

    escalated = await async_client.post(
        f"{BASE}/{document.id}/dunning-notices", headers=headers, json={"run_on": "2026-07-20"}
    )
    assert escalated.status_code == 201, escalated.text
    body = escalated.json()
    assert body["level"] == 2
    assert body["kind"] == "dunning_notice"
    assert body["fee"] == "10.00"
    assert body["interest"] == "0.56"


async def test_reading_the_ladder_needs_the_payment_permission(async_client, db_session):
    document, _ = await _dunned_invoice(db_session)
    headers = await _headers(db_session, "dunning-outsider", ["commercial_documents:read"])

    with patch("backend.app.core.auth.is_auth_enabled", return_value=True):
        status = await async_client.get(f"{BASE}/{document.id}/dunning", headers=headers)

    assert status.status_code == 403


async def test_raising_a_stage_needs_the_manage_permission(async_client, db_session):
    document, _ = await _dunned_invoice(db_session)
    headers = await _headers(db_session, "dunning-readonly", FINANCE)

    with patch("backend.app.core.auth.is_auth_enabled", return_value=True):
        raised = await async_client.post(
            f"{BASE}/{document.id}/dunning-notices", headers=headers, json={"run_on": "2026-07-01"}
        )

    assert raised.status_code == 403
