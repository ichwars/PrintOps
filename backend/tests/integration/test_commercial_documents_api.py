"""Lifecycle contracts and command-specific authorization for commercial documents."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from hashlib import sha256
from unittest.mock import patch

from sqlalchemy import func, select

from backend.app.core.auth import create_access_token
from backend.app.core.permissions import Permission
from backend.app.models.business_profile import BusinessProfile
from backend.app.models.commercial_document import (
    CommercialDocument,
    CommercialDocumentLine,
    DocumentArtifact,
    DocumentRelation,
)
from backend.app.models.customer import Customer
from backend.app.models.document_audit import DocumentAuditEvent
from backend.app.models.group import Group
from backend.app.models.small_part import SmallPartUnit
from backend.app.models.user import User
from backend.app.models.warehouse_article import WarehouseArticle, WarehouseArticleLedgerEntry
from backend.app.schemas.commercial_document import IssuedDocumentSnapshot
from backend.app.schemas.document_layout import (
    CloneLayoutRequest,
    CreateLayoutRequest,
    LayoutScope,
    PublishLayoutRequest,
)
from backend.app.services.document_layouts import clone_layout, create_draft as create_layout_draft, publish_layout
from backend.app.services.document_snapshot import attach_issued_snapshot

BASE_URL = "/api/v1/commercial-documents"


async def _permission_headers(db_session, username: str, permissions: list[str]) -> dict[str, str]:
    group = Group(name=f"{username}-permissions", permissions=permissions)
    user = User(username=username, password_hash="unused", role="user")
    user.groups.append(group)
    db_session.add_all([group, user])
    await db_session.commit()
    token = create_access_token(data={"sub": username})
    return {"Authorization": f"Bearer {token}"}


async def _profile(db_session) -> BusinessProfile:
    profile = BusinessProfile(
        name="Commercial API profile",
        legal_name="Commercial API GmbH",
        country_code="DE",
        default_currency="EUR",
        default_locale="de-DE",
    )
    db_session.add(profile)
    await db_session.commit()
    return profile


async def test_draft_crud_and_list_resources_are_exposed(async_client, db_session):
    profile = await _profile(db_session)
    payload = {
        "document_type": "invoice",
        "business_profile_id": profile.id,
        "issue_date": date(2026, 7, 22).isoformat(),
        "language": "de-DE",
        "currency": "EUR",
        "lines": [
            {
                "position": 1,
                "description": "3D-Druck",
                "quantity": "1.000",
                "unit_code": "C62",
                "unit_price": "100.00",
                "net_amount": "100.00",
                "tax_category_code": "S",
                "tax_rate": "19.00",
            }
        ],
    }

    created = await async_client.post(BASE_URL, json=payload)
    assert created.status_code == 201
    document_id = created.json()["id"]
    assert created.json()["lock_version"] == 1

    listing = await async_client.get(BASE_URL, params={"business_profile_id": profile.id})
    detail = await async_client.get(f"{BASE_URL}/{document_id}")
    assert listing.status_code == 200
    assert listing.json()[0]["id"] == document_id
    assert detail.status_code == 200
    assert detail.json()["lines"][0]["description"] == "3D-Druck"

    payload["lines"][0]["description"] = "3D-Druck, geändert"
    updated = await async_client.patch(
        f"{BASE_URL}/{document_id}",
        json={"expected_version": 1, "document": payload},
    )
    assert updated.status_code == 200
    assert updated.json()["lock_version"] == 2
    assert updated.json()["lines"][0]["description"] == "3D-Druck, geändert"


async def test_invoice_recipients_use_the_document_name_and_keep_read_permissions(async_client, db_session):
    profile = await _profile(db_session)
    customer = Customer(kind="company", display_name="Current customer name")
    db_session.add(customer)
    await db_session.flush()
    fields = {"document_type": "invoice", "business_profile_id": profile.id, "language": "de-DE", "currency": "EUR"}
    draft = CommercialDocument(**fields, customer_id=customer.id)
    issued = CommercialDocument(**fields, customer_id=customer.id, technical_status="issued", number="RE-2026-0091")
    unassigned = CommercialDocument(**fields)
    db_session.add_all([draft, issued, unassigned])
    await db_session.flush()
    await attach_issued_snapshot(
        db_session,
        issued,
        IssuedDocumentSnapshot(
            document_type="invoice",
            number=issued.number,
            issue_date=date(2026, 7, 22),
            language="de-DE",
            currency="EUR",
            seller={},
            buyer={"name": "Historical customer name", "contact": {"email": "buyer@example.test"}},
            totals={"net": Decimal("25.00")},
        ),
        configuration_id=None,
        configuration_version=1,
        tax_rule_version="2026.1",
        einvoice_rule_versions={},
        actor_id=None,
    )
    await db_session.commit()
    reader = await _permission_headers(db_session, "invoice-reader", [Permission.COMMERCIAL_DOCUMENTS_READ.value])
    other = await _permission_headers(db_session, "invoice-nonreader", [Permission.PROJECTS_READ.value])
    with patch("backend.app.core.auth.is_auth_enabled", return_value=True):
        response = await async_client.get(BASE_URL, params={"document_type": "invoice"}, headers=reader)
        assert response.status_code == 200, response.text
        assert {row["id"]: row["customer_display_name"] for row in response.json()} == {
            draft.id: "Current customer name",
            issued.id: "Historical customer name",
            unassigned.id: None,
        }
        assert "buyer@example.test" not in response.text
        detail = await async_client.get(f"{BASE_URL}/{issued.id}", headers=reader)
        assert detail.status_code == 200, detail.text
        assert detail.json()["customer_display_name"] == "Historical customer name"
        assert (await async_client.get(BASE_URL, headers=other)).status_code == 403


async def test_issue_requires_issue_permission(async_client, db_session):
    profile = await _profile(db_session)
    document = CommercialDocument(
        document_type="invoice",
        business_profile_id=profile.id,
        technical_status="ready",
        payment_status="unpaid",
        issue_date=date(2026, 7, 22),
        language="de-DE",
        currency="EUR",
    )
    db_session.add(document)
    await db_session.commit()
    draft_headers = await _permission_headers(
        db_session,
        "document-drafter",
        [Permission.COMMERCIAL_DOCUMENTS_DRAFT.value],
    )

    with patch("backend.app.core.auth.is_auth_enabled", return_value=True):
        response = await async_client.post(
            f"{BASE_URL}/{document.id}/issue",
            json={"expected_version": 1, "idempotency_key": "issue-12345678"},
            headers=draft_headers,
        )

    assert response.status_code == 403


async def test_invalid_document_returns_field_rule_and_correlation(async_client, db_session):
    profile = await _profile(db_session)
    document = CommercialDocument(
        document_type="invoice",
        business_profile_id=profile.id,
        technical_status="draft",
        payment_status="unpaid",
        language="de-DE",
        currency="EUR",
    )
    db_session.add(document)
    await db_session.commit()
    issue_headers = await _permission_headers(
        db_session,
        "document-issuer",
        [Permission.COMMERCIAL_DOCUMENTS_ISSUE.value],
    )

    with patch("backend.app.core.auth.is_auth_enabled", return_value=True):
        response = await async_client.post(
            f"{BASE_URL}/{document.id}/validate",
            headers=issue_headers,
        )

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "document_not_ready"
    assert detail["findings"][0]["field_path"]
    assert detail["findings"][0]["code"]
    assert detail["correlation_id"]


async def test_manual_payment_updates_document_balance(async_client, db_session):
    profile = await _profile(db_session)
    document = CommercialDocument(
        document_type="invoice",
        business_profile_id=profile.id,
        technical_status="issued",
        payment_status="unpaid",
        number="RE-2026-0042",
        issue_date=date(2026, 7, 22),
        due_date=date(2026, 8, 5),
        language="de-DE",
        currency="EUR",
        total_amount=Decimal("119.00"),
        open_amount=Decimal("119.00"),
    )
    db_session.add(document)
    await db_session.commit()

    partial = await async_client.post(
        f"{BASE_URL}/{document.id}/payments",
        json={
            "amount": "50.00",
            "paid_at": "2026-08-01",
            "method": "bank_transfer",
            "reference": "Kontoauszug 1",
        },
    )
    assert partial.status_code == 200
    assert partial.json()["payment_status"] == "partially_paid"
    assert partial.json()["open_amount"] == "69.00"
    assert partial.json()["payments"][0]["amount"] == "50.00"

    rest = await async_client.post(
        f"{BASE_URL}/{document.id}/payments",
        json={
            "amount": "69.00",
            "paid_at": "2026-08-02",
            "method": "bank_transfer",
        },
    )
    assert rest.status_code == 200
    assert rest.json()["payment_status"] == "paid"
    assert rest.json()["open_amount"] == "0.00"
    assert len(rest.json()["payments"]) == 2


async def test_artifact_list_manifest_download_and_integrity_audit(
    async_client,
    db_session,
    monkeypatch,
    tmp_path,
):
    data_dir = tmp_path / "document-data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    profile = await _profile(db_session)
    first_layout = await create_layout_draft(
        db_session,
        CreateLayoutRequest(
            scope=LayoutScope(business_profile_id=profile.id),
            reason="Historical layout version one",
        ),
        actor_id=None,
    )
    await publish_layout(
        db_session,
        first_layout.id,
        PublishLayoutRequest(
            expected_lock_version=first_layout.lock_version,
            reason="Initial historical layout",
            effective_from=datetime(2025, 1, 1, tzinfo=UTC),
        ),
        actor_id=None,
    )
    document = CommercialDocument(
        document_type="invoice",
        business_profile_id=profile.id,
        technical_status="issued",
        payment_status="unpaid",
        number="RE-2026-0042",
        issue_date=date(2026, 7, 22),
        language="de-DE",
        currency="EUR",
    )
    db_session.add(document)
    await db_session.flush()
    content = b"%PDF-1.7\nimmutable document\n"
    digest = sha256(content).hexdigest()
    relative = f"document-render-artifacts/{document.id}/{digest}.pdf"
    target = data_dir / relative
    target.parent.mkdir(parents=True)
    target.write_bytes(content)
    artifact = DocumentArtifact(
        document_id=document.id,
        kind="pdf",
        content_type="application/pdf",
        storage_path=relative,
        sha256=digest,
        validation_status="valid",
        validation_report={"byte_size": len(content)},
        rule_versions={"pdfa": "3u"},
        layout_configuration_id=first_layout.id,
        layout_version=first_layout.version,
        layout_effective_sha256="a" * 64,
        renderer_version="test-renderer",
        validator_version="test-validator",
        render_receipt={
            "original_role": "original",
            "export_manifest": {"pdf_sha256": digest},
        },
    )
    db_session.add(artifact)
    await db_session.commit()

    second_layout = await clone_layout(
        db_session,
        CloneLayoutRequest(
            source_layout_id=first_layout.id,
            reason="Replacement layout after issuance",
        ),
        actor_id=None,
    )
    await publish_layout(
        db_session,
        second_layout.id,
        PublishLayoutRequest(
            expected_lock_version=second_layout.lock_version,
            reason="Activate replacement after historical issuance",
            effective_from=datetime(2026, 7, 23, tzinfo=UTC),
        ),
        actor_id=None,
    )
    await db_session.commit()

    listing = await async_client.get(f"{BASE_URL}/{document.id}/artifacts")
    manifest = await async_client.get(f"{BASE_URL}/{document.id}/artifacts/{artifact.id}/manifest")
    download = await async_client.get(f"{BASE_URL}/{document.id}/artifacts/{artifact.id}/download")

    assert listing.status_code == 200
    assert listing.json()[0]["original_role"] == "original"
    assert listing.json()[0]["layout_configuration_id"] == first_layout.id
    assert listing.json()[0]["layout_version"] == 1
    assert manifest.json()["export_manifest"]["pdf_sha256"] == digest
    assert download.status_code == 200
    assert download.content == content
    assert download.headers["etag"] == f'"{digest}"'

    target.write_bytes(content + b"tampered")
    blocked = await async_client.get(f"{BASE_URL}/{document.id}/artifacts/{artifact.id}/download")
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "artifact_integrity_failed"
    integrity_event = await db_session.scalar(
        select(DocumentAuditEvent).where(
            DocumentAuditEvent.object_id == document.id,
            DocumentAuditEvent.action == "integrity_failure",
        )
    )
    assert integrity_event is not None


def _warehouse_payload(profile_id: int, article_id: int | None, *, kind: str = "warehouse_article") -> dict:
    return {
        "document_type": "invoice",
        "business_profile_id": profile_id,
        "issue_date": date(2026, 8, 3).isoformat(),
        "language": "de-DE",
        "currency": "EUR",
        "lines": [
            {
                "position": 1,
                "description": "Filamentrolle",
                "quantity": "2.000",
                "unit_code": "C62",
                "unit_price": "24.90",
                "net_amount": "49.80",
                "tax_category_code": "S",
                "tax_rate": "19.00",
                "line_kind": kind,
                "warehouse_article_id": article_id,
            }
        ],
    }


async def _warehouse_article(db_session) -> WarehouseArticle:
    db_session.add(SmallPartUnit(code="C62", label="Stück", decimal_places=6))
    article = WarehouseArticle(
        sku="ART-1",
        name="Filamentrolle",
        kind="trade",
        stock_source="own",
        unit_code="C62",
        sale_price=Decimal("24.90"),
        tax_rate=Decimal("19.00"),
        version=3,
    )
    db_session.add(article)
    await db_session.commit()
    return article


async def _ledger_entries(db_session) -> int:
    return await db_session.scalar(select(func.count()).select_from(WarehouseArticleLedgerEntry))


async def test_warehouse_line_snapshots_the_article_without_booking_stock(async_client, db_session):
    profile = await _profile(db_session)
    article = await _warehouse_article(db_session)
    ledger_before = await _ledger_entries(db_session)

    created = await async_client.post(BASE_URL, json=_warehouse_payload(profile.id, article.id))

    assert created.status_code == 201
    body = created.json()
    assert body["lines"][0]["line_kind"] == "warehouse_article"
    assert body["lines"][0]["warehouse_article_id"] == article.id
    line = await db_session.scalar(
        select(CommercialDocumentLine).where(CommercialDocumentLine.document_id == body["id"])
    )
    assert line.source_data["warehouse_article"] == {
        "id": article.id,
        "sku": "ART-1",
        "name": "Filamentrolle",
        "unit_code": "C62",
        "sale_price": "24.9000",
        "tax_rate": "19.0000",
        "version": 3,
    }
    assert await _ledger_entries(db_session) == ledger_before


async def test_warehouse_line_rejects_an_unknown_article(async_client, db_session):
    profile = await _profile(db_session)

    rejected = await async_client.post(BASE_URL, json=_warehouse_payload(profile.id, 987654))

    assert rejected.status_code == 422
    assert rejected.json()["detail"]["code"] == "document_command_invalid"
    assert "987654" in rejected.json()["detail"]["message"]


async def test_plain_line_cannot_reference_a_warehouse_article(async_client, db_session):
    profile = await _profile(db_session)
    article = await _warehouse_article(db_session)

    rejected = await async_client.post(BASE_URL, json=_warehouse_payload(profile.id, article.id, kind="text"))

    assert rejected.status_code == 422


async def test_reading_a_print_service_line_returns_its_inputs(async_client, db_session):
    profile = await _profile(db_session)
    payload = _warehouse_payload(profile.id, None)
    payload["lines"] = [
        {
            "position": 1,
            "description": "Druckleistung",
            "quantity": "2.000",
            "unit_code": "HUR",
            "unit_price": "0.00",
            "net_amount": "0.00",
            "tax_category_code": "S",
            "tax_rate": "19.00",
            "line_kind": "print_service",
            "internal_calculation": {"print_service": {"hourly_rate": "45.00", "material_share": "30.00"}},
        }
    ]

    created = await async_client.post(BASE_URL, json=payload)

    assert created.status_code == 201, created.text
    line = created.json()["lines"][0]
    # Without these inputs a client could not reload and edit the draft.
    assert line["print_service"] == {
        "hourly_rate": "45.00",
        "material_share": "30.00",
        "printer_id": None,
        "print_run_id": None,
    }
    assert line["unit_price"] == "60.000000"


async def test_document_detail_shows_both_ends_of_its_chain(async_client, db_session):
    profile = await _profile(db_session)
    quotation = CommercialDocument(
        document_type="quotation",
        business_profile_id=profile.id,
        number="AG-2026-0042",
        technical_status="issued",
        language="de-DE",
        currency="EUR",
    )
    confirmation = CommercialDocument(
        document_type="order_confirmation",
        business_profile_id=profile.id,
        number="AB-2026-0042",
        technical_status="issued",
        language="de-DE",
        currency="EUR",
    )
    db_session.add_all([quotation, confirmation])
    await db_session.flush()
    db_session.add(
        DocumentRelation(
            source_document_id=quotation.id,
            target_document_id=confirmation.id,
            relation_type="successor",
            relation_data={"document_number": quotation.number},
        )
    )
    await db_session.commit()

    detail = await async_client.get(f"{BASE_URL}/{confirmation.id}")

    assert detail.status_code == 200
    assert detail.json()["relations"] == [
        {
            "id": detail.json()["relations"][0]["id"],
            "direction": "predecessor",
            "relation_type": "successor",
            "document_id": quotation.id,
            "document_type": "quotation",
            "number": "AG-2026-0042",
            "relation_data": {"document_number": "AG-2026-0042"},
        }
    ]
    # The quotation sees the other direction of the same link.
    origin = await async_client.get(f"{BASE_URL}/{quotation.id}")
    assert [(item["direction"], item["document_id"]) for item in origin.json()["relations"]] == [
        ("successor", confirmation.id)
    ]


async def test_a_standalone_document_reports_an_empty_chain(async_client, db_session):
    profile = await _profile(db_session)
    invoice = CommercialDocument(
        document_type="invoice",
        business_profile_id=profile.id,
        number="RE-2026-0043",
        technical_status="issued",
        language="de-DE",
        currency="EUR",
    )
    db_session.add(invoice)
    await db_session.commit()

    detail = await async_client.get(f"{BASE_URL}/{invoice.id}")

    assert detail.status_code == 200
    assert detail.json()["relations"] == []


async def test_document_catalog_is_open_to_document_readers(async_client, db_session):
    reader = await _permission_headers(
        db_session,
        "catalog-reader",
        [Permission.COMMERCIAL_DOCUMENTS_READ.value],
    )

    with patch("backend.app.core.auth.is_auth_enabled", return_value=True):
        response = await async_client.get(f"{BASE_URL}/catalog", headers=reader)

    assert response.status_code == 200
    types = {item["key"]: item for item in response.json()["document_types"]}
    assert "order_confirmation" in types["quotation"]["allowed_successors"]
    assert types["invoice"]["einvoice"] is True


async def test_a_drafter_may_create_a_successor(async_client, db_session):
    profile = await _profile(db_session)
    quotation = CommercialDocument(
        document_type="quotation",
        business_profile_id=profile.id,
        number="AG-2026-0100",
        technical_status="issued",
        language="de-DE",
        currency="EUR",
    )
    db_session.add(quotation)
    await db_session.commit()
    drafter = await _permission_headers(
        db_session,
        "chain-drafter",
        [Permission.COMMERCIAL_DOCUMENTS_READ.value, Permission.COMMERCIAL_DOCUMENTS_DRAFT.value],
    )

    with patch("backend.app.core.auth.is_auth_enabled", return_value=True):
        response = await async_client.post(
            f"{BASE_URL}/{quotation.id}/successor",
            json={"expected_version": quotation.lock_version, "successor_type": "order_confirmation"},
            headers=drafter,
        )

    assert response.status_code == 201, response.text
    assert response.json()["document_type"] == "order_confirmation"
