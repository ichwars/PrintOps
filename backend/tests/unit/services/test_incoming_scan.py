"""Accepting a photographed receipt: the picture is kept, the fields wait for a human.

The scan path never books anything. It stores the picture as the preserved
original, records what recognition proposed beside it, and leaves the header
columns empty until an operator confirms them.
"""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import select

from backend.app.models.document_audit import DocumentAuditEvent
from backend.app.models.incoming_document import IncomingDocument
from backend.app.services import incoming_scan
from backend.app.services.incoming_documents import original_bytes
from backend.app.services.incoming_scan import (
    IncomingScanError,
    accept_scan,
    confirm_scan,
    proposal_read,
)
from backend.app.services.ocr import OcrUnavailable, ScannedField, ScanProposal

EINVOICE = Path(__file__).parents[2] / "fixtures" / "einvoice" / "expected" / "xrechnung-ubl-invoice.xml"


def _png(width: int = 64, height: int = 64) -> bytes:
    image = Image.new("RGB", (width, height), "white")
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    image.close()
    return stream.getvalue()


def _proposal() -> ScanProposal:
    def field(key: str, value: str | None, raw: str | None, confidence: float) -> ScannedField:
        return ScannedField(
            key=key,
            value=value,
            raw=raw,
            confidence=confidence,
            evidence=() if raw is None else (f"{key}: {raw}",),
        )

    return ScanProposal(
        supplier=field("supplier", "muster & söhne gmbh", "Muster & Söhne GmbH", 0.72),
        date=field("date", date(2026, 6, 5).isoformat(), "05.06.2026", 0.99),
        amount=field("amount", "1234.56", "1.234,56", 0.99),
        invoice_number=field("invoice_number", "RE-2026-0001", "RE-2026-0001", 0.95),
        language="deu+eng",
        text_excerpt=("Muster & Söhne GmbH", "Rechnungsdatum: 05.06.2026"),
    )


@pytest.fixture
def recognizes(monkeypatch):
    """Stand in for Tesseract: the parser is tested on its own, not here."""
    monkeypatch.setattr(incoming_scan, "read_proposal", lambda _content: _proposal())


async def _accept(db_session, content: bytes, filename: str = "beleg.png"):
    return await accept_scan(
        db_session,
        content=content,
        filename=filename,
        content_type="image/png",
        actor_id=None,
        correlation_id="incoming-scan-test",
    )


async def test_a_photographed_receipt_is_stored_with_its_picture(db_session, monkeypatch, tmp_path, recognizes):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    picture = _png()

    document, created = await _accept(db_session, picture)
    await db_session.commit()

    assert created is True
    assert document.source_kind == "scan"
    assert document.content_type == "image/png"
    assert document.byte_size == len(picture)
    assert document.sha256 == sha256(picture).hexdigest()
    # The picture is the preserved original, exactly as it arrived.
    assert original_bytes(document) == picture
    stored = tmp_path / "data" / document.storage_path
    assert stored.read_bytes() == picture
    assert stored.suffix == ".png"


async def test_the_proposal_is_recorded_beside_the_document(db_session, monkeypatch, tmp_path, recognizes):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))

    document, _ = await _accept(db_session, _png())
    await db_session.commit()

    proposal = proposal_read(document)
    assert proposal is not None
    assert proposal.language == "deu+eng"
    assert {field.key for field in proposal.fields} == {"supplier", "date", "amount", "invoice_number"}
    amount = next(field for field in proposal.fields if field.key == "amount")
    assert amount.value == "1234.56"
    assert amount.raw == "1.234,56"
    assert amount.confidence > 0.9


async def test_the_proposal_is_never_confirmed_automatically(db_session, monkeypatch, tmp_path, recognizes):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))

    document, _ = await _accept(db_session, _png())
    await db_session.commit()
    await db_session.refresh(document)

    # Nothing may look like a verified invoice until a human said so.
    assert document.status == "proposed"
    assert document.validation_status == "proposed"
    assert document.seller_name is None
    assert document.document_number is None
    assert document.issue_date is None
    assert document.grand_total is None
    assert proposal_read(document) is not None
    assert proposal_read(document).confirmed_at is None


async def test_the_scan_is_audited_as_a_proposal(db_session, monkeypatch, tmp_path, recognizes):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))

    await _accept(db_session, _png())
    await db_session.commit()

    event = await db_session.scalar(
        select(DocumentAuditEvent).where(DocumentAuditEvent.action == "incoming_document_scanned")
    )
    assert event is not None
    assert sorted(event.after["proposed"]) == ["amount", "date", "invoice_number", "supplier"]


async def test_a_readable_e_invoice_takes_the_structured_way(db_session, monkeypatch, tmp_path, recognizes):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    invoice = EINVOICE.read_bytes()

    document, created = await _accept(db_session, invoice, filename="rechnung.xml")
    await db_session.commit()

    assert created is True
    # The invoice reader had precedence, so the fields come from the document
    # and no text recognition ran over it.
    assert document.source_kind == "xml"
    assert document.status == "imported"
    assert document.validation_status == "valid"
    assert document.document_number == "RE-2026-0001"
    assert document.grand_total == Decimal("119.00")
    assert proposal_read(document) is None


async def test_the_same_picture_twice_returns_the_first_document(db_session, monkeypatch, tmp_path, recognizes):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    picture = _png()

    first, created = await _accept(db_session, picture)
    await db_session.commit()
    second, created_again = await _accept(db_session, picture, filename="beleg-kopie.png")
    await db_session.commit()

    assert created is True
    assert created_again is False
    assert second.id == first.id


async def test_a_picture_grows_a_named_refusal_when_tesseract_is_missing(db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))

    def unavailable(_content: bytes):
        raise OcrUnavailable("Text recognition is not installed: the tesseract program was not found")

    monkeypatch.setattr(incoming_scan, "read_proposal", unavailable)

    with pytest.raises(IncomingScanError) as failure:
        await _accept(db_session, _png())
    await db_session.rollback()

    assert failure.value.code == "INCOMING_SCAN_OCR_UNAVAILABLE"
    assert "not installed" in str(failure.value)


async def test_a_file_that_is_no_picture_is_refused(db_session, monkeypatch, tmp_path, recognizes):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))

    with pytest.raises(IncomingScanError) as failure:
        await _accept(db_session, b"PK\\x03\\x04 definitely not a picture", filename="beleg.pdf")
    await db_session.rollback()

    assert failure.value.code == "INCOMING_SCAN_FORMAT_UNSUPPORTED"


async def test_the_scan_size_limit_matches_the_upload_limit(db_session, monkeypatch, tmp_path, recognizes):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(incoming_scan, "MAX_SCAN_BYTES", 128)

    with pytest.raises(IncomingScanError) as failure:
        await _accept(db_session, _png(256, 256))
    await db_session.rollback()

    assert failure.value.code == "INCOMING_SCAN_TOO_LARGE"


async def test_a_picture_beyond_the_pixel_budget_is_refused(db_session, monkeypatch, tmp_path, recognizes):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(incoming_scan, "MAX_SCAN_PIXELS", 100)

    with pytest.raises(IncomingScanError) as failure:
        await _accept(db_session, _png(64, 64))
    await db_session.rollback()

    assert failure.value.code == "INCOMING_SCAN_TOO_LARGE"


async def test_confirming_writes_the_header_and_records_the_step(db_session, monkeypatch, tmp_path, recognizes):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    document, _ = await _accept(db_session, _png())
    await db_session.commit()

    await confirm_scan(
        db_session,
        document,
        supplier_name="Muster & Söhne GmbH",
        issue_date="2026-06-05",
        amount="1234.56",
        document_number="RE-2026-0001",
        actor_id=None,
        correlation_id="incoming-scan-confirm",
    )
    await db_session.commit()
    await db_session.refresh(document)

    assert document.status == "imported"
    assert document.validation_status == "valid"
    assert document.seller_name == "Muster & Söhne GmbH"
    assert document.issue_date == date(2026, 6, 5)
    assert document.grand_total == Decimal("1234.56")
    assert document.document_number == "RE-2026-0001"
    # The proposal stays readable, now with its confirmation time.
    assert proposal_read(document).confirmed_at is not None

    event = await db_session.scalar(
        select(DocumentAuditEvent).where(DocumentAuditEvent.action == "incoming_document_scan_confirmed")
    )
    assert event is not None
    assert event.after["document_number"] == "RE-2026-0001"
    assert event.before["document_number"] is None
    # The picture is still the untouched original after the confirmation.
    assert original_bytes(document) == _png()


async def test_confirming_twice_is_refused(db_session, monkeypatch, tmp_path, recognizes):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    document, _ = await _accept(db_session, _png())
    await db_session.commit()
    await confirm_scan(
        db_session,
        document,
        supplier_name=None,
        issue_date=None,
        amount=None,
        document_number=None,
        actor_id=None,
        correlation_id="incoming-scan-first",
    )
    await db_session.commit()

    with pytest.raises(IncomingScanError) as failure:
        await confirm_scan(
            db_session,
            document,
            supplier_name="Zweite GmbH",
            issue_date=None,
            amount=None,
            document_number=None,
            actor_id=None,
            correlation_id="incoming-scan-second",
        )
    await db_session.rollback()

    assert failure.value.code == "INCOMING_SCAN_NOTHING_TO_CONFIRM"


async def test_a_broken_confirmation_value_is_refused(db_session, monkeypatch, tmp_path, recognizes):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    document, _ = await _accept(db_session, _png())
    await db_session.commit()

    with pytest.raises(IncomingScanError) as failure:
        await confirm_scan(
            db_session,
            document,
            supplier_name="Muster & Söhne GmbH",
            issue_date="2026-02-31",
            amount=None,
            document_number=None,
            actor_id=None,
            correlation_id="incoming-scan-invalid-date",
        )
    await db_session.rollback()

    assert failure.value.code == "INCOMING_SCAN_VALUE_INVALID"


async def test_a_scan_without_proposal_reads_as_no_proposal(db_session):
    plain = IncomingDocument(payload={"lines": 3})
    assert proposal_read(plain) is None
