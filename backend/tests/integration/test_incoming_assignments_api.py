"""Filing an incoming document: what is proposed, what is confirmed, who did it."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from backend.app.core.auth import create_access_token
from backend.app.models.group import Group
from backend.app.models.procurement import Supplier, WarehousePurchaseOrder
from backend.app.models.user import User
from backend.app.schemas.procurement import supplier_name_key

BASE = "/api/v1/incoming-documents"
FIXTURE = Path(__file__).parents[1] / "fixtures" / "einvoice" / "expected" / "xrechnung-ubl-invoice.xml"
READ = ["incoming_documents:read"]
IMPORT = [*READ, "incoming_documents:import"]


def _fixture_xml() -> bytes:
    return FIXTURE.read_bytes()


async def _headers(db_session, username: str, permissions: list[str]) -> dict[str, str]:
    group = Group(name=f"{username}-assignment", permissions=permissions)
    user = User(username=username, password_hash="unused", role="user")
    user.groups.append(group)
    db_session.add_all([group, user])
    await db_session.commit()
    token = create_access_token(data={"sub": username})
    return {"Authorization": f"Bearer {token}"}


async def _supplier(db_session, name: str = "Muster & Söhne GmbH") -> Supplier:
    supplier = Supplier(name=name, name_key=supplier_name_key(name))
    db_session.add(supplier)
    await db_session.commit()
    return supplier


async def _purchase_order(db_session, *, number: str = "PO-4711", supplier_id: int | None = None):
    order = WarehousePurchaseOrder(
        number=number,
        supplier_id=supplier_id,
        sku="CASE-01",
        name="3D-Druck Gehäuse",
        quantity=Decimal("2"),
        unit_code="C62",
        unit_label="Stück",
    )
    db_session.add(order)
    await db_session.commit()
    return order


async def _imported(async_client, headers, monkeypatch, tmp_path) -> dict:
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    imported = await async_client.post(
        BASE,
        files={"file": ("rechnung.xml", _fixture_xml(), "application/xml")},
        headers=headers,
    )
    assert imported.status_code == 201, imported.text
    return imported.json()


async def test_the_invoice_name_proposes_the_supplier_and_its_order(async_client, db_session, monkeypatch, tmp_path):
    headers = await _headers(db_session, "assignment-proposal", IMPORT)
    supplier = await _supplier(db_session)
    order = await _purchase_order(db_session, supplier_id=supplier.id)
    document = await _imported(async_client, headers, monkeypatch, tmp_path)

    detail = await async_client.get(f"{BASE}/{document['id']}", headers=headers)

    assert detail.status_code == 200, detail.text
    body = detail.json()
    # The proposal is a suggestion: nothing was filed by reading it.
    assert body["assignment"] is None
    assert body["status"] == "imported"
    assert body["supplier_proposal"] == {
        "supplier_id": supplier.id,
        "name": "Muster & Söhne GmbH",
        "reason": "seller_name",
    }
    assert body["purchase_order_proposal"] == {
        "purchase_order_id": order.id,
        "number": "PO-4711",
        "reason": "order_reference",
    }


async def test_an_unknown_seller_falls_back_to_the_supplier_of_the_order(
    async_client, db_session, monkeypatch, tmp_path
):
    headers = await _headers(db_session, "assignment-order-only", IMPORT)
    supplier = await _supplier(db_session, name="Anderer Lieferant GmbH")
    await _purchase_order(db_session, supplier_id=supplier.id)
    document = await _imported(async_client, headers, monkeypatch, tmp_path)

    body = (await async_client.get(f"{BASE}/{document['id']}", headers=headers)).json()

    assert body["supplier_proposal"] == {
        "supplier_id": supplier.id,
        "name": "Anderer Lieferant GmbH",
        "reason": "purchase_order",
    }


async def test_confirming_files_the_document_and_keeps_the_original(async_client, db_session, monkeypatch, tmp_path):
    headers = await _headers(db_session, "assignment-confirm", IMPORT)
    supplier = await _supplier(db_session)
    order = await _purchase_order(db_session, supplier_id=supplier.id)
    document = await _imported(async_client, headers, monkeypatch, tmp_path)

    confirmed = await async_client.post(
        f"{BASE}/{document['id']}/assignment",
        json={"supplier_id": supplier.id, "purchase_order_id": order.id, "note": "Wareneingang 12"},
        headers=headers,
    )

    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["status"] == "assigned"
    assignment = body["assignment"]
    assert assignment["supplier_id"] == supplier.id
    assert assignment["supplier_name"] == "Muster & Söhne GmbH"
    assert assignment["purchase_order_id"] == order.id
    assert assignment["purchase_order_number"] == "PO-4711"
    assert assignment["note"] == "Wareneingang 12"
    # Filing a document never rewrites what arrived.
    original = await async_client.get(f"{BASE}/{document['id']}/original", headers=headers)
    assert original.content == _fixture_xml()


async def test_an_assignment_records_who_confirmed_it(async_client, db_session, monkeypatch, tmp_path):
    headers = await _headers(db_session, "assignment-actor", IMPORT)
    supplier = await _supplier(db_session)
    document = await _imported(async_client, headers, monkeypatch, tmp_path)

    with patch("backend.app.core.auth.is_auth_enabled", return_value=True):
        confirmed = await async_client.post(
            f"{BASE}/{document['id']}/assignment",
            json={"supplier_id": supplier.id},
            headers=headers,
        )

    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["assignment"]["assigned_by_id"] is not None


async def test_an_assignment_refuses_unknown_targets_and_a_foreign_order(
    async_client, db_session, monkeypatch, tmp_path
):
    headers = await _headers(db_session, "assignment-refusals", IMPORT)
    supplier = await _supplier(db_session)
    other = await _supplier(db_session, name="Fremder Lieferant GmbH")
    foreign_order = await _purchase_order(db_session, number="PO-9999", supplier_id=other.id)
    document = await _imported(async_client, headers, monkeypatch, tmp_path)
    url = f"{BASE}/{document['id']}/assignment"

    unknown_supplier = await async_client.post(url, json={"supplier_id": 999_999}, headers=headers)
    unknown_order = await async_client.post(url, json={"purchase_order_id": 999_999}, headers=headers)
    mismatch = await async_client.post(
        url,
        json={"supplier_id": supplier.id, "purchase_order_id": foreign_order.id},
        headers=headers,
    )
    empty = await async_client.post(url, json={}, headers=headers)

    assert unknown_supplier.status_code == 404
    assert unknown_supplier.json()["detail"]["code"] == "INCOMING_ASSIGNMENT_UNKNOWN_SUPPLIER"
    assert unknown_order.status_code == 404
    assert unknown_order.json()["detail"]["code"] == "INCOMING_ASSIGNMENT_UNKNOWN_PURCHASE_ORDER"
    assert mismatch.status_code == 409
    assert mismatch.json()["detail"]["code"] == "INCOMING_ASSIGNMENT_SUPPLIER_MISMATCH"
    assert empty.status_code == 422
    # A refused assignment files nothing.
    detail = (await async_client.get(f"{BASE}/{document['id']}", headers=headers)).json()
    assert detail["assignment"] is None
    assert detail["status"] == "imported"


async def test_the_history_names_import_and_assignment_with_actor_and_time(
    async_client, db_session, monkeypatch, tmp_path
):
    headers = await _headers(db_session, "assignment-history", IMPORT)
    supplier = await _supplier(db_session)
    first = await _supplier(db_session, name="Zweiter Lieferant GmbH")

    # With auth on, every step of the document carries the user who did it —
    # the import included, so the trail starts with who received it.
    with patch("backend.app.core.auth.is_auth_enabled", return_value=True):
        document = await _imported(async_client, headers, monkeypatch, tmp_path)
        url = f"{BASE}/{document['id']}/assignment"
        await async_client.post(url, json={"supplier_id": supplier.id, "note": "erste Zuordnung"}, headers=headers)
        await async_client.post(url, json={"supplier_id": first.id}, headers=headers)
        history = await async_client.get(f"{BASE}/{document['id']}/history", headers=headers)

    assert history.status_code == 200, history.text
    steps = history.json()
    assert [step["action"] for step in steps] == [
        "incoming_document_imported",
        "incoming_document_assigned",
        "incoming_document_assigned",
    ]
    assert {step["actor_username"] for step in steps} == {"assignment-history"}
    assert all(datetime.fromisoformat(step["at"]) for step in steps)
    # Reassigning keeps the previous place in the record instead of overwriting it.
    assert steps[1]["before"] is None
    assert steps[1]["after"]["supplier_id"] == supplier.id
    assert steps[2]["before"]["supplier_id"] == supplier.id
    assert steps[2]["after"]["supplier_id"] == first.id
    assert steps[1]["reason"] == "erste Zuordnung"


async def test_filing_needs_the_import_permission(async_client, db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    importer = await _headers(db_session, "assignment-importer", IMPORT)
    reader = await _headers(db_session, "assignment-reader", READ)
    supplier = await _supplier(db_session)
    document = await _imported(async_client, importer, monkeypatch, tmp_path)

    with patch("backend.app.core.auth.is_auth_enabled", return_value=True):
        denied = await async_client.post(
            f"{BASE}/{document['id']}/assignment",
            json={"supplier_id": supplier.id},
            headers=reader,
        )
        allowed_history = await async_client.get(f"{BASE}/{document['id']}/history", headers=reader)

    assert denied.status_code == 403
    assert allowed_history.status_code == 200


async def test_a_new_assignment_replaces_the_whole_place(async_client, db_session, monkeypatch, tmp_path):
    """Switching supplier without an order must not keep the old order behind.

    A confirmation writes every column it owns, so a movement that names only a
    supplier cannot leave the previous order paired with the new supplier.
    """
    headers = await _headers(db_session, "assignment-replace", IMPORT)
    supplier = await _supplier(db_session)
    order = await _purchase_order(db_session, supplier_id=supplier.id)
    other = await _supplier(db_session, name="Zweiter Lieferant GmbH")
    document = await _imported(async_client, headers, monkeypatch, tmp_path)
    url = f"{BASE}/{document['id']}/assignment"

    first = await async_client.post(
        url, json={"supplier_id": supplier.id, "purchase_order_id": order.id}, headers=headers
    )
    second = await async_client.post(url, json={"supplier_id": other.id}, headers=headers)

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assignment = second.json()["assignment"]
    assert assignment["supplier_id"] == other.id
    assert assignment["purchase_order_id"] is None
    assert assignment["purchase_order_number"] is None
