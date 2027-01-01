"""Integration coverage for the customer file: history and tasks (#641)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from backend.app.core.permissions import Permission
from backend.app.models.calculation import Calculation, CalculationRevision, CalculationVariant
from backend.app.models.commerce import CustomerOrder, Offer
from backend.app.models.commercial_document import CommercialDocument
from backend.app.models.customer import CustomerTask
from backend.app.models.print_batch import PrintBatch
from backend.app.models.project import Project
from backend.tests.integration.test_business_profiles_api import create_permission_user, create_profile
from backend.tests.integration.test_customers_api import customer_payload

BASE_URL = "/api/v1/customers"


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


async def _document(
    db_session,
    *,
    customer_id: int,
    profile_id: int,
    number: str,
    issued: date,
    total: str = "119.00",
    status: str = "open",
) -> CommercialDocument:
    document = CommercialDocument(
        document_type="invoice",
        business_profile_id=profile_id,
        customer_id=customer_id,
        number=number,
        business_status=status,
        technical_status="issued",
        issue_date=issued,
        language="de",
        currency="EUR",
        total_amount=Decimal(total),
    )
    db_session.add(document)
    await db_session.commit()
    return document


async def _order_with_batch(db_session, *, customer_id: int, profile_id: int) -> tuple[CustomerOrder, PrintBatch]:
    calculation = Calculation(business_profile_id=profile_id, title="Kundenakte", status="approved")
    calculation.variants.append(CalculationVariant(name="Standard", is_preferred=True, sort_order=0))
    db_session.add(calculation)
    await db_session.flush()
    revision = CalculationRevision(
        calculation_id=calculation.id,
        revision_number=1,
        snapshot={"calculation": {"id": calculation.id, "title": calculation.title}},
        production_cost=Decimal("10"),
        selling_price=Decimal("20"),
        currency="EUR",
    )
    db_session.add(revision)
    await db_session.flush()
    project = Project(name="Kundenakte project")
    db_session.add(project)
    await db_session.flush()
    offer = Offer(
        business_profile_id=profile_id,
        calculation_revision_id=revision.id,
        number="ANG-2026-00001",
        status="accepted",
        preferred_variant_sort_order=0,
        snapshot={"calculation": {"id": calculation.id}},
    )
    db_session.add(offer)
    await db_session.flush()
    order = CustomerOrder(
        business_profile_id=profile_id,
        customer_id=customer_id,
        offer_id=offer.id,
        project_id=project.id,
        number="AUF-2026-00001",
        status="active",
        # The shape accept_offer stores: the offer's calculation snapshot with
        # the title nested under "calculation".
        accepted_snapshot={"calculation": {"id": calculation.id, "title": "Nameplate 120 mm"}},
        created_at=datetime(2026, 4, 20, 8, 0),
    )
    db_session.add(order)
    await db_session.flush()
    batch = PrintBatch(
        name="Platte 1",
        quantity=4,
        status="completed",
        order_id=order.id,
        created_at=datetime(2026, 4, 25, 8, 0),
        completed_at=datetime(2026, 5, 4, 9, 30),
    )
    db_session.add(batch)
    await db_session.commit()
    return order, batch


@pytest.mark.asyncio
async def test_history_merges_documents_orders_and_print_runs(async_client: AsyncClient, db_session):
    profile = await create_profile(async_client)
    customer = await _create_customer(async_client, profile["id"])
    document = await _document(
        db_session,
        customer_id=customer["id"],
        profile_id=profile["id"],
        number="RE-2026-00007",
        issued=date(2026, 5, 2),
    )
    order, batch = await _order_with_batch(db_session, customer_id=customer["id"], profile_id=profile["id"])

    response = await async_client.get(f"{BASE_URL}/{customer['id']}/history")

    assert response.status_code == 200, response.text
    body = response.json()
    kinds = [(item["kind"], item["id"]) for item in body["items"]]
    assert kinds == [("print_run", batch.id), ("document", document.id), ("order", order.id)]
    assert body["total"] == 3
    assert body["truncated"] is False
    print_run = body["items"][0]
    assert print_run["reference"] == "Platte 1"
    assert print_run["label"] == "4x"
    assert print_run["occurred_on"] == "2026-05-04"
    assert print_run["target_path"] == f"/queue?batch={batch.id}"
    document_entry = body["items"][1]
    assert document_entry["amount"] == "119.00"
    assert document_entry["currency"] == "EUR"
    assert document_entry["occurred_on"] == "2026-05-02"
    assert document_entry["target_path"] == f"/orders/lexware?document={document.id}"
    order_entry = body["items"][2]
    assert order_entry["label"] == "Nameplate 120 mm"
    assert order_entry["reference"] == "AUF-2026-00001"
    assert order_entry["target_path"] == f"/orders/{order.id}"


@pytest.mark.asyncio
async def test_history_searches_references_and_keeps_newest_first(async_client: AsyncClient, db_session):
    profile = await create_profile(async_client)
    customer = await _create_customer(async_client, profile["id"])
    first = await _document(
        db_session,
        customer_id=customer["id"],
        profile_id=profile["id"],
        number="RE-2026-00001",
        issued=date(2026, 4, 1),
    )
    second = await _document(
        db_session,
        customer_id=customer["id"],
        profile_id=profile["id"],
        number="RE-2026-00002",
        issued=date(2026, 4, 20),
        status="paid",
    )

    everything = await async_client.get(f"{BASE_URL}/{customer['id']}/history")
    assert [item["id"] for item in everything.json()["items"]] == [second.id, first.id]

    paid = await async_client.get(f"{BASE_URL}/{customer['id']}/history", params={"search": "paid"})
    assert [item["id"] for item in paid.json()["items"]] == [second.id]

    by_number = await async_client.get(f"{BASE_URL}/{customer['id']}/history", params={"search": "00001"})
    assert [item["id"] for item in by_number.json()["items"]] == [first.id]

    paged = await async_client.get(f"{BASE_URL}/{customer['id']}/history", params={"limit": 1, "offset": 1})
    assert paged.json()["total"] == 2
    assert [item["id"] for item in paged.json()["items"]] == [first.id]


@pytest.mark.asyncio
async def test_history_kind_filter_and_unknown_customer(async_client: AsyncClient, db_session):
    profile = await create_profile(async_client)
    customer = await _create_customer(async_client, profile["id"])
    await _document(
        db_session,
        customer_id=customer["id"],
        profile_id=profile["id"],
        number="RE-2026-00003",
        issued=date(2026, 6, 1),
    )
    await _order_with_batch(db_session, customer_id=customer["id"], profile_id=profile["id"])

    only_documents = await async_client.get(
        f"{BASE_URL}/{customer['id']}/history",
        params={"kinds": "document"},
    )
    assert only_documents.status_code == 200, only_documents.text
    body = only_documents.json()
    assert [item["kind"] for item in body["items"]] == ["document"], body

    missing = await async_client.get(f"{BASE_URL}/999999/history")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "not_found"


@pytest.mark.asyncio
async def test_task_lifecycle_round_trips_and_clears_due_date(async_client: AsyncClient):
    profile = await create_profile(async_client)
    customer = await _create_customer(async_client, profile["id"])
    due = (date.today() + timedelta(days=3)).isoformat()

    created = await async_client.post(
        f"{BASE_URL}/{customer['id']}/tasks",
        json={"kind": "follow_up", "title": "Nachfassen wegen Freigabe", "details": "Telefonisch", "due_date": due},
    )

    assert created.status_code == 201, created.text
    task = created.json()
    assert task["status"] == "open"
    assert task["due_date"] == due
    assert task["completed_at"] is None
    assert task["version"] == 1

    listed = await async_client.get(f"{BASE_URL}/{customer['id']}/tasks")
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()["items"]] == [task["id"]]
    assert listed.json()["items"][0]["customer_display_name"] == "Atelier Nord GmbH"

    done = await async_client.put(
        f"{BASE_URL}/{customer['id']}/tasks/{task['id']}",
        json={
            "kind": "follow_up",
            "title": "Nachfassen wegen Freigabe",
            "details": "Telefonisch",
            "due_date": due,
            "status": "done",
            "version": task["version"],
        },
    )
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "done"
    assert done.json()["completed_at"] is not None
    assert done.json()["version"] == 2

    stale = await async_client.put(
        f"{BASE_URL}/{customer['id']}/tasks/{task['id']}",
        json={
            "kind": "follow_up",
            "title": "Nachfassen wegen Freigabe",
            "details": None,
            "due_date": None,
            "status": "open",
            "version": 1,
        },
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "version_conflict"

    reopened = await async_client.put(
        f"{BASE_URL}/{customer['id']}/tasks/{task['id']}",
        json={
            "kind": "follow_up",
            "title": "Nachfassen wegen Freigabe",
            "details": None,
            "due_date": None,
            "status": "open",
            "version": 2,
        },
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["completed_at"] is None
    assert reopened.json()["due_date"] is None

    removed = await async_client.delete(f"{BASE_URL}/{customer['id']}/tasks/{task['id']}")
    assert removed.status_code == 204
    remaining = await async_client.get(f"{BASE_URL}/{customer['id']}/tasks")
    assert remaining.json()["items"] == []


@pytest.mark.asyncio
async def test_task_collection_filters_by_due_date_and_status(async_client: AsyncClient):
    profile = await create_profile(async_client)
    customer = await _create_customer(async_client, profile["id"])
    other = await _create_customer(async_client, profile["id"], name="Zweite Kundin")
    overdue = (date.today() - timedelta(days=2)).isoformat()
    later = (date.today() + timedelta(days=10)).isoformat()

    first = await async_client.post(
        f"{BASE_URL}/{customer['id']}/tasks",
        json={"title": "Ueberfaellig", "due_date": overdue},
    )
    second = await async_client.post(
        f"{BASE_URL}/{customer['id']}/tasks",
        json={"title": "Spaeter", "due_date": later},
    )
    await async_client.post(
        f"{BASE_URL}/{other['id']}/tasks",
        json={"title": "Andere Kundin", "due_date": overdue},
    )
    assert first.status_code == 201 and second.status_code == 201

    due = await async_client.get(BASE_URL + "/tasks", params={"due_before": date.today().isoformat()})
    assert due.status_code == 200, due.text
    assert [item["title"] for item in due.json()["items"]] == ["Ueberfaellig", "Andere Kundin"]
    assert due.json()["total"] == 2

    scoped = await async_client.get(
        BASE_URL + "/tasks",
        params={"customer_id": customer["id"], "due_before": date.today().isoformat()},
    )
    assert [item["title"] for item in scoped.json()["items"]] == ["Ueberfaellig"]

    done = await async_client.get(BASE_URL + "/tasks", params={"status": "done"})
    assert done.json()["items"] == []

    searched = await async_client.get(BASE_URL + "/tasks", params={"search": "spaet"})
    assert [item["title"] for item in searched.json()["items"]] == ["Spaeter"]


@pytest.mark.asyncio
async def test_tasks_stay_inside_their_customer(async_client: AsyncClient, db_session):
    profile = await create_profile(async_client)
    customer = await _create_customer(async_client, profile["id"])
    other = await _create_customer(async_client, profile["id"], name="Zweite Kundin")
    created = await async_client.post(f"{BASE_URL}/{customer['id']}/tasks", json={"title": "Geheim"})
    assert created.status_code == 201
    task_id = created.json()["id"]

    foreign_update = await async_client.put(
        f"{BASE_URL}/{other['id']}/tasks/{task_id}",
        json={"title": "Gekapert", "status": "open", "version": 1},
    )
    assert foreign_update.status_code == 404

    foreign_delete = await async_client.delete(f"{BASE_URL}/{other['id']}/tasks/{task_id}")
    assert foreign_delete.status_code == 404

    stored = (await db_session.execute(select(CustomerTask).where(CustomerTask.id == task_id))).scalar_one()
    assert stored.title == "Geheim"


@pytest.mark.asyncio
async def test_reading_tasks_needs_the_customer_read_permission(async_client: AsyncClient, db_session):
    profile = await create_profile(async_client)
    customer = await _create_customer(async_client, profile["id"])
    read_token = await create_permission_user(
        db_session,
        username="customer-file-reader",
        permissions=[Permission.CUSTOMERS_READ.value],
    )

    with patch("backend.app.core.auth.is_auth_enabled", return_value=True):
        anonymous = await async_client.get(f"{BASE_URL}/{customer['id']}/history")
        allowed = await async_client.get(
            f"{BASE_URL}/{customer['id']}/history",
            headers={"Authorization": f"Bearer {read_token}"},
        )
        forbidden_write = await async_client.post(
            f"{BASE_URL}/{customer['id']}/tasks",
            headers={"Authorization": f"Bearer {read_token}"},
            json={"title": "Darf nicht"},
        )

    assert anonymous.status_code in (401, 403)
    assert allowed.status_code == 200, allowed.text
    assert forbidden_write.status_code == 403


@pytest.mark.asyncio
async def test_deleting_a_customer_takes_its_tasks_with_it(async_client: AsyncClient, db_session):
    profile = await create_profile(async_client)
    customer = await _create_customer(async_client, profile["id"])
    created = await async_client.post(
        f"{BASE_URL}/{customer['id']}/tasks",
        json={"title": "Wiedervorlage", "kind": "follow_up"},
    )
    assert created.status_code == 201, created.text
    task_id = created.json()["id"]

    deleted = await async_client.delete(f"{BASE_URL}/{customer['id']}")
    assert deleted.status_code == 204, deleted.text

    # SQLite runs without foreign-key enforcement, so the column cascade alone
    # would leave the row behind for a reused customer id.
    stored = (await db_session.execute(select(CustomerTask.id).where(CustomerTask.id == task_id))).scalar_one_or_none()
    assert stored is None
