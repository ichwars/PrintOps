from __future__ import annotations

from dataclasses import asdict

from backend.app.schemas.commercial_document import IssuedDocumentSnapshot, SnapshotLine
from backend.app.schemas.einvoice import CanonicalInvoice


def build_snapshot(invoice: CanonicalInvoice, *, required: bool = True) -> IssuedDocumentSnapshot:
    """Turn the canonical invoice into the frozen snapshot an issued document carries."""
    return IssuedDocumentSnapshot(
        document_type="invoice",
        number=invoice.invoice_number,
        issue_date=invoice.issue_date,
        service_date=invoice.service_date,
        due_date=invoice.due_date,
        language=invoice.language,
        currency=invoice.currency,
        seller=asdict(invoice.seller),
        buyer={**asdict(invoice.buyer), "buyer_reference": invoice.buyer_reference},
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
                product_identifier=line.product_identifier,
            )
            for line in invoice.lines
        ),
        totals={
            "line_net": invoice.line_net_total,
            "allowance": invoice.allowance_total,
            "charge": invoice.charge_total,
            "tax": invoice.tax_total,
            "invoice_total": invoice.invoice_total,
            "paid": invoice.paid_amount,
            "payable": invoice.payable_amount,
        },
        payment=asdict(invoice.payment),
        references=tuple(asdict(item) for item in invoice.references),
        metadata={
            "einvoice": {
                "required": required,
                "standard": "xrechnung",
                "syntax": "ubl_2_1",
                "profile": "xrechnung",
            }
        },
    )
