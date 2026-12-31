from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from hashlib import sha256
from typing import Any, Literal

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from backend.app.models.business_profile import BusinessProfile
from backend.app.models.commercial_document import (
    CommercialDocument,
    CommercialDocumentLine,
    DocumentNumberReservation,
    DocumentPayment,
    DocumentRelation,
)
from backend.app.models.customer import Customer, CustomerAccount
from backend.app.models.document_configuration import DocumentConfiguration, EInvoicePolicy
from backend.app.models.warehouse_article import WarehouseArticle
from backend.app.schemas.commercial_document import (
    CommercialDocumentDraft,
    CommercialDocumentLineDraft,
    IssuedDocumentSnapshot,
    RecordPaymentCommand,
    SnapshotLine,
    normalize_line_kind,
    print_service_cost,
    print_service_net,
    print_service_unit_price,
)
from backend.app.services.document_audit import append_audit
from backend.app.services.document_catalog import DOCUMENT_CAPABILITIES, DocumentType
from backend.app.services.document_configuration import activate_due_configurations
from backend.app.services.document_numbering import reserve_document_number
from backend.app.services.document_readiness import check_issuance_readiness
from backend.app.services.document_snapshot import attach_issued_snapshot, render_issued_pdf
from backend.app.services.document_tax import round_money, tax_total
from backend.app.services.einvoice.artifacts import store_artifact
from backend.app.services.einvoice.canonical import from_snapshot, validate_math
from backend.app.services.einvoice.validator import (
    EInvoiceValidationReport,
    validate_xml,
)
from backend.app.services.einvoice.xrechnung import render_xrechnung
from backend.app.services.einvoice.zugferd import render_zugferd
from backend.app.services.order_errors import ResourceInUseError, ResourceNotFoundError, VersionConflictError


class InvalidDocumentTransition(ResourceInUseError):
    pass


class DocumentValidationFailed(ResourceInUseError):
    def __init__(self, findings: tuple[DocumentFinding, ...]):
        super().__init__("The commercial document is not ready")
        self.findings = findings


class EInvoiceValidationFailed(ResourceInUseError):
    failure_code = "einvoice_invalid"


class IssuanceConflict(ResourceInUseError):
    pass


@dataclass(frozen=True, slots=True)
class GeneratedArtifact:
    kind: str
    content_type: str
    content: bytes
    sha256: str
    report: EInvoiceValidationReport

    @property
    def validation_status(self) -> str:
        return "valid" if self.report.valid else "invalid"

    @property
    def validation_report(self) -> dict:
        return self.report.to_dict()

    @property
    def rule_versions(self) -> dict:
        return dict(self.report.rule_versions)


async def generate_required_artifact(
    session: AsyncSession,
    document: CommercialDocument,
    snapshot: IssuedDocumentSnapshot,
) -> GeneratedArtifact | None:
    """Render and officially validate the E-invoice required by the frozen snapshot."""
    del session
    policy = dict(snapshot.metadata.get("einvoice") or {})
    if document.customer_id is None or not policy.get("required"):
        return None

    standard = str(policy.get("standard") or "xrechnung").lower()
    syntax = str(policy.get("syntax") or "ubl_2_1").lower()
    profile = str(policy.get("profile") or "xrechnung").lower()
    try:
        invoice = from_snapshot(snapshot)
        math_findings = validate_math(invoice)
        if math_findings:
            details = ", ".join(f"{item.code} ({item.path})" for item in math_findings)
            raise EInvoiceValidationFailed(f"E-invoice totals are inconsistent: {details}")

        if standard == "xrechnung":
            if syntax in {"ubl", "ubl_2_1", "ubl-2.1"}:
                renderer_syntax = "ubl"
            elif syntax in {"cii", "cii_d16b", "cii-d16b"}:
                renderer_syntax = "cii"
            else:
                raise ValueError(f"Unsupported XRechnung syntax {syntax!r}")
            normalized_syntax = "ubl-2.1" if renderer_syntax == "ubl" else "cii-d16b"
            xml = render_xrechnung(invoice, renderer_syntax)
            kind = "xrechnung_xml"
            profile = "xrechnung"
        elif standard == "zugferd":
            if profile not in {"en16931", "xrechnung"}:
                raise ValueError(f"Unsupported ZUGFeRD profile {profile!r}")
            xml = render_zugferd(invoice, profile)
            normalized_syntax = "cii-d22b"
            kind = "zugferd_xml"
        else:
            raise ValueError(f"Unsupported E-invoice standard {standard!r}")
    except EInvoiceValidationFailed:
        raise
    except (TypeError, ValueError) as exc:
        raise EInvoiceValidationFailed(f"E-invoice source data is incomplete: {exc}") from exc

    report = validate_xml(
        xml,
        standard=standard,
        syntax=normalized_syntax,
        profile=profile,
    )
    if not report.valid:
        detail = report.processing_error or "; ".join(
            f"{item.rule_id} {item.field_path}: {item.message}" for item in report.blockers[:10]
        )
        raise EInvoiceValidationFailed(f"Generated electronic invoice is invalid: {detail}")
    return GeneratedArtifact(
        kind=kind,
        content_type="application/xml",
        content=xml,
        sha256=sha256(xml).hexdigest(),
        report=report,
    )


@dataclass(frozen=True, slots=True)
class DocumentFinding:
    severity: Literal["warning", "blocker"]
    code: str
    field_path: str
    message: str


TECHNICAL_TRANSITIONS = {
    "draft": frozenset({"validation_failed", "ready"}),
    "validation_failed": frozenset({"draft", "ready"}),
    "ready": frozenset({"draft", "issued"}),
    "issued": frozenset({"cancelled", "corrected", "replaced"}),
    "cancelled": frozenset(),
    "corrected": frozenset(),
    "replaced": frozenset(),
}

_LOAD_OPTIONS = (
    selectinload(CommercialDocument.lines),
    # The read model names both ends of the chain, so the other document comes
    # along with its type and number instead of a lazy load per relation.
    selectinload(CommercialDocument.incoming_relations).selectinload(DocumentRelation.source_document),
    selectinload(CommercialDocument.outgoing_relations).selectinload(DocumentRelation.target_document),
    selectinload(CommercialDocument.snapshot),
    selectinload(CommercialDocument.artifacts),
    selectinload(CommercialDocument.payments),
)


def _finding(code: str, field_path: str, message: str) -> DocumentFinding:
    return DocumentFinding("blocker", code, field_path, message)


def _tax_group(item: dict) -> tuple[str, Decimal]:
    return (
        str(item.get("tax_category_code") or ""),
        Decimal(str(item.get("tax_rate") or "0")),
    )


def _deduction_findings(draft: CommercialDocumentDraft) -> list[DocumentFinding]:
    prior = draft.content_options.get("prior_invoices") or []
    deductions = draft.content_options.get("prior_payment_deductions") or []
    prior_by_group: dict[tuple[str, Decimal], Decimal] = {}
    deduction_by_group: dict[tuple[str, Decimal], Decimal] = {}
    for item in prior:
        group = _tax_group(item)
        prior_by_group[group] = prior_by_group.get(group, Decimal("0")) + Decimal(str(item.get("gross") or "0"))
    for item in deductions:
        group = _tax_group(item)
        deduction_by_group[group] = deduction_by_group.get(group, Decimal("0")) + Decimal(str(item.get("gross") or "0"))

    findings: list[DocumentFinding] = []
    for group, amount in prior_by_group.items():
        if deduction_by_group.get(group) != amount:
            findings.append(
                _finding(
                    "prior_payment_deduction_missing",
                    "content_options.prior_payment_deductions",
                    f"Prior invoice deduction is incomplete for tax group {group[0]} {group[1]}",
                )
            )
    for group in deduction_by_group.keys() - prior_by_group.keys():
        findings.append(
            _finding(
                "prior_payment_deduction_unmatched",
                "content_options.prior_payment_deductions",
                f"Deduction has no prior invoice in tax group {group[0]} {group[1]}",
            )
        )
    return findings


def _print_service_findings(draft: CommercialDocumentDraft) -> list[DocumentFinding]:
    """A print-service line bills hours × machine rate plus its material share."""

    findings: list[DocumentFinding] = []
    for line in draft.lines:
        if line.line_kind != "print_service":
            continue
        expected = print_service_net(line)
        path = f"lines[{line.position}]"
        if expected is None:
            findings.append(
                _finding(
                    "print_service_cost_missing",
                    f"{path}.internal_calculation.print_service",
                    "A print-service line needs an hourly rate and a material share",
                )
            )
            continue
        cost = print_service_cost(line)
        price = print_service_unit_price(line)
        assert cost is not None and price is not None
        if line.unit_price != price:
            findings.append(
                _finding(
                    "print_service_rate_mismatch",
                    f"{path}.unit_price",
                    f"A print-service line carries {price} per unit for its hours and material share",
                )
            )
        if line.net_amount != expected:
            findings.append(
                _finding(
                    "print_service_amount_mismatch",
                    f"{path}.net_amount",
                    f"A print-service line bills {expected} for its hours and material share",
                )
            )
    return findings


def _eu_invoice_findings(draft: CommercialDocumentDraft) -> list[DocumentFinding]:
    """An EU invoice bills across a border, so it carries its own evidence.

    The tax decision names the treatment (intra-community supply of goods or a
    reverse-charged service), and every line has to bill the matching zero-rated
    category — a 19 % line on an EU invoice would tax a supply that leaves the
    country untaxed on purpose.
    """

    expected_categories = {"intra_community_supply": "K", "eu_reverse_charge": "AE"}
    decision = draft.tax_decision or {}
    treatment = decision.get("treatment")
    if treatment not in expected_categories:
        return [
            _finding(
                "eu_invoice_treatment_missing",
                "tax_decision.treatment",
                "An EU invoice needs the intra-community supply or reverse-charge treatment",
            )
        ]
    category = expected_categories[str(treatment)]
    findings: list[DocumentFinding] = []
    if not decision.get("buyer_vat_id"):
        findings.append(
            _finding(
                "eu_invoice_buyer_vat_missing",
                "tax_decision.buyer_vat_id",
                "An EU invoice needs the buyer's VAT identifier",
            )
        )
    if not decision.get("legal_reason_text"):
        findings.append(
            _finding(
                "eu_invoice_reason_missing",
                "tax_decision.legal_reason_text",
                "An EU invoice needs the legal reason printed on it",
            )
        )
    for line in draft.lines:
        if line.tax_rate != 0 or line.tax_category_code != category:
            findings.append(
                _finding(
                    "eu_invoice_tax_category_invalid",
                    f"lines[{line.position}].tax_category_code",
                    f"An EU invoice bills tax category {category} at 0 %",
                )
            )
    return findings


def validate_document(draft: CommercialDocumentDraft) -> tuple[DocumentFinding, ...]:
    findings: list[DocumentFinding] = []
    try:
        document_type = DocumentType(draft.document_type)
    except ValueError:
        return (
            _finding(
                "document_type_unknown",
                "document_type",
                f"Unsupported commercial document type {draft.document_type!r}",
            ),
        )

    options = draft.content_options
    if options.get("include_internal_calculation"):
        findings.append(
            _finding(
                "internal_calculation_forbidden",
                "content_options.include_internal_calculation",
                "Internal calculations must never appear in an external document",
            )
        )
    if document_type == DocumentType.DELIVERY_NOTE and options.get("show_prices"):
        findings.append(
            _finding(
                "delivery_prices_forbidden",
                "content_options.show_prices",
                "Delivery note prices require an explicit future policy and are disabled",
            )
        )
    if document_type == DocumentType.FINAL_INVOICE:
        findings.extend(_deduction_findings(draft))
    if document_type == DocumentType.EU_INVOICE:
        findings.extend(_eu_invoice_findings(draft))

    findings.extend(_print_service_findings(draft))

    if document_type in {DocumentType.PAYMENT_REMINDER, DocumentType.DUNNING_NOTICE}:
        if not options.get("invoice_document_id"):
            findings.append(
                _finding(
                    "reminder_invoice_reference_missing",
                    "content_options.invoice_document_id",
                    "Reminder and dunning documents require the source invoice balance",
                )
            )
        if any(line.tax_rate != 0 or line.tax_category_code not in {"O", "E"} for line in draft.lines):
            findings.append(
                _finding(
                    "reminder_vat_forbidden",
                    "lines",
                    "Reminder and dunning amounts do not add VAT",
                )
            )

    if document_type == DocumentType.SELF_BILLING:
        if not draft.external_issuer_number:
            findings.append(
                _finding(
                    "self_billing_external_number_missing",
                    "external_issuer_number",
                    "Self-billing requires the buyer-issued external number",
                )
            )
        if options.get("issuer_role") != "buyer":
            findings.append(
                _finding(
                    "self_billing_issuer_role_invalid",
                    "content_options.issuer_role",
                    "Self-billing must use the buyer as issuer",
                )
            )

    relation_required = {
        DocumentType.CANCELLATION_INVOICE,
        DocumentType.INVOICE_CORRECTION,
        DocumentType.COMMERCIAL_CREDIT_NOTE,
        # A Teil- or Schlussrechnung is only meaningful inside a chain: it
        # deducts what the earlier invoices billed, so it has to name the
        # document it continues.
        DocumentType.ADVANCE_INVOICE,
        DocumentType.PROGRESS_INVOICE,
        DocumentType.FINAL_INVOICE,
    }
    if document_type in relation_required and not options.get("original_document_id"):
        findings.append(
            _finding(
                "original_document_reference_missing",
                "content_options.original_document_id",
                f"A {document_type.value} must reference the document it continues or corrects",
            )
        )

    if document_type not in {DocumentType.PAYMENT_REMINDER, DocumentType.DUNNING_NOTICE} and not draft.lines:
        findings.append(_finding("document_lines_missing", "lines", "At least one document line is required"))
    return tuple(sorted(findings, key=lambda item: (item.field_path, item.code)))


def _line_from_draft(line: CommercialDocumentLineDraft) -> CommercialDocumentLine:
    return CommercialDocumentLine(**line.model_dump())


async def _resolve_warehouse_lines(
    session: AsyncSession,
    lines: tuple[CommercialDocumentLineDraft, ...],
) -> tuple[CommercialDocumentLineDraft, ...]:
    """Freeze the article behind every warehouse line.

    The document stores the article's number, name, sale price and tax rate as a
    snapshot in ``source_data`` and keeps only a reference next to it, so a later
    price change cannot rewrite a document that is already out. Booking the
    movement is deliberately *not* done here: a quote, an invoice and its
    cancellation must leave the shelf exactly as they found it.
    """

    referenced = {line.warehouse_article_id for line in lines if line.warehouse_article_id is not None}
    if not referenced:
        return lines
    articles = (await session.scalars(select(WarehouseArticle).where(WarehouseArticle.id.in_(referenced)))).all()
    by_id = {article.id: article for article in articles}
    missing = sorted(article_id for article_id in referenced if article_id not in by_id)
    if missing:
        raise ValueError(f"Warehouse article {missing[0]} was not found")
    inactive = sorted(article.id for article in articles if not article.is_active)
    if inactive:
        raise ValueError(f"Warehouse article {inactive[0]} is not active")
    resolved: list[CommercialDocumentLineDraft] = []
    for line in lines:
        article = by_id.get(line.warehouse_article_id or 0)
        if article is None:
            resolved.append(line)
            continue
        snapshot = dict(line.source_data or {})
        snapshot["warehouse_article"] = {
            "id": article.id,
            "sku": article.sku,
            "name": article.name,
            "unit_code": article.unit_code,
            # Fixed scale, because the article's own decimal columns come back
            # with or without trailing zeros depending on the database driver.
            "sale_price": str(Decimal(article.sale_price).quantize(Decimal("0.0001"))),
            "tax_rate": str(Decimal(article.tax_rate).quantize(Decimal("0.0001"))),
            "version": article.version,
        }
        updates: dict[str, object] = {"source_data": snapshot}
        # An E-invoice line expects the article number as its product
        # identifier, so the SKU fills the gap when the caller left it empty.
        if not line.product_identifier:
            updates["product_identifier"] = article.sku
        resolved.append(line.model_copy(update=updates))
    return tuple(resolved)


def _apply_print_service_amounts(
    lines: tuple[CommercialDocumentLineDraft, ...],
) -> tuple[CommercialDocumentLineDraft, ...]:
    """Derive a print-service line's money from its hours and material share.

    This is the one line kind whose amount is computed instead of typed, so the
    caller cannot bill a number that disagrees with the run behind it. The line
    price is the effective price per unit — the material share is spread over
    the units so an E-invoice line reconciles quantity × price against its total
    — and the rate, the share and the run behind it are frozen into
    ``source_data`` next to the amount they produced.
    """

    resolved: list[CommercialDocumentLineDraft] = []
    for line in lines:
        cost = print_service_cost(line)
        expected = print_service_net(line)
        price = print_service_unit_price(line)
        if cost is None or expected is None or price is None:
            resolved.append(line)
            continue
        material = cost.material_share if line.quantity >= 0 else -cost.material_share
        snapshot = dict(line.source_data or {})
        snapshot["print_service"] = {
            "hourly_rate": str(cost.hourly_rate),
            "material_share": str(material),
            "quantity": str(line.quantity),
            "printer_id": cost.printer_id,
            "print_run_id": cost.print_run_id,
        }
        resolved.append(
            line.model_copy(
                update={
                    "unit_price": price,
                    "net_amount": expected,
                    "source_data": snapshot,
                }
            )
        )
    return tuple(resolved)


def _reverse_print_service_snapshot(line: CommercialDocumentLine) -> None:
    """Make a print-service snapshot follow a reversal.

    ``cancel_document`` negates quantity and amount of every copied line, and a
    print-service line has its hours and its material share frozen next to them.
    Leaving those positive would record a cancellation that still claims the
    material was consumed.
    """

    payload = (line.source_data or {}).get("print_service")
    if not isinstance(payload, dict):
        return
    reversed_payload = dict(payload)
    for key in ("material_share", "quantity"):
        value = reversed_payload.get(key)
        if value is not None:
            reversed_payload[key] = str(-Decimal(str(value)))
    snapshot = dict(line.source_data or {})
    snapshot["print_service"] = reversed_payload
    line.source_data = snapshot


def _amounts(lines: tuple[CommercialDocumentLineDraft, ...]) -> tuple[Decimal, Decimal, Decimal]:
    subtotal = sum((line.net_amount for line in lines), Decimal("0.00"))
    tax = tax_total((line.tax_category_code, line.tax_rate, line.net_amount) for line in lines)
    return subtotal, tax, subtotal + tax


async def _load_document(
    session: AsyncSession,
    document_id: int,
    *,
    lock: bool = False,
) -> CommercialDocument:
    statement = select(CommercialDocument).where(CommercialDocument.id == document_id).options(*_LOAD_OPTIONS)
    if lock:
        statement = statement.with_for_update()
    document = await session.scalar(statement)
    if document is None:
        raise ResourceNotFoundError(f"Commercial document {document_id} was not found")
    return document


def _to_draft(document: CommercialDocument) -> CommercialDocumentDraft:
    return CommercialDocumentDraft(
        document_type=document.document_type,
        business_profile_id=document.business_profile_id,
        customer_id=document.customer_id,
        external_issuer_number=document.external_issuer_number,
        issue_date=document.issue_date,
        service_date=document.service_date,
        due_date=document.due_date,
        language=document.language,
        currency=document.currency,
        content_options=document.content_options or {},
        tax_decision=document.tax_decision or {},
        lines=tuple(
            CommercialDocumentLineDraft(
                position=line.position,
                description=line.description,
                quantity=line.quantity,
                unit_code=line.unit_code,
                unit_price=line.unit_price,
                net_amount=line.net_amount,
                tax_category_code=line.tax_category_code,
                tax_rate=line.tax_rate,
                product_identifier=line.product_identifier,
                line_kind=normalize_line_kind(line.line_kind),
                warehouse_article_id=line.warehouse_article_id,
                source_data=line.source_data or {},
                internal_calculation=line.internal_calculation or {},
            )
            for line in document.lines
        ),
    )


async def create_draft(
    session: AsyncSession,
    data: CommercialDocumentDraft,
    *,
    actor_id: int | None,
) -> CommercialDocument:
    lines = _apply_print_service_amounts(await _resolve_warehouse_lines(session, data.lines))
    subtotal, tax, total = _amounts(lines)
    document = CommercialDocument(
        **data.model_dump(exclude={"lines"}),
        technical_status="draft",
        payment_status=_initial_payment_status(DocumentType(data.document_type)),
        subtotal_amount=subtotal,
        tax_amount=tax,
        total_amount=total,
        open_amount=total,
        created_by_id=actor_id,
    )
    document.lines = [_line_from_draft(line) for line in lines]
    session.add(document)
    await session.flush()
    return document


async def update_draft(
    session: AsyncSession,
    document_id: int,
    expected_version: int,
    data: CommercialDocumentDraft,
) -> CommercialDocument:
    document = await _load_document(session, document_id, lock=True)
    if document.lock_version != expected_version:
        raise VersionConflictError(f"Commercial document {document_id} has changed")
    if document.technical_status not in {"draft", "validation_failed", "ready"}:
        raise InvalidDocumentTransition("Issued document content cannot be updated")
    if document.business_profile_id != data.business_profile_id:
        raise ValueError("The business profile of a document cannot be changed")

    for field, value in data.model_dump(exclude={"lines", "business_profile_id"}).items():
        setattr(document, field, value)
    lines = _apply_print_service_amounts(await _resolve_warehouse_lines(session, data.lines))
    existing_lines = {line.position: line for line in document.lines}
    requested_positions = {line.position for line in lines}
    for line in list(document.lines):
        if line.position not in requested_positions:
            document.lines.remove(line)
    for line_data in lines:
        line = existing_lines.get(line_data.position)
        if line is None:
            document.lines.append(_line_from_draft(line_data))
            continue
        for field, value in line_data.model_dump().items():
            setattr(line, field, value)
    subtotal, tax, total = _amounts(lines)
    document.subtotal_amount = subtotal
    document.tax_amount = tax
    document.total_amount = total
    document.open_amount = total
    document.technical_status = "draft"
    document.lock_version += 1
    await session.flush()
    return document


async def validate_draft(
    session: AsyncSession,
    document_id: int,
) -> tuple[DocumentFinding, ...]:
    return validate_document(_to_draft(await _load_document(session, document_id)))


_PAYMENT_RECORDABLE_TYPES = frozenset(
    {
        DocumentType.ADVANCE_INVOICE,
        DocumentType.PROGRESS_INVOICE,
        DocumentType.FINAL_INVOICE,
        DocumentType.EU_INVOICE,
        DocumentType.INVOICE,
    }
)


def _initial_payment_status(document_type: DocumentType) -> str:
    return "unpaid" if document_type in _PAYMENT_RECORDABLE_TYPES else "not_applicable"


def _payment_status(total: Decimal, paid: Decimal) -> tuple[str, Decimal]:
    open_amount = total - paid
    if paid <= 0:
        return "unpaid", total
    if open_amount > 0:
        return "partially_paid", open_amount
    if open_amount == 0:
        return "paid", Decimal("0.00")
    return "overpaid", Decimal("0.00")


async def record_payment(
    session: AsyncSession,
    document_id: int,
    command: RecordPaymentCommand,
    *,
    actor_id: int | None,
) -> CommercialDocument:
    document = await _load_document(session, document_id, lock=True)
    document_type = DocumentType(document.document_type)
    if document_type not in _PAYMENT_RECORDABLE_TYPES or document.technical_status != "issued":
        raise InvalidDocumentTransition("This commercial document does not support payments")
    if document.payment_status == "not_applicable":
        document.payment_status = "unpaid"
        document.open_amount = document.total_amount
    if document.currency.upper() != document.currency:
        document.currency = document.currency.upper()

    amount = command.amount.quantize(Decimal("0.01"))
    payment = DocumentPayment(
        document_id=document.id,
        amount=amount,
        currency=document.currency,
        paid_at=command.paid_at,
        method=command.method,
        reference=command.reference,
        note=command.note,
        recorded_by_id=actor_id,
    )
    document.payments.append(payment)
    total_paid = sum((entry.amount for entry in document.payments), Decimal("0.00"))
    document.payment_status, document.open_amount = _payment_status(document.total_amount, total_paid)
    document.lock_version += 1
    await session.flush()
    return document


async def transition_document(
    session: AsyncSession,
    document: CommercialDocument,
    target: str,
) -> CommercialDocument:
    if target not in TECHNICAL_TRANSITIONS.get(document.technical_status, frozenset()):
        raise InvalidDocumentTransition(
            f"Commercial document cannot transition from {document.technical_status} to {target}"
        )
    document.technical_status = target
    document.lock_version += 1
    await session.flush()
    return document


async def mark_ready(
    session: AsyncSession,
    document_id: int,
    expected_version: int,
) -> CommercialDocument:
    document = await _load_document(session, document_id, lock=True)
    if document.lock_version != expected_version:
        raise VersionConflictError(f"Commercial document {document_id} has changed")
    findings = validate_document(_to_draft(document))
    blockers = tuple(item for item in findings if item.severity == "blocker")
    if blockers:
        if document.technical_status != "validation_failed":
            await transition_document(session, document, "validation_failed")
        raise DocumentValidationFailed(blockers)
    return await transition_document(session, document, "ready")


_DEDUCTION_DOCUMENT_TYPES = (DocumentType.ADVANCE_INVOICE, DocumentType.PROGRESS_INVOICE)
# A document that was cancelled or corrected no longer bills what it billed, so
# the invoice that follows it must not deduct that amount again.
_REVERSED_DOCUMENT_STATUSES = frozenset({"cancelled", "corrected"})


def _gross_by_tax_group(document: CommercialDocument) -> dict[tuple[str, Decimal], Decimal]:
    """Gross amount per tax category and rate, rounded the way EN 16931 wants it."""
    net_by_group: dict[tuple[str, Decimal], Decimal] = {}
    for line in document.lines:
        key = (line.tax_category_code, line.tax_rate)
        net_by_group[key] = net_by_group.get(key, Decimal("0.00")) + line.net_amount
    gross_by_group: dict[tuple[str, Decimal], Decimal] = {}
    for key, net in net_by_group.items():
        tax = round_money(net * key[1] / Decimal("100"))
        gross_by_group[key] = round_money(net + tax)
    return gross_by_group


async def _deductions_to_carry(session: AsyncSession, source: CommercialDocument) -> list[dict]:
    """The advance and progress invoices a Teil- or Schlussrechnung has to deduct.

    Walks the whole chain backwards from ``source`` through the ``successor``
    links it was created with, so a final invoice that follows a progress
    invoice still deducts the advance payments behind it. Every document is
    visited once, so a cycle cannot loop and a long chain cannot drop its oldest
    invoice. A predecessor that was cancelled or corrected afterwards drops out:
    its amount is no longer billed.
    """

    documents: list[CommercialDocument] = (
        [source] if DocumentType(source.document_type) in _DEDUCTION_DOCUMENT_TYPES else []
    )
    seen = {source.id}
    frontier = {relation.source_document_id for relation in source.incoming_relations}
    while frontier:
        pending = frontier - seen
        if not pending:
            break
        statement = (
            select(CommercialDocument)
            .where(CommercialDocument.id.in_(pending))
            .options(selectinload(CommercialDocument.lines), selectinload(CommercialDocument.incoming_relations))
        )
        earlier = list(await session.scalars(statement))
        seen.update(document.id for document in earlier)
        frontier = {relation.source_document_id for document in earlier for relation in document.incoming_relations}
        documents.extend(
            document
            for document in earlier
            if DocumentType(document.document_type) in _DEDUCTION_DOCUMENT_TYPES
            and document.technical_status not in _REVERSED_DOCUMENT_STATUSES
        )

    documents.sort(key=lambda document: document.id)
    entries: list[dict] = []
    for document in documents:
        for (tax_category_code, tax_rate), gross in _gross_by_tax_group(document).items():
            entries.append(
                {
                    "document_id": document.id,
                    "document_number": document.number,
                    "tax_category_code": tax_category_code,
                    "tax_rate": str(tax_rate),
                    "gross": str(gross),
                }
            )
    return entries


async def create_successor(
    session: AsyncSession,
    source_document_id: int,
    successor_type: str,
    *,
    actor_id: int | None,
    relation_type: str = "successor",
) -> CommercialDocument:
    source = await _load_document(session, source_document_id, lock=True)
    source_type = DocumentType(source.document_type)
    try:
        target_type = DocumentType(successor_type)
    except ValueError as exc:
        raise ValueError(f"Unknown successor document type {successor_type!r}") from exc
    if target_type not in DOCUMENT_CAPABILITIES[source_type].allowed_successors:
        raise ValueError(f"{target_type.value} is not an allowed successor of {source_type.value}")
    if source.technical_status != "issued":
        raise InvalidDocumentTransition("Only issued documents can create successors")

    content_options: dict[str, Any] = {"original_document_id": source.id}
    if target_type == DocumentType.SELF_BILLING:
        content_options["issuer_role"] = "buyer"
    if target_type in (DocumentType.PROGRESS_INVOICE, DocumentType.FINAL_INVOICE):
        # A Teil- or Schlussrechnung carries what the earlier invoices of the
        # chain already billed, so the deduction rule has something to check
        # against instead of failing on a hand-written content_options dict.
        prior = await _deductions_to_carry(session, source)
        if prior:
            content_options["prior_invoices"] = prior
            content_options["prior_payment_deductions"] = [dict(entry) for entry in prior]
    successor = CommercialDocument(
        document_type=target_type.value,
        business_profile_id=source.business_profile_id,
        customer_id=source.customer_id,
        technical_status="draft",
        payment_status=_initial_payment_status(target_type),
        language=source.language,
        currency=source.currency,
        service_date=source.service_date,
        due_date=source.due_date,
        subtotal_amount=source.subtotal_amount,
        tax_amount=source.tax_amount,
        total_amount=source.total_amount,
        open_amount=source.open_amount,
        content_options=content_options,
        tax_decision=dict(source.tax_decision or {}),
        created_by_id=actor_id,
    )
    successor.lines = [
        CommercialDocumentLine(
            position=line.position,
            description=line.description,
            quantity=line.quantity,
            unit_code=line.unit_code,
            unit_price=line.unit_price,
            net_amount=line.net_amount,
            tax_category_code=line.tax_category_code,
            tax_rate=line.tax_rate,
            product_identifier=line.product_identifier,
            line_kind=normalize_line_kind(line.line_kind),
            warehouse_article_id=line.warehouse_article_id,
            source_data=dict(line.source_data or {}),
            internal_calculation=dict(line.internal_calculation or {}),
        )
        for line in source.lines
    ]
    successor.incoming_relations = [
        DocumentRelation(
            source_document_id=source.id,
            relation_type=relation_type,
            relation_data={"document_number": source.number},
        )
    ]
    session.add(successor)
    await session.flush()
    return successor


async def cancel_document(
    session: AsyncSession,
    document_id: int,
    *,
    reason: str,
    actor_id: int | None,
) -> CommercialDocument:
    original = await _load_document(session, document_id, lock=True)
    cancellation = await create_successor(
        session,
        document_id,
        DocumentType.CANCELLATION_INVOICE.value,
        actor_id=actor_id,
        relation_type="cancellation",
    )
    for line in cancellation.lines:
        line.quantity = -line.quantity
        line.net_amount = -line.net_amount
        _reverse_print_service_snapshot(line)
    cancellation.subtotal_amount = -original.subtotal_amount
    cancellation.tax_amount = -original.tax_amount
    cancellation.total_amount = -original.total_amount
    cancellation.open_amount = -original.open_amount
    await transition_document(session, original, "cancelled")
    await append_audit(
        session,
        action="cancel",
        object_type="commercial_document",
        object_id=original.id,
        actor_id=actor_id,
        reason=reason,
        before={"technical_status": "issued"},
        after={"technical_status": "cancelled", "successor_id": cancellation.id},
        correlation_id=f"document-cancel-{original.id}-{cancellation.id}",
    )
    return cancellation


async def correct_document(
    session: AsyncSession,
    document_id: int,
    *,
    reason: str,
    actor_id: int | None,
) -> CommercialDocument:
    original = await _load_document(session, document_id, lock=True)
    correction = await create_successor(
        session,
        document_id,
        DocumentType.INVOICE_CORRECTION.value,
        actor_id=actor_id,
        relation_type="correction",
    )
    await transition_document(session, original, "corrected")
    await append_audit(
        session,
        action="correct",
        object_type="commercial_document",
        object_id=original.id,
        actor_id=actor_id,
        reason=reason,
        before={"technical_status": "issued"},
        after={"technical_status": "corrected", "successor_id": correction.id},
        correlation_id=f"document-correct-{original.id}-{correction.id}",
    )
    return correction


@dataclass(frozen=True, slots=True)
class _IssuanceContext:
    configuration_id: int
    configuration_version: int
    tax_rule_version: str
    einvoice_rule_versions: dict[str, str]
    intent_sha256: str
    issue_date: date


def _document_intent_sha256(document: CommercialDocument) -> str:
    payload = _to_draft(document).model_dump(mode="json")
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return sha256(canonical).hexdigest()


async def _issuance_configuration(
    session: AsyncSession,
    document: CommercialDocument,
) -> DocumentConfiguration | None:
    await activate_due_configurations(session, today=document.issue_date or date.today())
    base = select(DocumentConfiguration).where(
        DocumentConfiguration.business_profile_id == document.business_profile_id,
        DocumentConfiguration.document_type == document.document_type,
        DocumentConfiguration.language == document.language,
    )
    if document.issue_date is not None:
        active = await session.scalar(
            base.where(
                DocumentConfiguration.status == "active",
                DocumentConfiguration.effective_from <= document.issue_date,
            ).order_by(
                DocumentConfiguration.effective_from.desc(),
                DocumentConfiguration.version.desc(),
            )
        )
        if active is not None:
            return active
    return await session.scalar(
        base.where(DocumentConfiguration.status == "draft").order_by(DocumentConfiguration.version.desc())
    )


async def _prepare_issuance(
    session: AsyncSession,
    document_id: int,
    expected_version: int,
) -> _IssuanceContext:
    document = await _load_document(session, document_id)
    if document.technical_status == "issued":
        raise IssuanceConflict(f"Commercial document {document_id} is already issued")
    if document.technical_status != "ready":
        raise InvalidDocumentTransition("Only ready commercial documents can be issued")
    if document.lock_version != expected_version:
        raise VersionConflictError(f"Commercial document {document_id} has changed")
    if document.issue_date is None:
        raise DocumentValidationFailed((_finding("issue_date_missing", "issue_date", "An issue date is required"),))
    document_findings = tuple(
        finding for finding in validate_document(_to_draft(document)) if finding.severity == "blocker"
    )
    if document_findings:
        raise DocumentValidationFailed(document_findings)

    configuration = await _issuance_configuration(session, document)
    if configuration is None:
        raise DocumentValidationFailed(
            (
                _finding(
                    "configuration_missing",
                    "configuration",
                    "No effective document configuration exists",
                ),
            )
        )
    readiness = await check_issuance_readiness(
        session,
        configuration.id,
        business_profile_id=document.business_profile_id,
        document_type=document.document_type,
        language=document.language,
        issue_date=document.issue_date,
    )
    blockers = tuple(
        _finding(item.code, item.field_path, item.correction)
        for item in readiness.findings
        if item.severity == "blocker"
    )
    if blockers:
        raise DocumentValidationFailed(blockers)

    einvoice = configuration.einvoice_policy
    einvoice_versions = {}
    if einvoice is not None:
        einvoice_versions = {
            "en16931": einvoice.en16931_version,
            "cius": einvoice.cius_version,
            "cius_name": einvoice.cius_name,
        }
    return _IssuanceContext(
        configuration_id=configuration.id,
        configuration_version=configuration.version,
        tax_rule_version=str((document.tax_decision or {}).get("rule_version") or "2026.1"),
        einvoice_rule_versions=einvoice_versions,
        intent_sha256=_document_intent_sha256(document),
        issue_date=document.issue_date,
    )


def _evidence_sessions(session: AsyncSession) -> async_sessionmaker[AsyncSession]:
    if session.bind is None:
        raise RuntimeError("Issuance session has no database bind")
    return async_sessionmaker(session.bind, expire_on_commit=False)


def _assert_reservation_binding(
    reservation: DocumentNumberReservation,
    *,
    document_id: int,
    intent_sha256: str,
) -> None:
    if reservation.document_id != document_id:
        raise IssuanceConflict("The idempotency key belongs to a different document")
    if reservation.intent_sha256 != intent_sha256:
        raise IssuanceConflict("The idempotency key belongs to a different document intent")


async def _existing_reservation(
    session: AsyncSession,
    idempotency_key: str,
) -> DocumentNumberReservation | None:
    return await session.scalar(
        select(DocumentNumberReservation).where(DocumentNumberReservation.idempotency_key == idempotency_key)
    )


async def _reserve_issue_evidence(
    session: AsyncSession,
    *,
    document_id: int,
    effective_date: date,
    idempotency_key: str,
    intent_sha256: str,
) -> tuple[DocumentNumberReservation, bool]:
    sessions = _evidence_sessions(session)
    async with sessions() as evidence_session:
        existing = await _existing_reservation(evidence_session, idempotency_key)
        if existing is not None:
            _assert_reservation_binding(
                existing,
                document_id=document_id,
                intent_sha256=intent_sha256,
            )
            return existing, False
        evidence_document = await evidence_session.get(CommercialDocument, document_id)
        if evidence_document is None:
            raise ResourceNotFoundError(f"Commercial document {document_id} was not found")
        try:
            reservation = await reserve_document_number(
                evidence_session,
                evidence_document,
                effective_date,
                idempotency_key=idempotency_key,
                intent_sha256=intent_sha256,
            )
            await evidence_session.flush()
            await evidence_session.commit()
            return reservation, True
        except IntegrityError:
            await evidence_session.rollback()
            existing = await _existing_reservation(evidence_session, idempotency_key)
            if existing is None:
                raise
            _assert_reservation_binding(
                existing,
                document_id=document_id,
                intent_sha256=intent_sha256,
            )
            return existing, False


async def _mark_reservation(
    session: AsyncSession,
    reservation_id: int,
    status: Literal["consumed", "voided"],
    *,
    failure_code: str | None = None,
    failure_detail: str | None = None,
) -> None:
    sessions = _evidence_sessions(session)
    async with sessions() as evidence_session:
        reservation = await evidence_session.get(DocumentNumberReservation, reservation_id)
        if reservation is None:
            raise ResourceNotFoundError(f"Document number reservation {reservation_id} was not found")
        reservation.status = status
        reservation.failure_code = failure_code
        reservation.failure_detail = failure_detail[:2000] if failure_detail else None
        reservation.finalized_at = datetime.now(UTC)
        await evidence_session.commit()


async def _wait_for_issue_replay(
    session: AsyncSession,
    reservation_id: int,
) -> None:
    sessions = _evidence_sessions(session)
    for _attempt in range(200):
        async with sessions() as evidence_session:
            reservation = await evidence_session.get(DocumentNumberReservation, reservation_id)
            if reservation is None:
                raise ResourceNotFoundError(f"Document number reservation {reservation_id} was not found")
            if reservation.status == "consumed":
                return
            if reservation.status == "voided":
                raise IssuanceConflict(
                    f"The prior issuance attempt failed with {reservation.failure_code or 'unknown'}"
                )
            document_status = await evidence_session.scalar(
                select(CommercialDocument.technical_status).where(CommercialDocument.id == reservation.document_id)
            )
            if document_status == "issued":
                reservation.status = "consumed"
                reservation.finalized_at = datetime.now(UTC)
                await evidence_session.commit()
                return
        await asyncio.sleep(0.025)
    raise IssuanceConflict("The concurrent issuance attempt did not complete in time")


async def _reload_issued_document(
    session: AsyncSession,
    document_id: int,
) -> CommercialDocument:
    statement = (
        select(CommercialDocument)
        .where(CommercialDocument.id == document_id)
        .options(*_LOAD_OPTIONS)
        .execution_options(populate_existing=True)
    )
    document = await session.scalar(statement)
    if document is None:
        raise ResourceNotFoundError(f"Commercial document {document_id} was not found")
    if document.technical_status != "issued" or document.snapshot is None:
        raise IssuanceConflict("Idempotent issuance evidence is incomplete")
    return document


async def _lock_ready_document(
    session: AsyncSession,
    document_id: int,
    expected_version: int,
) -> CommercialDocument:
    dialect = session.get_bind().dialect.name
    if dialect == "sqlite":
        result = await session.execute(
            update(CommercialDocument)
            .where(
                CommercialDocument.id == document_id,
                CommercialDocument.technical_status == "ready",
                CommercialDocument.lock_version == expected_version,
            )
            .values(lock_version=CommercialDocument.lock_version)
            .returning(CommercialDocument.id)
        )
        if result.scalar_one_or_none() is None:
            raise IssuanceConflict("The commercial document was issued or changed concurrently")
        return await _load_document(session, document_id)

    document = await _load_document(session, document_id, lock=True)
    if document.technical_status != "ready" or document.lock_version != expected_version:
        raise IssuanceConflict("The commercial document was issued or changed concurrently")
    return document


def _tax_decision_metadata(document: CommercialDocument) -> dict:
    """The tax decision as the snapshot carries it, plus the rendered exemption.

    The E-invoice renderers read the exemption from ``tax_exemption_code`` and
    ``tax_exemption_reason``, so the legal reason a tax decision carries is
    mapped onto them instead of being lost on the way into the XML.
    """

    decision = dict(document.tax_decision or {})
    return {
        "tax_decision": decision,
        "tax_exemption_code": decision.get("legal_reason_code"),
        "tax_exemption_reason": decision.get("legal_reason_text"),
    }


def _einvoice_metadata(
    policy: EInvoicePolicy | None,
    required: bool,
    standard: str,
    syntax: str,
    profile_name: str,
) -> dict:
    """The E-invoice policy as the snapshot carries it, pinned for the renderers."""

    return {
        "required": required,
        "standard": standard,
        "syntax": syntax,
        "profile": profile_name,
        "en16931_version": policy.en16931_version if policy is not None else None,
        "cius_name": policy.cius_name if policy is not None else None,
        "cius_version": policy.cius_version if policy is not None else None,
    }


async def _snapshot_payload(
    session: AsyncSession,
    document: CommercialDocument,
    number: str,
    configuration_id: int,
) -> IssuedDocumentSnapshot:
    profile = await session.scalar(
        select(BusinessProfile)
        .where(BusinessProfile.id == document.business_profile_id)
        .options(
            selectinload(BusinessProfile.addresses),
            selectinload(BusinessProfile.tax_identifiers),
            selectinload(BusinessProfile.bank_accounts),
        )
    )
    if profile is None:
        raise ResourceNotFoundError(f"Business profile {document.business_profile_id} was not found")
    buyer = (
        await session.scalar(
            select(Customer)
            .where(Customer.id == document.customer_id)
            .options(
                selectinload(Customer.addresses),
                selectinload(Customer.contacts),
                selectinload(Customer.tax_identifiers),
                selectinload(Customer.accounts).selectinload(CustomerAccount.document_preference),
            )
        )
        if document.customer_id is not None
        else None
    )
    configuration = await session.scalar(
        select(DocumentConfiguration)
        .where(DocumentConfiguration.id == configuration_id)
        .options(
            selectinload(DocumentConfiguration.text_blocks),
            selectinload(DocumentConfiguration.basic_policy),
            selectinload(DocumentConfiguration.payment_policy),
            selectinload(DocumentConfiguration.einvoice_policy),
        )
    )
    if configuration is None:
        raise ResourceNotFoundError(f"Document configuration {configuration_id} was not found")
    assert document.issue_date is not None

    seller_address = next(
        (item for item in profile.addresses if item.is_default),
        next((item for item in profile.addresses if item.kind == "registered"), None),
    )
    seller_vat = next(
        (item.value for item in profile.tax_identifiers if item.kind == "vat" and item.is_primary),
        next((item.value for item in profile.tax_identifiers if item.kind == "vat"), None),
    )
    seller_tax = next(
        (item.value for item in profile.tax_identifiers if item.kind != "vat" and item.is_primary),
        next((item.value for item in profile.tax_identifiers if item.kind != "vat"), None),
    )
    customer_address = None
    customer_contact = None
    customer_vat = None
    customer_tax = None
    customer_account = None
    preference = None
    if buyer is not None:
        customer_address = next(
            (item for item in buyer.addresses if item.is_default),
            next((item for item in buyer.addresses if item.kind == "billing"), None),
        )
        customer_contact = next(
            (item for item in buyer.contacts if item.include_on_documents and item.is_primary),
            next((item for item in buyer.contacts if item.include_on_documents), None),
        )
        customer_vat = next(
            (item.value for item in buyer.tax_identifiers if item.kind == "vat"),
            None,
        )
        customer_tax = next(
            (item.value for item in buyer.tax_identifiers if item.kind != "vat"),
            None,
        )
        customer_account = next(
            (
                item
                for item in buyer.accounts
                if item.business_profile_id == document.business_profile_id and item.is_active
            ),
            None,
        )
        preference = customer_account.document_preference if customer_account is not None else None

    einvoice_policy = configuration.einvoice_policy
    customer_requirement = preference.einvoice_requirement if preference is not None else "inherit"
    einvoice_required = bool(
        buyer is not None
        and einvoice_policy is not None
        and (
            customer_requirement == "required"
            or (customer_requirement == "inherit" and einvoice_policy.requirement == "rule_required")
        )
    )
    seller_endpoint = einvoice_policy.seller_identifier if einvoice_policy is not None else None
    seller_endpoint_scheme = einvoice_policy.seller_identifier_scheme if einvoice_policy is not None else None
    if seller_endpoint and seller_endpoint_scheme and seller_endpoint.startswith(f"{seller_endpoint_scheme}:"):
        seller_endpoint = seller_endpoint.split(":", 1)[1]
    policy_requirements = dict(einvoice_policy.recipient_requirements or {}) if einvoice_policy is not None else {}
    buyer_endpoint = preference.endpoint_id if preference is not None else None
    buyer_endpoint_scheme = preference.endpoint_scheme if preference is not None else None
    if not buyer_endpoint and customer_contact is not None and customer_contact.email:
        buyer_endpoint = customer_contact.email
        buyer_endpoint_scheme = "EM"
    buyer_reference = None
    if preference is not None:
        buyer_reference = preference.buyer_reference or preference.leitweg_id
    buyer_reference = buyer_reference or (document.content_options or {}).get("buyer_reference")

    bank_account_id = None
    if einvoice_policy is not None and einvoice_policy.bank_account_id is not None:
        bank_account_id = einvoice_policy.bank_account_id
    elif configuration.payment_policy is not None:
        bank_account_id = configuration.payment_policy.bank_account_id
    bank_account = next(
        (item for item in profile.bank_accounts if item.id == bank_account_id),
        next((item for item in profile.bank_accounts if item.is_default), None),
    )
    payment_method = einvoice_policy.default_payment_method if einvoice_policy is not None else None
    payment_means_code = {
        "bank_transfer": "58",
        "credit_transfer": "58",
        "sepa_transfer": "58",
        "direct_debit": "59",
        "card": "48",
        "cash": "10",
    }.get(str(payment_method or "").lower(), "58" if bank_account and bank_account.iban else "30")
    payment_terms = next(
        (item.body for item in configuration.text_blocks if item.purpose == "payment_terms"),
        None,
    )
    if payment_terms:
        payment_terms = payment_terms.replace("{DOCUMENT_NUMBER}", number)
        payment_terms = payment_terms.replace("{DUE_DATE}", document.due_date.isoformat() if document.due_date else "")

    references: list[dict] = []
    if preference is not None and preference.purchase_order_reference:
        references.append({"kind": "order", "identifier": preference.purchase_order_reference})
    for relation in document.incoming_relations:
        relation_number = (relation.relation_data or {}).get("document_number")
        if relation_number:
            references.append(
                {
                    "kind": relation.relation_type,
                    "identifier": str(relation_number),
                }
            )

    standard = "xrechnung"
    syntax = einvoice_policy.syntax if einvoice_policy is not None else "ubl_2_1"
    profile_name = "xrechnung"
    if str(syntax).lower() in {"cii_d22b", "cii-d22b", "zugferd"}:
        standard = "zugferd"
        profile_name = str(einvoice_policy.zugferd_profile or "EN16931").lower()
    return IssuedDocumentSnapshot(
        document_type=document.document_type,
        number=number,
        issue_date=document.issue_date,
        service_date=document.service_date,
        due_date=document.due_date,
        language=document.language,
        currency=document.currency,
        seller={
            "id": profile.id,
            "name": profile.legal_name,
            "country_code": profile.country_code,
            "address": (
                {
                    "line1": seller_address.street,
                    "line2": seller_address.street_2 or seller_address.additional,
                    "postal_code": seller_address.postal_code,
                    "city": seller_address.city,
                    "country_code": seller_address.country_code,
                }
                if seller_address is not None
                else {}
            ),
            "vat_id": seller_vat,
            "tax_id": seller_tax,
            "electronic_address": seller_endpoint,
            "electronic_address_scheme": seller_endpoint_scheme,
            "contact": {
                "name": policy_requirements.get("seller_contact_name"),
                "email": policy_requirements.get("seller_contact_email"),
                "phone": policy_requirements.get("seller_contact_phone"),
            },
            "addresses": [
                {
                    "kind": item.kind,
                    "street": item.street,
                    "postal_code": item.postal_code,
                    "city": item.city,
                    "country_code": item.country_code,
                }
                for item in profile.addresses
            ],
            "tax_identifiers": [
                {"kind": item.kind, "value": item.value, "country_code": item.country_code}
                for item in profile.tax_identifiers
            ],
        },
        buyer={
            "id": buyer.id if buyer is not None else None,
            "name": buyer.display_name if buyer is not None else "",
            "address": (
                {
                    "line1": customer_address.street,
                    "line2": customer_address.street_2 or customer_address.additional,
                    "postal_code": customer_address.postal_code,
                    "city": customer_address.city,
                    "country_code": customer_address.country_code,
                }
                if customer_address is not None
                else {}
            ),
            "contact": (
                {
                    "name": " ".join(
                        part for part in (customer_contact.first_name, customer_contact.last_name) if part
                    ),
                    "email": customer_contact.email,
                    "phone": customer_contact.phone,
                }
                if customer_contact is not None
                else {}
            ),
            "vat_id": customer_vat,
            "tax_id": customer_tax,
            "registration_id": customer_account.number if customer_account is not None else None,
            "electronic_address": buyer_endpoint,
            "electronic_address_scheme": buyer_endpoint_scheme,
            "buyer_reference": buyer_reference,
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
                product_identifier=line.product_identifier,
                metadata=dict(line.source_data or {}),
            )
            for line in document.lines
        ),
        totals={
            "line_net": document.subtotal_amount,
            "tax": document.tax_amount,
            "payable": document.total_amount,
            "open": document.open_amount,
        },
        payment={
            "due_date": document.due_date,
            "term_days": (
                configuration.payment_policy.payment_term_days if configuration.payment_policy is not None else None
            ),
            "means_code": payment_means_code,
            "terms": payment_terms,
            "iban": bank_account.iban if bank_account is not None else None,
            "bic": bank_account.bic if bank_account is not None else None,
            "account_name": bank_account.account_holder if bank_account is not None else None,
        },
        references=tuple(references),
        text_blocks=tuple(
            {
                "purpose": block.purpose,
                "body": block.body,
                "position": block.position,
            }
            for block in configuration.text_blocks
        ),
        metadata={
            "subject": (
                configuration.basic_policy.subject.replace("{DOCUMENT_NUMBER}", number)
                if configuration.basic_policy is not None
                else None
            ),
            **_tax_decision_metadata(document),
            "einvoice": _einvoice_metadata(einvoice_policy, einvoice_required, standard, syntax, profile_name),
        },
    )


async def issue_document(
    session: AsyncSession,
    document_id: int,
    expected_version: int,
    actor_id: int | None,
    idempotency_key: str,
    correlation_id: str,
) -> CommercialDocument:
    if not idempotency_key.strip():
        raise ValueError("An idempotency key is required")
    if not correlation_id.strip():
        raise ValueError("A correlation ID is required")

    existing = await _existing_reservation(session, idempotency_key)
    if existing is not None and existing.document_id != document_id:
        raise IssuanceConflict("The idempotency key belongs to a different document")
    if existing is not None and existing.status == "consumed":
        return await _reload_issued_document(session, document_id)

    context = await _prepare_issuance(session, document_id, expected_version)
    if existing is not None:
        _assert_reservation_binding(
            existing,
            document_id=document_id,
            intent_sha256=context.intent_sha256,
        )
        await session.rollback()
        await _wait_for_issue_replay(session, existing.id)
        return await _reload_issued_document(session, document_id)

    await session.rollback()
    reservation, created = await _reserve_issue_evidence(
        session,
        document_id=document_id,
        effective_date=context.issue_date,
        idempotency_key=idempotency_key.strip(),
        intent_sha256=context.intent_sha256,
    )
    if not created:
        await _wait_for_issue_replay(session, reservation.id)
        return await _reload_issued_document(session, document_id)

    sessions = _evidence_sessions(session)
    async with sessions() as evidence_session:
        await append_audit(
            evidence_session,
            action="render_start",
            object_type="commercial_document",
            object_id=document_id,
            actor_id=actor_id,
            reason=None,
            before=None,
            after={
                "number_reservation_id": reservation.id,
                "idempotency_key": idempotency_key.strip(),
            },
            correlation_id=correlation_id.strip(),
        )
        await evidence_session.commit()

    try:
        document = await _lock_ready_document(session, document_id, expected_version)
        if _document_intent_sha256(document) != context.intent_sha256:
            raise IssuanceConflict("Document content changed after number reservation")
        snapshot = await _snapshot_payload(
            session,
            document,
            reservation.number,
            context.configuration_id,
        )
        artifact = await generate_required_artifact(session, document, snapshot)
        if artifact is not None:
            if artifact.sha256 != sha256(artifact.content).hexdigest():
                raise EInvoiceValidationFailed("Generated artifact hash does not match its content")
            if artifact.validation_status != "valid":
                raise EInvoiceValidationFailed("Generated electronic invoice is invalid")

        document.number = reservation.number
        document.technical_status = "issued"
        document.lock_version += 1
        evidence = await attach_issued_snapshot(
            session,
            document,
            snapshot,
            configuration_id=context.configuration_id,
            configuration_version=context.configuration_version,
            tax_rule_version=context.tax_rule_version,
            einvoice_rule_versions=context.einvoice_rule_versions,
            actor_id=actor_id,
        )
        stored_einvoice = None
        if artifact is not None:
            stored_einvoice = await store_artifact(
                session,
                document,
                artifact.content,
                artifact.report,
                artifact.rule_versions,
                snapshot_sha256=evidence.sha256,
            )
        await session.flush()
        await render_issued_pdf(
            session,
            document,
            evidence,
            snapshot,
            actor_id=actor_id,
            idempotency_key=idempotency_key.strip(),
            correlation_id=correlation_id.strip(),
            einvoice_artifact=stored_einvoice,
        )
        await append_audit(
            session,
            action="issue",
            object_type="commercial_document",
            object_id=document.id,
            actor_id=actor_id,
            reason="Document approved and issued",
            before={"technical_status": "ready", "lock_version": expected_version},
            after={
                "technical_status": "issued",
                "number": reservation.number,
                "snapshot_sha256": evidence.sha256,
            },
            correlation_id=correlation_id.strip(),
        )
        await session.flush()
        await session.commit()
    except Exception as exc:
        await session.rollback()
        failure_code = getattr(exc, "failure_code", "issuance_failed")
        await _mark_reservation(
            session,
            reservation.id,
            "voided",
            failure_code=str(failure_code),
            failure_detail=str(exc),
        )
        failure_sessions = _evidence_sessions(session)
        async with failure_sessions() as evidence_session:
            await append_audit(
                evidence_session,
                action="render_failure",
                object_type="commercial_document",
                object_id=document_id,
                actor_id=actor_id,
                reason=None,
                before=None,
                after={"code": str(failure_code), "message": str(exc)[:1000]},
                correlation_id=correlation_id.strip(),
            )
            await evidence_session.commit()
        raise

    await _mark_reservation(session, reservation.id, "consumed")
    return await _reload_issued_document(session, document_id)


__all__ = [
    "DocumentFinding",
    "DocumentValidationFailed",
    "EInvoiceValidationFailed",
    "GeneratedArtifact",
    "InvalidDocumentTransition",
    "IssuanceConflict",
    "TECHNICAL_TRANSITIONS",
    "cancel_document",
    "correct_document",
    "create_draft",
    "create_successor",
    "generate_required_artifact",
    "issue_document",
    "mark_ready",
    "transition_document",
    "update_draft",
    "validate_document",
    "validate_draft",
]
