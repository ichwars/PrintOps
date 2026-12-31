from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from backend.app.schemas.commercial_document import (
    CommercialDocumentDraft,
    CommercialDocumentLineDraft,
    IssuedDocumentSnapshot,
    SnapshotLine,
    print_service_net,
    print_service_unit_price,
)
from backend.app.services.commercial_documents import _amounts, validate_document
from backend.app.services.einvoice.canonical import from_snapshot, validate_math


def _line(*, net: str = "100.00", tax_rate: str = "19.00") -> CommercialDocumentLineDraft:
    return CommercialDocumentLineDraft(
        position=1,
        description="3D-Druck",
        quantity=Decimal("1.000"),
        unit_code="C62",
        unit_price=Decimal(net),
        net_amount=Decimal(net),
        tax_category_code="S",
        tax_rate=Decimal(tax_rate),
    )


def _draft(document_type: str, **updates) -> CommercialDocumentDraft:
    values = {
        "document_type": document_type,
        "business_profile_id": 1,
        "customer_id": None,
        "language": "de-DE",
        "currency": "EUR",
        "lines": (_line(),),
        "content_options": {},
    }
    values.update(updates)
    return CommercialDocumentDraft(**values)


def test_delivery_note_rejects_prices_and_internal_calculation():
    draft = _draft(
        "delivery_note",
        content_options={"show_prices": True, "include_internal_calculation": True},
    )

    findings = validate_document(draft)

    assert {item.code for item in findings} == {
        "delivery_prices_forbidden",
        "internal_calculation_forbidden",
    }


def test_final_invoice_requires_prior_payment_deductions_by_tax_group():
    draft = _draft(
        "final_invoice",
        content_options={
            "prior_invoices": [{"document_id": 10, "tax_category_code": "S", "tax_rate": "19.00", "gross": "119.00"}],
            "prior_payment_deductions": [],
        },
    )

    findings = validate_document(draft)

    assert any(item.code == "prior_payment_deduction_missing" for item in findings)


def test_reminder_has_no_vat_and_requires_invoice_balance_reference():
    draft = _draft(
        "payment_reminder",
        lines=(_line(net="10.00"),),
        content_options={"invoice_balance": "10.00"},
    )

    findings = validate_document(draft)

    assert {item.code for item in findings} == {
        "reminder_invoice_reference_missing",
        "reminder_vat_forbidden",
    }


def test_self_billing_requires_external_issuer_number_and_buyer_role():
    findings = validate_document(_draft("self_billing"))

    assert {item.code for item in findings} == {
        "self_billing_external_number_missing",
        "self_billing_issuer_role_invalid",
    }


def test_complete_final_invoice_deductions_match_tax_groups():
    draft = _draft(
        "final_invoice",
        content_options={
            "original_document_id": 9,
            "prior_invoices": [{"document_id": 10, "tax_category_code": "S", "tax_rate": "19.00", "gross": "119.00"}],
            "prior_payment_deductions": [
                {"document_id": 10, "tax_category_code": "S", "tax_rate": "19.00", "gross": "119.00"}
            ],
        },
    )

    assert validate_document(draft) == ()


def test_document_draft_rejects_duplicate_line_positions():
    with pytest.raises(ValidationError, match="line positions"):
        _draft("invoice", lines=(_line(), _line()))


def _amounts_line(position: int, net: str, tax_rate: str) -> CommercialDocumentLineDraft:
    line = _line(net=net, tax_rate=tax_rate)
    return line.model_copy(update={"position": position})


def test_stored_tax_rounds_each_tax_group_half_up():
    lines = (_amounts_line(1, "1.50", "19.00"),)

    assert _amounts(lines)[1] == Decimal("0.29")


def test_stored_tax_sums_rounded_tax_groups():
    lines = (_amounts_line(1, "1.50", "19.00"), _amounts_line(2, "0.25", "7.00"))

    assert _amounts(lines)[1] == Decimal("0.31")


def test_stored_tax_rounds_once_per_group_not_per_line():
    lines = tuple(_amounts_line(position, "0.10", "19.00") for position in range(1, 11))

    assert _amounts(lines)[1] == Decimal("0.19")


def test_stored_totals_satisfy_einvoice_math_validation():
    lines = (_amounts_line(1, "1.50", "19.00"), _amounts_line(2, "0.25", "7.00"))
    subtotal, tax, total = _amounts(lines)
    snapshot = IssuedDocumentSnapshot(
        document_type="invoice",
        number="RE-2026-0001",
        issue_date=date(2026, 7, 20),
        language="de-DE",
        currency="EUR",
        seller={
            "name": "Muster & Söhne GmbH",
            "address": {"line1": "Werkstraße 1", "city": "Berlin", "postal_code": "10115", "country_code": "DE"},
            "electronic_address": "rechnung@example.de",
            "electronic_address_scheme": "EM",
        },
        buyer={
            "name": "Atelier Nord GmbH",
            "address": {"line1": "Hafenweg 3", "city": "Hamburg", "postal_code": "20457", "country_code": "DE"},
            "electronic_address": "04011000-12345-34",
            "electronic_address_scheme": "0204",
        },
        lines=tuple(
            SnapshotLine(
                position=line.position,
                description=line.description,
                quantity=line.quantity,
                unit_code=line.unit_code,
                unit_price=line.unit_price,
                net_amount=line.net_amount,
                tax_category_code=line.tax_category_code,
                tax_rate=line.tax_rate,
            )
            for line in lines
        ),
        totals={"line_net": subtotal, "tax": tax, "payable": total},
        payment={"means_code": "58"},
    )

    assert validate_math(from_snapshot(snapshot)) == ()


def test_warehouse_line_requires_an_article_reference():
    with pytest.raises(ValidationError, match="must reference a warehouse article"):
        CommercialDocumentLineDraft(
            position=1,
            description="Filamentrolle",
            quantity=Decimal("1.000"),
            unit_code="C62",
            unit_price=Decimal("24.90"),
            net_amount=Decimal("24.90"),
            tax_category_code="S",
            tax_rate=Decimal("19.00"),
            line_kind="warehouse_article",
        )


def test_plain_line_cannot_carry_an_article_reference():
    with pytest.raises(ValidationError, match="Only a warehouse line may reference"):
        CommercialDocumentLineDraft(
            position=1,
            description="Filamentrolle",
            quantity=Decimal("1.000"),
            unit_code="C62",
            unit_price=Decimal("24.90"),
            net_amount=Decimal("24.90"),
            tax_category_code="S",
            tax_rate=Decimal("19.00"),
            warehouse_article_id=7,
        )


def _print_service_line(*, net: str = "0.00", unit_price: str = "0.00") -> CommercialDocumentLineDraft:
    return CommercialDocumentLineDraft(
        position=1,
        description="Druckleistung",
        quantity=Decimal("2.000"),
        unit_code="HUR",
        unit_price=Decimal(unit_price),
        net_amount=Decimal(net),
        tax_category_code="S",
        tax_rate=Decimal("19.00"),
        line_kind="print_service",
        internal_calculation={"print_service": {"hourly_rate": "45.00", "material_share": "30.00"}},
    )


def test_print_service_line_must_carry_rate_and_material_share():
    with pytest.raises(ValidationError, match="hourly_rate and a material_share"):
        CommercialDocumentLineDraft(
            position=1,
            description="Druckleistung",
            quantity=Decimal("2.000"),
            unit_code="HUR",
            unit_price=Decimal("45.00"),
            net_amount=Decimal("120.00"),
            tax_category_code="S",
            tax_rate=Decimal("19.00"),
            line_kind="print_service",
            internal_calculation={"print_service": {"hourly_rate": "45.00"}},
        )


def test_print_service_amount_mismatch_is_a_finding():
    draft = _draft("invoice", lines=(_print_service_line(net="120.00", unit_price="60.00"),))
    assert validate_document(draft) == ()


def test_print_service_derives_hours_times_rate_plus_material():
    # Two hours at 45.00 plus 30.00 material share.
    assert print_service_net(_print_service_line()) == Decimal("120.00")


def test_print_service_wrong_amount_is_blocking():
    draft = _draft("invoice", lines=(_print_service_line(net="90.00", unit_price="60.00"),))

    findings = validate_document(draft)

    assert {item.code for item in findings} == {"print_service_amount_mismatch"}


def test_print_service_wrong_unit_price_is_blocking():
    draft = _draft("invoice", lines=(_print_service_line(net="120.00", unit_price="40.00"),))

    findings = validate_document(draft)

    assert {item.code for item in findings} == {"print_service_rate_mismatch"}


def _eu_draft(
    *, treatment: str = "intra_community_supply", rate: str = "0.00", category: str = "K"
) -> CommercialDocumentDraft:
    return CommercialDocumentDraft(
        document_type="eu_invoice",
        business_profile_id=1,
        language="de-DE",
        currency="EUR",
        lines=(
            CommercialDocumentLineDraft(
                position=1,
                description="Additiv gefertigtes Bauteil",
                quantity=Decimal("1.000"),
                unit_code="C62",
                unit_price=Decimal("100.00"),
                net_amount=Decimal("100.00"),
                tax_category_code=category,
                tax_rate=Decimal(rate),
            ),
        ),
        tax_decision={
            "treatment": treatment,
            "category_code": category,
            "rate": rate,
            "legal_reason_code": "VATEX-EU-IC",
            "legal_reason_text": "Steuerfreie innergemeinschaftliche Lieferung",
            "buyer_vat_id": "DE987654321",
        },
    )


def test_eu_invoice_accepts_an_intra_community_supply():
    assert validate_document(_eu_draft()) == ()


def test_eu_invoice_accepts_a_reverse_charged_service():
    draft = _eu_draft(treatment="eu_reverse_charge", category="AE")
    assert validate_document(draft) == ()


def test_eu_invoice_needs_a_tax_treatment():
    findings = validate_document(_eu_draft(treatment="domestic_standard"))

    assert {item.code for item in findings} == {"eu_invoice_treatment_missing"}


def test_eu_invoice_bills_no_tax_on_its_lines():
    findings = validate_document(_eu_draft(rate="19.00", category="S"))

    assert {item.code for item in findings} == {"eu_invoice_tax_category_invalid"}


def test_eu_invoice_needs_the_buyer_vat_id_and_the_printed_reason():
    draft = _eu_draft().model_copy(update={"tax_decision": {"treatment": "intra_community_supply"}})

    findings = validate_document(draft)

    assert {item.code for item in findings} == {"eu_invoice_buyer_vat_missing", "eu_invoice_reason_missing"}


def test_eu_invoice_is_payment_recordable():
    from backend.app.services.commercial_documents import _initial_payment_status
    from backend.app.services.document_catalog import DocumentType

    assert _initial_payment_status(DocumentType.EU_INVOICE) == "unpaid"


def test_print_service_line_needs_billable_units_for_its_material():
    with pytest.raises(ValidationError, match="billable units for its material share"):
        CommercialDocumentLineDraft(
            position=1,
            description="Druckleistung",
            quantity=Decimal("0.000"),
            unit_code="HUR",
            unit_price=Decimal("0.00"),
            net_amount=Decimal("30.00"),
            tax_category_code="S",
            tax_rate=Decimal("19.00"),
            line_kind="print_service",
            internal_calculation={"print_service": {"hourly_rate": "45.00", "material_share": "30.00"}},
        )


def test_an_uneven_material_share_keeps_its_price_precision():
    line = _print_service_line(net="0.00", unit_price="0.00").model_copy(
        update={
            "quantity": Decimal("24.000"),
            "internal_calculation": {"print_service": {"hourly_rate": "45.00", "material_share": "1.00"}},
        }
    )

    # 24 × 45.00 + 1.00 = 1081.00, which is 45.041667 per hour.
    assert print_service_net(line) == Decimal("1081.00")
    assert print_service_unit_price(line) == Decimal("45.041667")
