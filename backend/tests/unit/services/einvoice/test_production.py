"""Producing an E-invoice artifact on demand for an issued document."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from backend.app.models.business_profile import BusinessProfile
from backend.app.models.commercial_document import CommercialDocument, DocumentArtifact
from backend.app.models.customer import Customer
from backend.app.models.document_audit import DocumentAuditEvent
from backend.app.services.document_snapshot import attach_issued_snapshot
from backend.app.services.einvoice.artifacts import EInvoiceArtifactError
from backend.app.services.einvoice.production import produce_artifact


async def _issued_document(db_session, snapshot, *, status: str = "issued") -> CommercialDocument:
    profile = BusinessProfile(
        name="E-invoice production profile",
        legal_name="E-invoice production GmbH",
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
        technical_status=status,
        payment_status="unpaid",
        number="RE-2026-0001",
        issue_date=snapshot.issue_date,
        language=snapshot.language,
        currency=snapshot.currency,
    )
    db_session.add(document)
    await db_session.flush()
    if status == "issued":
        document.technical_status = "issued"
        await attach_issued_snapshot(
            db_session,
            document,
            snapshot,
            configuration_id=None,
            configuration_version=1,
            tax_rule_version="2026-1",
            einvoice_rule_versions={"xrechnung": "3.0.2-2026-01-31"},
            actor_id=None,
        )
    await db_session.commit()
    return document


async def test_produce_artifact_stores_valid_xml_and_audits(db_session, issued_snapshot, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    document = await _issued_document(db_session, issued_snapshot)

    artifact = await produce_artifact(
        db_session,
        document_id=document.id,
        standard="xrechnung",
        syntax="ubl_2_1",
        profile="xrechnung",
        actor_id=None,
        correlation_id="produce-artifact-test",
    )
    await db_session.commit()

    assert artifact.kind == "xrechnung_xml"
    assert artifact.validation_status == "valid"
    assert artifact.validation_report["valid"] is True
    assert artifact.render_receipt["source_document_id"] == document.id
    assert artifact.render_receipt["source_snapshot_sha256"]
    storage = tmp_path / "data" / artifact.storage_path
    assert storage.read_bytes()
    event = await db_session.scalar(
        select(DocumentAuditEvent).where(
            DocumentAuditEvent.object_id == document.id,
            DocumentAuditEvent.action == "einvoice_artifact_produced",
        )
    )
    assert event is not None
    assert event.after["artifact_sha256"] == artifact.sha256


async def test_repeated_request_returns_the_stored_artifact(db_session, issued_snapshot, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    document = await _issued_document(db_session, issued_snapshot)
    first = await produce_artifact(
        db_session,
        document_id=document.id,
        standard="zugferd",
        syntax="cii",
        profile="en16931",
        actor_id=None,
        correlation_id="produce-artifact-first",
    )
    await db_session.commit()
    second = await produce_artifact(
        db_session,
        document_id=document.id,
        standard="zugferd",
        syntax="cii",
        profile="en16931",
        actor_id=None,
        correlation_id="produce-artifact-second",
    )
    await db_session.commit()

    assert second.id == first.id
    stored = await db_session.scalar(
        select(func.count()).select_from(DocumentArtifact).where(DocumentArtifact.document_id == document.id)
    )
    assert stored == 1


async def test_unissued_document_is_rejected(db_session, issued_snapshot):
    document = await _issued_document(db_session, issued_snapshot, status="draft")

    with pytest.raises(EInvoiceArtifactError) as failure:
        await produce_artifact(
            db_session,
            document_id=document.id,
            standard="xrechnung",
            syntax="ubl_2_1",
            profile="xrechnung",
            actor_id=None,
            correlation_id="produce-artifact-draft",
        )

    assert failure.value.code == "EINVOICE_DOCUMENT_NOT_ISSUED"


async def test_a_second_selection_for_the_same_kind_is_a_conflict(db_session, issued_snapshot, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    document = await _issued_document(db_session, issued_snapshot)
    await produce_artifact(
        db_session,
        document_id=document.id,
        standard="xrechnung",
        syntax="ubl_2_1",
        profile="xrechnung",
        actor_id=None,
        correlation_id="produce-artifact-ubl",
    )
    await db_session.commit()

    with pytest.raises(EInvoiceArtifactError) as failure:
        await produce_artifact(
            db_session,
            document_id=document.id,
            standard="xrechnung",
            syntax="cii",
            profile="xrechnung",
            actor_id=None,
            correlation_id="produce-artifact-cii",
        )

    assert failure.value.code == "EINVOICE_ARTIFACT_KIND_EXISTS"
