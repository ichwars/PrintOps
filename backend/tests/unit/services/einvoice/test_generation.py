from __future__ import annotations

from decimal import Decimal

import pytest

from backend.app.models.commercial_document import CommercialDocument
from backend.app.services.commercial_documents import (
    EInvoiceValidationFailed,
    generate_required_artifact,
)
from backend.app.services.einvoice.rendering import render_e_invoice
from backend.tests.unit.services.einvoice.snapshots import build_snapshot


def _snapshot(canonical_invoice, *, required: bool = True):
    return build_snapshot(canonical_invoice, required=required)


@pytest.mark.asyncio
async def test_required_artifact_is_rendered_and_officially_validated(canonical_invoice):
    artifact = await generate_required_artifact(
        None,
        CommercialDocument(customer_id=1),
        _snapshot(canonical_invoice),
    )

    assert artifact is not None
    assert artifact.kind == "xrechnung_xml"
    assert artifact.validation_status == "valid"
    assert artifact.validation_report["valid"] is True
    assert artifact.rule_versions["xrechnung"] == "3.0.2-2026-01-31"


@pytest.mark.asyncio
async def test_non_required_artifact_is_not_generated(canonical_invoice):
    artifact = await generate_required_artifact(
        None,
        CommercialDocument(customer_id=1),
        _snapshot(canonical_invoice, required=False),
    )

    assert artifact is None


@pytest.mark.asyncio
async def test_math_mismatch_stops_artifact_generation(canonical_invoice):
    snapshot = _snapshot(canonical_invoice).model_copy(
        update={"totals": {**_snapshot(canonical_invoice).totals, "tax": Decimal("1.00")}}
    )

    with pytest.raises(EInvoiceValidationFailed, match="tax_total_mismatch"):
        await generate_required_artifact(None, CommercialDocument(customer_id=1), snapshot)


def test_explicit_zugferd_choice_renders_a_cii_artifact(canonical_invoice):
    artifact = render_e_invoice(
        _snapshot(canonical_invoice, required=False),
        standard="zugferd",
        syntax="cii",
        profile="en16931",
    )

    assert artifact.kind == "zugferd_xml"
    assert artifact.validation_status == "valid"
    assert artifact.validation_report["syntax"] == "cii-d22b"
    assert artifact.validation_report["profile"] == "en16931"


def test_explicit_xrechnung_cii_choice_normalizes_the_syntax(canonical_invoice):
    artifact = render_e_invoice(
        _snapshot(canonical_invoice, required=False),
        standard="xrechnung",
        syntax="cii",
        profile="xrechnung",
    )

    assert artifact.kind == "xrechnung_xml"
    assert artifact.validation_report["syntax"] == "cii-d16b"


def test_unknown_standard_is_rejected(canonical_invoice):
    with pytest.raises(EInvoiceValidationFailed, match="Unsupported E-invoice standard"):
        render_e_invoice(
            _snapshot(canonical_invoice, required=False),
            standard="facturx",
            syntax="cii",
            profile="en16931",
        )
