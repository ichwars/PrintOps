"""Reading and importing incoming e-invoices."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pytest
from sqlalchemy import func, select

from backend.app.core.config import settings
from backend.app.models.document_audit import DocumentAuditEvent
from backend.app.models.incoming_document import IncomingDocument
from backend.app.services import incoming_documents
from backend.app.services.einvoice.xrechnung import render_xrechnung
from backend.app.services.einvoice.zugferd import render_zugferd
from backend.app.services.full_backup_files import backup_directories
from backend.app.services.incoming_documents import (
    IncomingDocumentError,
    IncomingDocumentInvalid,
    import_document,
    original_bytes,
    read_incoming,
)
from backend.app.services.local_backup import stage_document_evidence
from backend.tests.unit.services.einvoice.builders import build_canonical_invoice

FIXTURE = Path(__file__).parents[2] / "fixtures" / "einvoice" / "expected" / "xrechnung-ubl-invoice.xml"


def _fixture_xml() -> bytes:
    return FIXTURE.read_bytes()


def test_a_valid_xrechnung_is_read_with_its_header_fields():
    invoice = read_incoming(_fixture_xml())

    assert invoice.standard == "xrechnung"
    assert invoice.syntax == "ubl-2.1"
    assert invoice.profile == "xrechnung"
    assert invoice.source_kind == "xml"
    assert invoice.document_number == "RE-2026-0001"
    assert invoice.document_type_code == "380"
    assert invoice.currency == "EUR"
    assert invoice.seller_name == "Muster & Söhne GmbH"
    assert invoice.seller_vat_id == "DE123456789"
    assert invoice.buyer_name == "Atelier Nord GmbH"
    assert invoice.buyer_reference == "04011000-12345-34"
    assert invoice.order_reference == "PO-4711"
    assert invoice.grand_total == Decimal("119.00")
    assert invoice.payable_amount == Decimal("119.00")
    assert invoice.report.valid is True
    assert invoice.report.rule_versions["xrechnung"]


def test_an_invoice_that_breaks_a_rule_is_refused_with_its_findings():
    broken = _fixture_xml().replace(b"<cbc:BuyerReference>04011000-12345-34</cbc:BuyerReference>", b"")

    with pytest.raises(IncomingDocumentInvalid) as failure:
        read_incoming(broken)

    assert failure.value.code == "INCOMING_DOCUMENT_INVALID"
    assert [item.rule_id for item in failure.value.report.blockers]


def test_a_file_without_invoice_xml_is_refused():
    with pytest.raises(IncomingDocumentError) as failure:
        read_incoming(b"PK\x03\x04 not an invoice")

    assert failure.value.code == "INCOMING_DOCUMENT_FORMAT_UNSUPPORTED"


def test_a_doctype_declaration_is_refused():
    hostile = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY x "y">]><foo/>'

    with pytest.raises(IncomingDocumentError) as failure:
        read_incoming(hostile)

    assert failure.value.code == "INCOMING_DOCUMENT_MALFORMED"


async def test_import_stores_the_original_and_audits_the_import(db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))

    document, created = await import_document(
        db_session,
        content=_fixture_xml(),
        filename="rechnung.xml",
        content_type="application/xml",
        actor_id=None,
        correlation_id="incoming-import-test",
    )
    await db_session.commit()

    assert created is True
    assert document.validation_status == "valid"
    assert document.status == "imported"
    assert document.document_number == "RE-2026-0001"
    assert document.byte_size == len(_fixture_xml())
    assert document.sha256 == sha256(_fixture_xml()).hexdigest()
    assert original_bytes(document) == _fixture_xml()
    stored = tmp_path / "data" / document.storage_path
    assert sha256(stored.read_bytes()).hexdigest() == document.sha256
    event = await db_session.scalar(
        select(DocumentAuditEvent).where(
            DocumentAuditEvent.object_type == "incoming_document",
            DocumentAuditEvent.action == "incoming_document_imported",
        )
    )
    assert event is not None
    assert event.after["sha256"] == document.sha256


async def test_the_same_invoice_twice_returns_the_first_record(db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    first, created = await import_document(
        db_session,
        content=_fixture_xml(),
        filename="rechnung.xml",
        content_type="application/xml",
        actor_id=None,
        correlation_id="incoming-import-first",
    )
    await db_session.commit()
    second, created_again = await import_document(
        db_session,
        content=_fixture_xml(),
        filename="rechnung-kopie.xml",
        content_type="application/xml",
        actor_id=None,
        correlation_id="incoming-import-second",
    )
    await db_session.commit()

    assert created is True
    assert created_again is False
    assert second.id == first.id
    rows = await db_session.scalar(select(func.count()).select_from(IncomingDocument))
    assert rows == 1


async def test_a_refused_import_leaves_no_record(db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    broken = _fixture_xml().replace(b"<cbc:BuyerReference>04011000-12345-34</cbc:BuyerReference>", b"")

    with pytest.raises(IncomingDocumentInvalid):
        await import_document(
            db_session,
            content=broken,
            filename="kaputt.xml",
            content_type="application/xml",
            actor_id=None,
            correlation_id="incoming-import-broken",
        )
    await db_session.rollback()

    rows = await db_session.scalar(select(func.count()).select_from(IncomingDocument))
    assert rows == 0
    assert not (tmp_path / "data" / "incoming-documents").exists()


async def test_a_tampered_original_is_reported_instead_of_served(db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    document, _ = await import_document(
        db_session,
        content=_fixture_xml(),
        filename="rechnung.xml",
        content_type="application/xml",
        actor_id=None,
        correlation_id="incoming-import-tamper",
    )
    await db_session.commit()
    stored = tmp_path / "data" / document.storage_path
    stored.write_bytes(stored.read_bytes() + b"<!-- tampered -->")

    with pytest.raises(IncomingDocumentError) as failure:
        original_bytes(document)

    assert failure.value.code == "INCOMING_DOCUMENT_INTEGRITY_FAILED"


def test_an_invoice_inside_a_pdf_is_read_from_its_attachment(tmp_path):
    pdf = _pdf_with_attachments({"factur-x.xml": _fixture_xml()}, tmp_path)

    invoice = read_incoming(pdf)

    assert invoice.source_kind == "zugferd_pdf"
    assert invoice.document_number == "RE-2026-0001"
    assert invoice.report.valid is True


def test_a_pdf_without_an_invoice_attachment_is_refused(tmp_path):
    with pytest.raises(IncomingDocumentError) as failure:
        read_incoming(_pdf_with_attachments({}, tmp_path))

    assert failure.value.code == "INCOMING_DOCUMENT_ATTACHMENT_MISSING"


def _pdf_with_attachments(entries: dict[str, bytes], tmp_path) -> bytes:
    import io

    import pikepdf

    with pikepdf.new() as pdf:
        pdf.add_blank_page(page_size=(200, 200))
        for name, content in entries.items():
            source = tmp_path / name
            source.write_bytes(content)
            pdf.attachments[name] = pikepdf.AttachedFileSpec.from_filepath(pdf, source)
        buffer = io.BytesIO()
        pdf.save(buffer)
    return buffer.getvalue()


def test_a_zugferd_en16931_invoice_is_read_from_cii():
    xml = render_zugferd(build_canonical_invoice(), "en16931")

    invoice = read_incoming(xml)

    assert invoice.standard == "zugferd"
    assert invoice.syntax == "cii-d22b"
    assert invoice.profile == "en16931"
    assert invoice.document_type_code == "380"
    assert invoice.document_number == "RE-2026-0001"
    assert invoice.issue_date == date(2026, 7, 20)
    assert invoice.due_date == date(2026, 8, 3)
    assert invoice.delivery_date == date(2026, 7, 19)
    assert invoice.currency == "EUR"
    assert invoice.seller_name == "Muster & Söhne GmbH"
    assert invoice.seller_vat_id == "DE123456789"
    assert invoice.buyer_name == "Atelier Nord GmbH"
    assert invoice.buyer_vat_id == "DE987654321"
    assert invoice.buyer_reference == "04011000-12345-34"
    assert invoice.order_reference == "PO-4711"
    assert invoice.line_net == Decimal("100.00")
    assert invoice.tax_total == Decimal("19.00")
    assert invoice.grand_total == Decimal("119.00")
    assert invoice.payable_amount == Decimal("119.00")
    assert invoice.payload["lines"] == 1
    assert invoice.payload["tax_subtotals"][0]["category"] == "S"
    assert invoice.report.valid is True


def test_an_xrechnung_cii_invoice_is_read_from_cii():
    xml = render_xrechnung(build_canonical_invoice(), "cii")

    invoice = read_incoming(xml)

    assert invoice.standard == "xrechnung"
    assert invoice.syntax == "cii-d16b"
    assert invoice.profile == "xrechnung"
    assert invoice.document_number == "RE-2026-0001"
    assert invoice.seller_vat_id == "DE123456789"
    assert invoice.report.valid is True


def test_a_byte_order_mark_does_not_hide_the_invoice():
    invoice = read_incoming(b"\xef\xbb\xbf" + _fixture_xml())

    assert invoice.document_number == "RE-2026-0001"
    assert invoice.xml == b"\xef\xbb\xbf" + _fixture_xml()


def test_the_vat_registration_is_selected_instead_of_the_first_tax_scheme():
    fiscal = (
        b"<cac:PartyTaxScheme><cbc:CompanyID>111/222/33333</cbc:CompanyID>"
        b"<cac:TaxScheme><cbc:ID>FC</cbc:ID></cac:TaxScheme></cac:PartyTaxScheme>"
    )
    vat = (
        b"<cac:PartyTaxScheme><cbc:CompanyID>DE123456789</cbc:CompanyID>"
        b"<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:PartyTaxScheme>"
    )
    document = _fixture_xml().replace(vat, fiscal + vat)

    invoice = read_incoming(document)

    assert invoice.seller_vat_id == "DE123456789"


def test_the_invoice_attachment_is_picked_over_a_foreign_xml(tmp_path):
    pdf = _pdf_with_attachments(
        {"daten.xml": b"<notizen><eintrag>1</eintrag></notizen>", "factur-x.xml": _fixture_xml()},
        tmp_path,
    )

    invoice = read_incoming(pdf)

    assert invoice.source_kind == "zugferd_pdf"
    assert invoice.document_number == "RE-2026-0001"


def test_a_pdf_without_an_invoice_attachment_inside_is_refused(tmp_path):
    pdf = _pdf_with_attachments({"daten.xml": b"<notizen><eintrag>1</eintrag></notizen>"}, tmp_path)

    with pytest.raises(IncomingDocumentError) as failure:
        read_incoming(pdf)

    assert failure.value.code == "INCOMING_DOCUMENT_FORMAT_UNSUPPORTED"


async def test_a_simultaneous_import_returns_the_winning_row(db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    winner, created = await import_document(
        db_session,
        content=_fixture_xml(),
        filename="rechnung.xml",
        content_type="application/xml",
        actor_id=None,
        correlation_id="incoming-import-winner",
    )
    await db_session.commit()
    assert created is True
    winner_id = winner.id

    lookup = incoming_documents._find_by_digest
    calls = {"count": 0}

    async def miss_the_winner_once(session, digest):
        calls["count"] += 1
        if calls["count"] == 1:
            return None
        return await lookup(session, digest)

    monkeypatch.setattr(incoming_documents, "_find_by_digest", miss_the_winner_once)
    second, created_again = await import_document(
        db_session,
        content=_fixture_xml(),
        filename="rechnung.xml",
        content_type="application/xml",
        actor_id=None,
        correlation_id="incoming-import-loser",
    )
    await db_session.commit()

    assert created_again is False
    assert second.id == winner_id
    assert calls["count"] == 2
    rows = await db_session.scalar(select(func.count()).select_from(IncomingDocument))
    assert rows == 1
    events = await db_session.scalar(select(func.count()).select_from(DocumentAuditEvent))
    assert events == 1


def test_incoming_originals_are_staged_as_document_evidence(tmp_path):
    data_dir = tmp_path / "data"
    (data_dir / "incoming-documents").mkdir(parents=True)
    (data_dir / "incoming-documents" / "abc.xml").write_bytes(_fixture_xml())
    staging = tmp_path / "staging"
    staging.mkdir()

    stage_document_evidence(staging, data_dir)

    manifest_path = staging / "document-evidence" / "document-layout-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["counts_by_type"]["incoming_original"] == 1
    entry = manifest["files"][0]
    assert entry["path"] == "incoming-documents/abc.xml"
    assert entry["sha256"] == sha256(_fixture_xml()).hexdigest()
    assert (staging / "incoming-documents" / "abc.xml").read_bytes() == _fixture_xml()


def test_a_full_backup_includes_the_incoming_originals():
    directories = dict(backup_directories())

    assert directories["incoming_documents"] == settings.base_dir / "incoming-documents"
