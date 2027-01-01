"""Integration coverage for batch invoices (#641).

A batch invoice merges several orders of one customer into one draft. The tests
here hold it to both halves of that promise: the document is a single draft, and
the individual positions plus their order of origin are still readable.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from backend.app.core.permissions import Permission
from backend.app.models.calculation import Calculation, CalculationRevision, CalculationVariant
from backend.app.models.commerce import CustomerOrder, Offer
from backend.app.models.commercial_document import CommercialDocument
from backend.app.models.project import Project
from backend.tests.integration.test_business_profiles_api import create_permission_user, profile_payload
from backend.tests.integration.test_customers_api import customer_payload

BASE_URL = "/api/v1/customers"
DOCUMENTS_URL = "/api/v1/commercial-documents"
PROFILES_URL = "/api/v1/business-profiles"


def _line(description: str, quantity: str, price: str | None) -> dict:
    return {"kind": "text", "description": description, "quantity": quantity, "unit_code": "C62", "unit_price": price}


def _snapshot(
    lines: list[dict],
    *,
    currency: str = "EUR",
    tax_rate: str | None = None,
    preferred: bool = True,
    selling_price: str | None = None,
) -> dict:
    """The shape ``calculation._snapshot`` writes and ``accept_offer`` stores.

    ``offers.create_offer`` adds the ``revision`` block with the accepted net
    price of the whole variant; ``selling_price=None`` builds the older shape
    without it.
    """

    overrides: dict[str, str] = {} if tax_rate is None else {"tax_rate": tax_rate}
    snapshot: dict = {
        "calculation": {
            "id": 1,
            "title": "Namensschild",
            "currency": currency,
            "commercial_overrides": overrides,
        },
        "variants": [
            {
                "name": "Standard",
                "is_preferred": preferred,
                "price_method": "target_margin",
                "price_rate": "0.400000",
                "lines": lines,
                "operations": [],
                "plates": [],
                "small_parts": [],
            }
        ],
        "warning_reasons": {},
    }
    if selling_price is not None:
        snapshot["revision"] = {
            "id": 1,
            "revision_number": 1,
            "production_cost": "40.00",
            "selling_price": selling_price,
            "currency": currency,
        }
    return snapshot


async def _profile_with_tax(async_client: AsyncClient, rate: str = "19.00") -> dict:
    payload = profile_payload()
    payload.update(tax_mode="standard", default_tax_rate=rate)
    response = await async_client.post(PROFILES_URL + "/", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _create_customer(async_client: AsyncClient, profile_id: int, name: str = "Atelier Nord GmbH") -> dict:
    payload = customer_payload(profile_id)
    payload["display_name"] = name
    payload["company_name"] = name
    payload["contacts"] = []
    payload["addresses"] = []
    payload["tax_identifiers"] = []
    payload["tags"] = []
    response = await async_client.post(BASE_URL + "/", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _order(
    db_session,
    *,
    customer_id: int | None,
    profile_id: int,
    number: str,
    snapshot: dict,
    status: str = "active",
    created_at: datetime | None = None,
) -> CustomerOrder:
    """Persist one order, with the offer and project rows its keys require."""

    calculation = Calculation(business_profile_id=profile_id, title=f"Kalkulation {number}", status="approved")
    calculation.variants.append(CalculationVariant(name="Standard", is_preferred=True, sort_order=0))
    db_session.add(calculation)
    await db_session.flush()
    revision = CalculationRevision(
        calculation_id=calculation.id,
        revision_number=1,
        snapshot=snapshot,
        production_cost=Decimal("10"),
        selling_price=Decimal("20"),
        currency="EUR",
    )
    db_session.add(revision)
    await db_session.flush()
    project = Project(name=f"Projekt {number}", status="active")
    db_session.add(project)
    await db_session.flush()
    offer = Offer(
        business_profile_id=profile_id,
        calculation_revision_id=revision.id,
        number=f"ANG-{number}",
        status="accepted",
        preferred_variant_sort_order=0,
        snapshot=snapshot,
    )
    db_session.add(offer)
    await db_session.flush()
    order = CustomerOrder(
        business_profile_id=profile_id,
        customer_id=customer_id,
        offer_id=offer.id,
        project_id=project.id,
        number=number,
        status=status,
        accepted_snapshot=snapshot,
        created_at=created_at or datetime(2026, 5, 4, 9, 0),
    )
    db_session.add(order)
    # Commit, not flush: the request runs in its own session and would not see
    # rows that only exist in this one's open transaction.
    await db_session.commit()
    return order


async def _document_lines(db_session, document_id: int) -> list:
    statement = (
        select(CommercialDocument)
        .where(CommercialDocument.id == document_id)
        .options(selectinload(CommercialDocument.lines))
    )
    document = await db_session.scalar(statement)
    assert document is not None
    return sorted(document.lines, key=lambda line: line.position)


@pytest.mark.asyncio
async def test_preview_and_create_merge_two_orders_without_losing_positions(async_client: AsyncClient, db_session):
    profile = await _profile_with_tax(async_client)
    customer = await _create_customer(async_client, profile["id"])
    first = await _order(
        db_session,
        customer_id=customer["id"],
        profile_id=profile["id"],
        number="AUF-2026-00001",
        snapshot=_snapshot([_line("Namensschild 120 mm", "2", "25.00")]),
    )
    second = await _order(
        db_session,
        customer_id=customer["id"],
        profile_id=profile["id"],
        number="AUF-2026-00002",
        # The snapshot's own override wins over the profile's default rate.
        snapshot=_snapshot([_line("Gehaeuse", "1", "40.00"), _line("Montage", "3", "5.50")], tax_rate="0.07"),
    )

    preview = await async_client.get(f"{BASE_URL}/{customer['id']}/batch-invoice")

    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["billable_count"] == 2
    assert body["net_total"] == "106.50"
    assert body["currency"] == "EUR"
    assert body["business_profile_id"] == profile["id"]
    candidates = {item["order_id"]: item for item in body["candidates"]}
    assert candidates[first.id]["billable"] is True
    assert candidates[first.id]["reason"] is None
    assert [line["description"] for line in candidates[first.id]["lines"]] == ["Namensschild 120 mm"]
    assert candidates[first.id]["lines"][0]["tax_rate"] == "19.00"
    assert [line["description"] for line in candidates[second.id]["lines"]] == ["Gehaeuse", "Montage"]
    assert {line["tax_rate"] for line in candidates[second.id]["lines"]} == {"7.00"}

    created = await async_client.post(
        f"{BASE_URL}/{customer['id']}/batch-invoice",
        json={"order_ids": [first.id, second.id]},
    )

    assert created.status_code == 201, created.text
    draft = created.json()
    assert draft["document_type"] == "invoice"
    assert draft["line_count"] == 3
    assert draft["net_amount"] == "106.50"
    # 19 % on 50.00 plus 7 % on 56.50, each group rounded to cents.
    assert draft["tax_amount"] == "13.46"
    assert draft["total_amount"] == "119.96"
    assert draft["target_path"] == f"/orders/lexware?document={draft['document_id']}"
    assert draft["order_ids"] == [first.id, second.id]

    lines = await _document_lines(db_session, draft["document_id"])
    assert [line.position for line in lines] == [1, 2, 3]
    assert [line.description for line in lines] == ["Namensschild 120 mm", "Gehaeuse", "Montage"]
    assert lines[0].net_amount == Decimal("50.00")
    assert lines[1].net_amount == Decimal("40.00")
    assert lines[2].net_amount == Decimal("16.50")
    assert lines[0].tax_rate == Decimal("19")
    assert lines[1].tax_rate == Decimal("7")
    # Each line still says which order it came from.
    assert lines[0].source_data["order_id"] == first.id
    assert lines[0].source_data["order_number"] == "AUF-2026-00001"
    assert lines[1].source_data["order_id"] == second.id
    assert lines[2].source_data["order_id"] == second.id
    assert {line.line_kind for line in lines} == {"text"}

    stored = await db_session.scalar(
        select(CommercialDocument)
        .where(CommercialDocument.id == draft["document_id"])
        .options(selectinload(CommercialDocument.lines))
    )
    assert stored is not None
    assert stored.customer_id == customer["id"]
    assert stored.business_profile_id == profile["id"]
    assert stored.technical_status == "draft"
    assert stored.language == "de-DE"


@pytest.mark.asyncio
async def test_preview_names_why_an_order_cannot_be_billed(async_client: AsyncClient, db_session):
    profile = await _profile_with_tax(async_client)
    customer = await _create_customer(async_client, profile["id"])
    priced = await _order(
        db_session,
        customer_id=customer["id"],
        profile_id=profile["id"],
        number="AUF-2026-00010",
        snapshot=_snapshot([_line("Namensschild", "1", "30.00")]),
    )
    unpriced = await _order(
        db_session,
        customer_id=customer["id"],
        profile_id=profile["id"],
        number="AUF-2026-00011",
        snapshot=_snapshot([_line("Ohne Preis", "1", None)]),
    )
    empty = await _order(
        db_session,
        customer_id=customer["id"],
        profile_id=profile["id"],
        number="AUF-2026-00012",
        snapshot={"calculation": {"id": 1}, "variants": []},
    )

    preview = await async_client.get(f"{BASE_URL}/{customer['id']}/batch-invoice")

    assert preview.status_code == 200, preview.text
    body = preview.json()
    candidates = {item["order_id"]: item for item in body["candidates"]}
    assert candidates[priced.id]["billable"] is True
    assert candidates[unpriced.id]["billable"] is False
    assert candidates[unpriced.id]["reason"] == "missing_unit_price"
    assert candidates[unpriced.id]["lines"] == []
    assert candidates[empty.id]["billable"] is False
    assert candidates[empty.id]["reason"] == "no_accepted_variant"
    assert body["billable_count"] == 1
    assert body["net_total"] == "30.00"

    refused = await async_client.post(
        f"{BASE_URL}/{customer['id']}/batch-invoice",
        json={"order_ids": [priced.id, unpriced.id]},
    )

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "resource_in_use"
    assert "missing_unit_price" in refused.json()["detail"]["message"]


@pytest.mark.asyncio
async def test_items_are_priced_at_the_accepted_selling_price(async_client: AsyncClient, db_session):
    """The variant's lines itemise the work; the revision carries its price."""

    profile = await _profile_with_tax(async_client)
    customer = await _create_customer(async_client, profile["id"])
    order = await _order(
        db_session,
        customer_id=customer["id"],
        profile_id=profile["id"],
        number="AUF-2026-00060",
        # The lines add up to 60.00, the customer accepted 118.75 for the work.
        snapshot=_snapshot(
            [_line("Namensschild 120 mm", "2", "25.00"), _line("Verpackung", "1", "10.00")],
            selling_price="118.75",
        ),
    )

    preview = await async_client.get(f"{BASE_URL}/{customer['id']}/batch-invoice")

    assert preview.status_code == 200, preview.text
    candidate = {item["order_id"]: item for item in preview.json()["candidates"]}[order.id]
    assert candidate["billable"] is True
    assert candidate["net_amount"] == "118.75"
    assert [line["net_amount"] for line in candidate["lines"]] == ["98.96", "19.79"]
    assert sum(Decimal(line["net_amount"]) for line in candidate["lines"]) == Decimal("118.75")

    created = await async_client.post(
        f"{BASE_URL}/{customer['id']}/batch-invoice",
        json={"order_ids": [order.id]},
    )

    assert created.status_code == 201, created.text
    draft = created.json()
    assert draft["net_amount"] == "118.75"
    assert draft["tax_amount"] == "22.56"
    lines = await _document_lines(db_session, draft["document_id"])
    assert [line.description for line in lines] == ["Namensschild 120 mm", "Verpackung"]
    assert sum((line.net_amount for line in lines), Decimal("0.00")) == Decimal("118.75")
    assert [line.tax_category_code for line in lines] == ["S", "S"]


@pytest.mark.asyncio
async def test_exempt_profile_bills_with_the_exempt_tax_category(async_client: AsyncClient, db_session):
    payload = profile_payload()
    payload.update(tax_mode="exempt", default_tax_rate="19.00")
    response = await async_client.post(PROFILES_URL + "/", json=payload)
    assert response.status_code == 201, response.text
    profile = response.json()
    customer = await _create_customer(async_client, profile["id"])
    order = await _order(
        db_session,
        customer_id=customer["id"],
        profile_id=profile["id"],
        number="AUF-2026-00061",
        snapshot=_snapshot([_line("Namensschild", "1", "30.00")]),
    )

    created = await async_client.post(
        f"{BASE_URL}/{customer['id']}/batch-invoice",
        json={"order_ids": [order.id]},
    )

    assert created.status_code == 201, created.text
    assert created.json()["tax_amount"] == "0.00"
    lines = await _document_lines(db_session, created.json()["document_id"])
    # An exempt order stays exempt; it is not turned into a zero-rated one.
    assert [line.tax_category_code for line in lines] == ["E"]
    assert [line.tax_rate for line in lines] == [Decimal("0")]


@pytest.mark.asyncio
async def test_a_description_that_cannot_fit_a_document_line_is_reported(async_client: AsyncClient, db_session):
    profile = await _profile_with_tax(async_client)
    customer = await _create_customer(async_client, profile["id"])
    order = await _order(
        db_session,
        customer_id=customer["id"],
        profile_id=profile["id"],
        number="AUF-2026-00062",
        # Calculation lines allow 10000 characters, a document line 2000.
        snapshot=_snapshot([_line("B" * 2001, "1", "10.00")]),
    )

    preview = await async_client.get(f"{BASE_URL}/{customer['id']}/batch-invoice")

    assert preview.status_code == 200, preview.text
    candidate = {item["order_id"]: item for item in preview.json()["candidates"]}[order.id]
    assert candidate["billable"] is False
    assert candidate["reason"] == "description_too_long"

    refused = await async_client.post(
        f"{BASE_URL}/{customer['id']}/batch-invoice",
        json={"order_ids": [order.id]},
    )

    assert refused.status_code == 409, refused.text
    assert "description_too_long" in refused.json()["detail"]["message"]


@pytest.mark.asyncio
async def test_order_from_the_real_offer_flow_is_billed_at_its_accepted_price(async_client: AsyncClient, db_session):
    """An order the approve → offer → accept flow produced, not a hand-built one."""

    profile = await _profile_with_tax(async_client, rate="7.00")
    customer = await _create_customer(async_client, profile["id"])
    calculation = Calculation(
        business_profile_id=profile["id"],
        customer_id=customer["id"],
        title="Montagesatz",
        status="approved",
    )
    calculation.variants.append(CalculationVariant(name="Standard", is_preferred=True, sort_order=0))
    db_session.add(calculation)
    await db_session.flush()
    revision = CalculationRevision(
        calculation_id=calculation.id,
        revision_number=1,
        snapshot=_snapshot([_line("Montagesatz", "2", "25.00")], tax_rate="0.07"),
        production_cost=Decimal("15.00"),
        selling_price=Decimal("118.75"),
        currency="EUR",
    )
    db_session.add(revision)
    await db_session.commit()

    offer = await async_client.post("/api/v1/offers", json={"calculation_revision_id": revision.id})
    assert offer.status_code == 201, offer.text
    sent = await async_client.post(
        f"/api/v1/offers/{offer.json()['id']}/send",
        json={"expected_version": offer.json()["version"]},
    )
    assert sent.status_code == 200, sent.text
    accepted = await async_client.post(
        f"/api/v1/offers/{offer.json()['id']}/accept",
        json={"expected_version": sent.json()["version"], "idempotency_key": "batch-invoice-accept-1"},
    )
    assert accepted.status_code == 200, accepted.text
    order_id = accepted.json()["order"]["id"]

    stored = await db_session.scalar(select(CustomerOrder).where(CustomerOrder.id == order_id))
    assert stored is not None
    # Postgres hands the frozen numeric back with its column scale ("118.750000").
    assert Decimal(stored.accepted_snapshot["revision"]["selling_price"]) == Decimal("118.75")

    preview = await async_client.get(f"{BASE_URL}/{customer['id']}/batch-invoice")

    assert preview.status_code == 200, preview.text
    candidate = {item["order_id"]: item for item in preview.json()["candidates"]}[order_id]
    assert candidate["billable"] is True
    assert candidate["net_amount"] == "118.75"

    created = await async_client.post(
        f"{BASE_URL}/{customer['id']}/batch-invoice",
        json={"order_ids": [order_id]},
    )

    assert created.status_code == 201, created.text
    assert created.json()["net_amount"] == "118.75"


@pytest.mark.asyncio
async def test_cancelled_order_stays_out_of_the_batch(async_client: AsyncClient, db_session):
    profile = await _profile_with_tax(async_client)
    customer = await _create_customer(async_client, profile["id"])
    active = await _order(
        db_session,
        customer_id=customer["id"],
        profile_id=profile["id"],
        number="AUF-2026-00020",
        snapshot=_snapshot([_line("Namensschild", "1", "30.00")]),
    )
    cancelled = await _order(
        db_session,
        customer_id=customer["id"],
        profile_id=profile["id"],
        number="AUF-2026-00021",
        snapshot=_snapshot([_line("Storniert", "1", "99.00")]),
        status="cancelled",
    )

    preview = await async_client.get(f"{BASE_URL}/{customer['id']}/batch-invoice")
    candidates = {item["order_id"]: item for item in preview.json()["candidates"]}

    assert candidates[cancelled.id]["billable"] is False
    assert candidates[cancelled.id]["reason"] == "cancelled_order"

    refused = await async_client.post(
        f"{BASE_URL}/{customer['id']}/batch-invoice",
        json={"order_ids": [active.id, cancelled.id]},
    )
    assert refused.status_code == 409, refused.text


@pytest.mark.asyncio
async def test_order_of_another_customer_is_never_taken_up(async_client: AsyncClient, db_session):
    profile = await _profile_with_tax(async_client)
    mine = await _create_customer(async_client, profile["id"], name="Atelier Nord GmbH")
    foreign = await _create_customer(async_client, profile["id"], name="Fremde Werkstatt GmbH")
    own_order = await _order(
        db_session,
        customer_id=mine["id"],
        profile_id=profile["id"],
        number="AUF-2026-00030",
        snapshot=_snapshot([_line("Namensschild", "1", "30.00")]),
    )
    foreign_order = await _order(
        db_session,
        customer_id=foreign["id"],
        profile_id=profile["id"],
        number="AUF-2026-00031",
        snapshot=_snapshot([_line("Fremde Arbeit", "1", "70.00")]),
    )

    preview = await async_client.get(f"{BASE_URL}/{mine['id']}/batch-invoice")
    assert preview.status_code == 200, preview.text
    assert [item["order_id"] for item in preview.json()["candidates"]] == [own_order.id]

    refused = await async_client.post(
        f"{BASE_URL}/{mine['id']}/batch-invoice",
        json={"order_ids": [own_order.id, foreign_order.id]},
    )

    assert refused.status_code == 404, refused.text
    assert refused.json()["detail"]["code"] == "not_found"

    still_draftless = await db_session.scalars(
        select(CommercialDocument).where(CommercialDocument.customer_id == mine["id"])
    )
    assert list(still_draftless) == []


@pytest.mark.asyncio
async def test_unknown_customer_is_rejected(async_client: AsyncClient):
    preview = await async_client.get(f"{BASE_URL}/999999/batch-invoice")
    assert preview.status_code == 404
    assert preview.json()["detail"]["code"] == "not_found"

    created = await async_client.post(f"{BASE_URL}/999999/batch-invoice", json={"order_ids": [1]})
    assert created.status_code == 404


@pytest.mark.asyncio
async def test_batch_invoice_needs_the_document_draft_permission(async_client: AsyncClient, db_session):
    profile = await _profile_with_tax(async_client)
    customer = await _create_customer(async_client, profile["id"])
    order = await _order(
        db_session,
        customer_id=customer["id"],
        profile_id=profile["id"],
        number="AUF-2026-00040",
        snapshot=_snapshot([_line("Namensschild", "1", "30.00")]),
    )
    reader = await create_permission_user(
        db_session,
        username="batch-invoice-reader",
        permissions=[Permission.CUSTOMERS_READ.value],
    )

    with patch("backend.app.core.auth.is_auth_enabled", return_value=True):
        anonymous = await async_client.get(f"{BASE_URL}/{customer['id']}/batch-invoice")
        allowed = await async_client.get(
            f"{BASE_URL}/{customer['id']}/batch-invoice",
            headers={"Authorization": f"Bearer {reader}"},
        )
        forbidden = await async_client.post(
            f"{BASE_URL}/{customer['id']}/batch-invoice",
            headers={"Authorization": f"Bearer {reader}"},
            json={"order_ids": [order.id]},
        )

    assert anonymous.status_code in (401, 403)
    assert allowed.status_code == 200, allowed.text
    # Reading the customer file is not permission to write a document.
    assert forbidden.status_code == 403


@pytest.mark.asyncio
async def test_repeated_order_id_is_refused_instead_of_booked_twice(async_client: AsyncClient, db_session):
    profile = await _profile_with_tax(async_client)
    customer = await _create_customer(async_client, profile["id"])
    order = await _order(
        db_session,
        customer_id=customer["id"],
        profile_id=profile["id"],
        number="AUF-2026-00050",
        snapshot=_snapshot([_line("Namensschild", "1", "30.00")]),
    )

    duplicated = await async_client.post(
        f"{BASE_URL}/{customer['id']}/batch-invoice",
        json={"order_ids": [order.id, order.id]},
    )

    assert duplicated.status_code == 422, duplicated.text
