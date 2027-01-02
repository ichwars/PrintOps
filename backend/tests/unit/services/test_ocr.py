"""Reading the four header fields of a photographed receipt.

The parser is checked against the text a real receipt carries, so a German
spelling, an English spelling, a thousands separator and an ambiguous date are
covered without needing a picture or a Tesseract installation.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from backend.app.services import ocr
from backend.app.services.ocr import (
    OcrUnavailable,
    RecognizedText,
    ScanProposal,
    TextLine,
    amounts_in,
    dates_in,
    parse_fields,
    require_tesseract,
)


def _recognized(*lines: str, confidence: float = 0.9) -> RecognizedText:
    return RecognizedText(
        text="\n".join(lines),
        lines=tuple(TextLine(text=line, confidence=confidence) for line in lines),
        language="deu+eng",
    )


def _field(proposal: ScanProposal, key: str):
    return next(item for item in proposal.fields() if item.key == key)


GERMAN_RECEIPT = (
    "Muster & Söhne GmbH",
    "Werkstraße 12, 80331 München",
    "Rechnungsnummer: RE-2026-0001",
    "Rechnungsdatum: 05.06.2026",
    "Gesamtbetrag 1.234,56 EUR",
)

ENGLISH_RECEIPT = (
    "Northwind Traders Ltd",
    "Invoice Number: INV-4711",
    "Date: 06/25/2026",
    "Total amount 1,234.56 EUR",
)


def test_a_german_receipt_yields_all_four_fields():
    proposal = parse_fields(_recognized(*GERMAN_RECEIPT))

    assert _field(proposal, "supplier").value == "muster & söhne gmbh"
    assert _field(proposal, "date").value == date(2026, 6, 5).isoformat()
    assert _field(proposal, "amount").value == "1234.56"
    assert _field(proposal, "invoice_number").value == "RE-2026-0001"


def test_an_english_receipt_yields_all_four_fields():
    proposal = parse_fields(_recognized(*ENGLISH_RECEIPT))

    assert "northwind traders ltd" in (_field(proposal, "supplier").value or "")
    assert _field(proposal, "amount").value == "1234.56"
    assert _field(proposal, "invoice_number").value == "INV-4711"
    # 06/25/2026 cannot be a German day-first date, so the month-first reading
    # wins — the English spelling as the fallback the intake promises.
    assert _field(proposal, "date").value == date(2026, 6, 25).isoformat()


def test_a_slash_date_that_only_works_month_first_is_read_that_way():
    proposal = parse_fields(_recognized("Total", "Date: 06/25/2026"))

    assert _field(proposal, "date").value == date(2026, 6, 25).isoformat()


def test_an_ambiguous_slash_date_stays_day_first():
    # German comes first: 06/05/2026 is the sixth of May, not the fifth of June.
    proposal = parse_fields(_recognized("Date: 06/05/2026"))

    assert _field(proposal, "date").value == date(2026, 5, 6).isoformat()


def test_an_ambiguous_german_date_is_read_day_first():
    assert dates_in("05.06.2026")[0][0] == date(2026, 6, 5)
    # The second reading is still reachable for a document that means it.
    assert dates_in("25.06.2026")[0][0] == date(2026, 6, 25)


def test_the_invoice_date_label_beats_a_collected_stray_date():
    proposal = parse_fields(_recognized("Leistungszeitraum 01.01.2026", "Rechnungsdatum: 05.06.2026"))

    assert _field(proposal, "date").value == date(2026, 6, 5).isoformat()
    assert _field(proposal, "date").confidence > 0.5


def test_a_thousands_separator_amount_is_read_german_first():
    assert amounts_in("1.234,56")[0][0] == Decimal("1234.56")
    assert amounts_in("1234,56")[0][0] == Decimal("1234.56")


def test_an_english_grouped_amount_is_read_as_the_fallback():
    assert amounts_in("1,234.56")[0][0] == Decimal("1234.56")


def test_an_amount_without_decimals_stays_whole():
    assert amounts_in("Gesamt 999 EUR")[0][0] == Decimal("999")


def test_every_proposal_carries_the_line_it_was_read_from():
    proposal = parse_fields(_recognized(*GERMAN_RECEIPT))

    amount = _field(proposal, "amount")
    assert amount.evidence == ("Gesamtbetrag 1.234,56 EUR",)
    assert amount.raw == "1.234,56"
    assert 0.0 < amount.confidence <= 1.0


def test_an_unreadable_receipt_proposes_nothing_instead_of_guessing():
    proposal = parse_fields(_recognized("..", "-", "1"))

    assert [item.value for item in proposal.fields()] == [None, None, None, None]
    assert all(item.confidence == 0.0 for item in proposal.fields())


def test_the_proposal_serializes_with_confidence_and_evidence():
    payload = parse_fields(_recognized(*GERMAN_RECEIPT)).as_dict()

    fields = {item["key"]: item for item in payload["fields"]}
    assert set(fields) == {"supplier", "date", "amount", "invoice_number"}
    assert fields["amount"]["raw"] == "1.234,56"
    assert isinstance(fields["amount"]["confidence"], float)
    assert fields["amount"]["evidence"] == ["Gesamtbetrag 1.234,56 EUR"]


def test_a_missing_tesseract_program_is_a_named_failure(monkeypatch):
    monkeypatch.setattr(ocr, "tesseract_available", lambda: False)

    with pytest.raises(OcrUnavailable) as failure:
        require_tesseract()

    assert failure.value.code == "INCOMING_SCAN_OCR_UNAVAILABLE"
    assert "not installed" in str(failure.value)


def test_recognition_refuses_to_run_without_the_program(monkeypatch):
    monkeypatch.setattr(ocr, "tesseract_available", lambda: False)

    with pytest.raises(OcrUnavailable):
        ocr.recognize(b"\x89PNG\r\n\x1a\n not a real picture")


def test_the_language_is_configurable(monkeypatch):
    monkeypatch.setenv(ocr.LANGUAGE_ENV, "deu")
    assert ocr.configured_language() == "deu"
    monkeypatch.delenv(ocr.LANGUAGE_ENV)
    assert ocr.configured_language() == ocr.DEFAULT_LANGUAGE == "deu+eng"
