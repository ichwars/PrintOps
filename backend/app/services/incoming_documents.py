"""Import incoming e-invoices: preserve the original, validate it, record what it says.

The import never creates a locally issued document and never rewrites the file
that arrived. An invalid invoice is refused with the reasons the pinned rule
bundles reported and leaves no row behind.
"""

from __future__ import annotations

import io
import os
import tempfile
import zlib
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path
from typing import TypedDict, cast

import lxml.etree as etree
import pikepdf
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.paths import resolve_data_dir
from backend.app.models.incoming_document import IncomingDocument
from backend.app.services.document_audit import append_audit
from backend.app.services.einvoice.validator import (
    MAX_XML_BYTES,
    EInvoiceValidationReport,
    validate_xml,
)

MAX_INCOMING_BYTES = MAX_XML_BYTES
"""Upper bound for the invoice XML, shared with the XML validator."""

MAX_CONTAINER_BYTES = 25 * 1024 * 1024
"""Upper bound for the uploaded file, because a PDF also carries its pages."""

UBL_INVOICE_NS = "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
UBL_CREDIT_NOTE_NS = "urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2"
CII_NS = "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"

BOM = b"\xef\xbb\xbf"
PREFERRED_ATTACHMENT_NAMES = (
    "factur-x.xml",
    "zugferd-invoice.xml",
    "zugferd-invoice.XML",
    "ZUGFeRD-invoice.xml",
    "xrechnung.xml",
)

UBL_NAMESPACES = {
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
}
CII_NAMESPACES = {
    "rsm": CII_NS,
    "ram": "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100",
    "udt": "urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100",
}


class IncomingDocumentError(RuntimeError):
    """Stable failure raised before an incoming document may be stored."""

    def __init__(self, code: str, message: str | None = None):
        self.code = code
        super().__init__(message or code)


class IncomingDocumentInvalid(IncomingDocumentError):
    """The invoice parsed but did not pass the pinned rules."""

    def __init__(self, report: EInvoiceValidationReport):
        self.report = report
        detail = report.processing_error or ", ".join(
            sorted({f"{item.rule_id} ({item.field_path})" for item in report.blockers[:10]})
        )
        super().__init__("INCOMING_DOCUMENT_INVALID", f"The incoming invoice is invalid: {detail}")


@dataclass(frozen=True, slots=True)
class ExtractedInvoice:
    """What an incoming file says, together with its validation report."""

    xml: bytes
    source_kind: str
    standard: str
    syntax: str
    profile: str
    report: EInvoiceValidationReport
    document_type_code: str | None
    document_number: str | None
    issue_date: date | None
    due_date: date | None
    delivery_date: date | None
    currency: str | None
    seller_name: str | None
    seller_vat_id: str | None
    buyer_name: str | None
    buyer_vat_id: str | None
    buyer_reference: str | None
    order_reference: str | None
    line_net: Decimal | None
    tax_total: Decimal | None
    grand_total: Decimal | None
    payable_amount: Decimal | None
    payload: dict


class _HeaderFields(TypedDict):
    """Header values both syntaxes have to provide for a stored import."""

    document_type_code: str | None
    document_number: str | None
    issue_date: date | None
    due_date: date | None
    delivery_date: date | None
    currency: str | None
    seller_name: str | None
    seller_vat_id: str | None
    buyer_name: str | None
    buyer_vat_id: str | None
    buyer_reference: str | None
    order_reference: str | None
    line_net: Decimal | None
    tax_total: Decimal | None
    grand_total: Decimal | None
    payable_amount: Decimal | None
    payload: dict


@dataclass(frozen=True, slots=True)
class _Envelope:
    standard: str
    syntax: str
    profile: str


def _parser() -> etree.XMLParser:
    return etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        huge_tree=False,
        recover=False,
    )


def _without_bom(content: bytes) -> bytes:
    return content[len(BOM) :] if content.startswith(BOM) else content


def _parse(xml: bytes) -> etree._Element:
    if len(xml) > MAX_INCOMING_BYTES:
        raise IncomingDocumentError(
            "INCOMING_DOCUMENT_TOO_LARGE",
            f"The incoming document exceeds the {MAX_INCOMING_BYTES}-byte limit",
        )
    if b"<!doctype" in xml.lower():
        raise IncomingDocumentError(
            "INCOMING_DOCUMENT_MALFORMED",
            "Document type declarations are not permitted in an incoming invoice",
        )
    try:
        return etree.fromstring(_without_bom(xml), parser=_parser())
    except (etree.XMLSyntaxError, ValueError) as exc:
        raise IncomingDocumentError("INCOMING_DOCUMENT_MALFORMED", f"The XML cannot be read: {exc}") from exc


def supported_invoice_root(xml: bytes) -> bool:
    """Whether these bytes parse as a UBL or CII invoice document."""
    try:
        root = _parse(xml)
    except IncomingDocumentError:
        return False
    namespace = etree.QName(root).namespace
    return namespace in {UBL_INVOICE_NS, UBL_CREDIT_NOTE_NS, CII_NS}


def _decoded_attachment(stream: pikepdf.Stream, limit: int) -> bytes:
    """Decompress an attachment stream with a hard ceiling on the result.

    ``pikepdf``'s ``read_bytes`` materialises the whole decoded stream first, so
    a small PDF could force an arbitrary allocation. Only FlateDecode is
    accepted, and decompression stops as soon as the ceiling is crossed.
    """
    try:
        filters = stream["/Filter"]
    except KeyError:
        return _bounded(bytes(stream.read_raw_bytes()), limit)
    names = [str(item) for item in filters] if isinstance(filters, pikepdf.Array) else [str(filters)]
    if names != ["/FlateDecode"]:
        raise IncomingDocumentError(
            "INCOMING_DOCUMENT_UNREADABLE",
            "The embedded invoice XML uses an unsupported compression",
        )
    decompressor = zlib.decompressobj()
    try:
        data = decompressor.decompress(bytes(stream.read_raw_bytes()), limit + 1)
    except zlib.error as exc:
        raise IncomingDocumentError(
            "INCOMING_DOCUMENT_UNREADABLE",
            f"The embedded invoice XML cannot be decompressed: {type(exc).__name__}",
        ) from exc
    return _bounded(data, limit)


def _bounded(data: bytes, limit: int) -> bytes:
    if len(data) > limit:
        raise IncomingDocumentError(
            "INCOMING_DOCUMENT_TOO_LARGE",
            f"The embedded invoice XML exceeds the {limit}-byte limit",
        )
    return data


def _attachment_candidates(content: bytes) -> list[tuple[str, bytes]]:
    try:
        with pikepdf.open(io.BytesIO(content)) as pdf:
            try:
                entries = pdf.Root["/Names"]["/EmbeddedFiles"]["/Names"]
            except KeyError:
                raise IncomingDocumentError(
                    "INCOMING_DOCUMENT_ATTACHMENT_MISSING",
                    "The PDF carries no embedded invoice XML",
                ) from None
            candidates: list[tuple[str, bytes]] = []
            for index in range(0, len(entries) - 1, 2):
                name = str(entries[index])
                if not name.lower().endswith(".xml"):
                    continue
                stream = cast(pikepdf.Stream, entries[index + 1]["/EF"]["/F"])
                candidates.append((name, _decoded_attachment(stream, MAX_INCOMING_BYTES)))
            return candidates
    except IncomingDocumentError:
        raise
    except pikepdf.PasswordError as exc:
        raise IncomingDocumentError(
            "INCOMING_DOCUMENT_UNREADABLE",
            "The PDF is encrypted and cannot be read",
        ) from exc
    except Exception as exc:
        raise IncomingDocumentError(
            "INCOMING_DOCUMENT_UNREADABLE",
            f"The PDF cannot be read: {type(exc).__name__}",
        ) from exc


def _embedded_xml(content: bytes) -> bytes:
    """Return the invoice XML attached to a ZUGFeRD or Factur-X PDF."""
    candidates = _attachment_candidates(content)
    if not candidates:
        raise IncomingDocumentError(
            "INCOMING_DOCUMENT_ATTACHMENT_MISSING",
            "The PDF carries no embedded invoice XML",
        )
    # A PDF may carry further XML files; the invoice is the declared one or the
    # first candidate that actually reads as an invoice.
    ordered = sorted(candidates, key=lambda item: item[0] not in PREFERRED_ATTACHMENT_NAMES)
    for _, data in ordered:
        if supported_invoice_root(data):
            return data
    raise IncomingDocumentError(
        "INCOMING_DOCUMENT_FORMAT_UNSUPPORTED",
        "The PDF carries no attachment that reads as an invoice",
    )


def extract_xml(content: bytes) -> tuple[bytes, str]:
    """Return the invoice XML and how the incoming file carried it."""
    if not content:
        raise IncomingDocumentError("INCOMING_DOCUMENT_EMPTY", "The uploaded file is empty")
    if len(content) > MAX_CONTAINER_BYTES:
        raise IncomingDocumentError(
            "INCOMING_DOCUMENT_TOO_LARGE",
            f"The incoming document exceeds the {MAX_CONTAINER_BYTES}-byte limit",
        )
    stripped = _without_bom(content).lstrip()
    if stripped.startswith(b"%PDF"):
        return _embedded_xml(content), "zugferd_pdf"
    if stripped.startswith(b"<"):
        return content, "xml"
    raise IncomingDocumentError(
        "INCOMING_DOCUMENT_FORMAT_UNSUPPORTED",
        "Only XML e-invoices and PDFs with an embedded invoice XML are supported",
    )


def _text(node: etree._Element, path: str, namespaces: dict[str, str]) -> str | None:
    found = node.find(path, namespaces=namespaces)
    if found is None or found.text is None:
        return None
    value = found.text.strip()
    return value or None


def _amount(node: etree._Element, path: str, namespaces: dict[str, str]) -> Decimal | None:
    value = _text(node, path, namespaces)
    if value is None:
        return None
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def _date_value(raw: str | None) -> date | None:
    if not raw:
        return None
    if len(raw) == 8 and raw.isdigit():
        return date(int(raw[0:4]), int(raw[4:6]), int(raw[6:8]))
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _iso_date(node: etree._Element, path: str, namespaces: dict[str, str]) -> date | None:
    return _date_value(_text(node, path, namespaces))


def _ubl_envelope(root: etree._Element) -> _Envelope:
    customization = (root.findtext("{*}CustomizationID") or "").lower()
    if "xrechnung" in customization:
        return _Envelope("xrechnung", "ubl-2.1", "xrechnung")
    raise IncomingDocumentError(
        "INCOMING_DOCUMENT_SCHEME_UNSUPPORTED",
        "This UBL document does not declare XRechnung",
    )


def _cii_envelope(root: etree._Element) -> _Envelope:
    guideline = (root.findtext(".//{*}GuidelineSpecifiedDocumentContextParameter/{*}ID") or "").lower()
    if "xrechnung" in guideline:
        return _Envelope("xrechnung", "cii-d16b", "xrechnung")
    if "factur-x" in guideline or "zugferd" in guideline or "en16931" in guideline:
        if "en16931" in guideline and "extended" not in guideline and ":basic" not in guideline:
            return _Envelope("zugferd", "cii-d22b", "en16931")
        raise IncomingDocumentError(
            "INCOMING_DOCUMENT_PROFILE_UNSUPPORTED",
            "Only the ZUGFeRD EN 16931 profile is supported",
        )
    raise IncomingDocumentError(
        "INCOMING_DOCUMENT_SCHEME_UNSUPPORTED",
        "This CII document declares no supported guideline",
    )


def _ubl_vat_id(root: etree._Element, party_path: str) -> str | None:
    """Return the party's VAT registration, ignoring fiscal registrations.

    lxml's element path cannot express a predicate over a nested path, so the
    registrations are selected by their tax scheme here instead of by position.
    """
    for registration in root.findall(f"{party_path}/cac:PartyTaxScheme", namespaces=UBL_NAMESPACES):
        if _text(registration, "cac:TaxScheme/cbc:ID", UBL_NAMESPACES) == "VAT":
            return _text(registration, "cbc:CompanyID", UBL_NAMESPACES)
    return None


def _cii_vat_id(root: etree._Element, party_path: str) -> str | None:
    """Return the CII ``VA`` registration of a trade party."""
    for registration in root.findall(f"{party_path}/ram:SpecifiedTaxRegistration", namespaces=CII_NAMESPACES):
        identifier = registration.find("ram:ID", namespaces=CII_NAMESPACES)
        if identifier is not None and identifier.get("schemeID") == "VA":
            return (identifier.text or "").strip() or None
    return None


def _ubl_fields(root: etree._Element) -> _HeaderFields:
    ns = UBL_NAMESPACES
    supplier = ".//cac:AccountingSupplierParty/cac:Party"
    buyer = ".//cac:AccountingCustomerParty/cac:Party"
    return {
        "document_type_code": _text(root, "cbc:InvoiceTypeCode", ns) or _text(root, "cbc:CreditNoteTypeCode", ns),
        "document_number": _text(root, "cbc:ID", ns),
        "issue_date": _iso_date(root, "cbc:IssueDate", ns),
        "due_date": _iso_date(root, "cbc:DueDate", ns),
        "delivery_date": _iso_date(root, ".//cac:Delivery/cbc:ActualDeliveryDate", ns),
        "currency": _text(root, "cbc:DocumentCurrencyCode", ns),
        "seller_name": _text(root, f"{supplier}/cac:PartyLegalEntity/cbc:RegistrationName", ns)
        or _text(root, f"{supplier}/cac:PartyName/cbc:Name", ns),
        "seller_vat_id": _ubl_vat_id(root, supplier),
        "buyer_name": _text(root, f"{buyer}/cac:PartyLegalEntity/cbc:RegistrationName", ns)
        or _text(root, f"{buyer}/cac:PartyName/cbc:Name", ns),
        "buyer_vat_id": _ubl_vat_id(root, buyer),
        "buyer_reference": _text(root, "cbc:BuyerReference", ns),
        "order_reference": _text(root, ".//cac:OrderReference/cbc:ID", ns),
        "line_net": _amount(root, ".//cac:LegalMonetaryTotal/cbc:LineExtensionAmount", ns),
        "tax_total": _amount(root, ".//cac:TaxTotal/cbc:TaxAmount", ns),
        "grand_total": _amount(root, ".//cac:LegalMonetaryTotal/cbc:TaxInclusiveAmount", ns),
        "payable_amount": _amount(root, ".//cac:LegalMonetaryTotal/cbc:PayableAmount", ns),
        "payload": {
            "lines": len(root.findall(".//cac:InvoiceLine", ns)) + len(root.findall(".//cac:CreditNoteLine", ns)),
            "tax_subtotals": [
                {
                    "category": _text(item, "cac:TaxCategory/cbc:ID", ns),
                    "rate": _text(item, "cac:TaxCategory/cbc:Percent", ns),
                    "basis": _text(item, "cbc:TaxableAmount", ns),
                    "amount": _text(item, "cbc:TaxAmount", ns),
                }
                for item in root.findall(".//cac:TaxTotal/cac:TaxSubtotal", ns)
            ],
        },
    }


def _cii_fields(root: etree._Element) -> _HeaderFields:
    ns = CII_NAMESPACES
    agreement = ".//ram:ApplicableHeaderTradeAgreement"
    seller = f"{agreement}/ram:SellerTradeParty"
    buyer = f"{agreement}/ram:BuyerTradeParty"
    settlement = ".//ram:ApplicableHeaderTradeSettlement"
    totals = f"{settlement}/ram:SpecifiedTradeSettlementHeaderMonetarySummation"
    date_string = "udt:DateTimeString"
    return {
        "document_type_code": _text(root, "rsm:ExchangedDocument/ram:TypeCode", ns),
        "document_number": _text(root, "rsm:ExchangedDocument/ram:ID", ns),
        "issue_date": _iso_date(root, f"rsm:ExchangedDocument/ram:IssueDateTime/{date_string}", ns),
        "due_date": _iso_date(
            root,
            f"{settlement}/ram:SpecifiedTradePaymentTerms/ram:DueDateDateTime/{date_string}",
            ns,
        ),
        "delivery_date": _iso_date(
            root,
            f".//ram:ActualDeliverySupplyChainEvent/ram:OccurrenceDateTime/{date_string}",
            ns,
        ),
        "currency": _text(root, f"{settlement}/ram:InvoiceCurrencyCode", ns),
        "seller_name": _text(root, f"{seller}/ram:Name", ns),
        "seller_vat_id": _cii_vat_id(root, seller),
        "buyer_name": _text(root, f"{buyer}/ram:Name", ns),
        "buyer_vat_id": _cii_vat_id(root, buyer),
        "buyer_reference": _text(root, f"{agreement}/ram:BuyerReference", ns),
        "order_reference": _text(root, f"{agreement}/ram:BuyerOrderReferencedDocument/ram:IssuerAssignedID", ns),
        "line_net": _amount(root, f"{totals}/ram:LineTotalAmount", ns),
        "tax_total": _amount(root, f"{totals}/ram:TaxTotalAmount", ns),
        "grand_total": _amount(root, f"{totals}/ram:GrandTotalAmount", ns),
        "payable_amount": _amount(root, f"{totals}/ram:DuePayableAmount", ns),
        "payload": {
            "lines": len(root.findall(".//ram:IncludedSupplyChainTradeLineItem", ns)),
            "tax_subtotals": [
                {
                    "category": _text(item, "ram:CategoryCode", ns),
                    "rate": _text(item, "ram:RateApplicablePercent", ns),
                    "basis": _text(item, "ram:BasisAmount", ns),
                    "amount": _text(item, "ram:CalculatedAmount", ns),
                }
                for item in root.findall(f"{settlement}/ram:ApplicableTradeTax", ns)
            ],
        },
    }


def read_incoming(content: bytes) -> ExtractedInvoice:
    """Detect the scheme, read the header fields and validate against the pinned rules."""
    xml, source_kind = extract_xml(content)
    root = _parse(xml)
    tag = etree.QName(root)
    if tag.namespace in {UBL_INVOICE_NS, UBL_CREDIT_NOTE_NS}:
        envelope = _ubl_envelope(root)
        fields = _ubl_fields(root)
    elif tag.namespace == CII_NS:
        envelope = _cii_envelope(root)
        fields = _cii_fields(root)
    else:
        raise IncomingDocumentError(
            "INCOMING_DOCUMENT_FORMAT_UNSUPPORTED",
            f"Unsupported invoice root element {tag.localname!r}",
        )
    # A byte order mark is transport noise: the rules are checked against the
    # document, while the bytes as delivered stay the preserved original.
    report = validate_xml(
        _without_bom(xml),
        standard=envelope.standard,
        syntax=envelope.syntax,
        profile=envelope.profile,
    )
    if not report.valid:
        raise IncomingDocumentInvalid(report)
    return ExtractedInvoice(
        xml=xml,
        source_kind=source_kind,
        standard=envelope.standard,
        syntax=envelope.syntax,
        profile=envelope.profile,
        report=report,
        **fields,
    )


def _storage_target(digest: str, suffix: str = "xml") -> tuple[Path, str]:
    relative = Path("incoming-documents") / f"{digest}.{suffix}"
    root = resolve_data_dir().resolve()
    target = (root / relative).resolve()
    if root != target and root not in target.parents:
        raise IncomingDocumentError("INCOMING_DOCUMENT_STORAGE_INVALID", "The storage path escaped DATA_DIR")
    return target, relative.as_posix()


def store_original(digest: str, content: bytes, *, suffix: str = "xml") -> str:
    """Write the preserved original once, addressed by its digest.

    A scan keeps its picture under the same scheme as an invoice keeps its XML,
    so both live next to each other in the data directory.
    """
    target, relative = _storage_target(digest, suffix)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=".incoming-",
            suffix=".tmp",
            dir=target.parent,
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(content)
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, target)
    except Exception:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise
    return relative


async def _find_by_digest(session: AsyncSession, digest: str) -> IncomingDocument | None:
    """Look up an import by the digest of its invoice XML."""
    return await session.scalar(select(IncomingDocument).where(IncomingDocument.sha256 == digest))


def _filename(name: str | None) -> str | None:
    if not name:
        return None
    cleaned = Path(name).name.strip()
    return cleaned[:255] or None


async def import_document(
    session: AsyncSession,
    *,
    content: bytes,
    filename: str | None,
    content_type: str,
    actor_id: int | None,
    correlation_id: str,
) -> tuple[IncomingDocument, bool]:
    """Store one incoming invoice; the flag tells whether it was imported now.

    The digest of the invoice XML is the identity: a file that arrives twice
    returns the first row instead of a duplicate, so a repeated import cannot
    pile up records. Two simultaneous imports of the same digest are settled by
    the unique constraint: the loser reads the winning row instead of failing.
    """
    invoice = read_incoming(content)
    digest = sha256(invoice.xml).hexdigest()
    existing = await _find_by_digest(session, digest)
    if existing is not None:
        return existing, False

    document = IncomingDocument(
        sha256=digest,
        source_kind=invoice.source_kind,
        original_filename=_filename(filename),
        content_type=(content_type or "application/xml")[:128],
        byte_size=len(invoice.xml),
        storage_path=store_original(digest, invoice.xml),
        standard=invoice.standard,
        syntax=invoice.syntax,
        profile=invoice.profile,
        document_type_code=invoice.document_type_code,
        document_number=invoice.document_number,
        issue_date=invoice.issue_date,
        due_date=invoice.due_date,
        delivery_date=invoice.delivery_date,
        currency=invoice.currency,
        seller_name=invoice.seller_name,
        seller_vat_id=invoice.seller_vat_id,
        buyer_name=invoice.buyer_name,
        buyer_vat_id=invoice.buyer_vat_id,
        buyer_reference=invoice.buyer_reference,
        order_reference=invoice.order_reference,
        line_net=invoice.line_net,
        tax_total=invoice.tax_total,
        grand_total=invoice.grand_total,
        payable_amount=invoice.payable_amount,
        validation_status="valid",
        validation_report={**invoice.report.to_dict(), "source": invoice.source_kind},
        rule_versions=dict(invoice.report.rule_versions),
        payload=invoice.payload,
        status="imported",
        imported_by_id=actor_id,
    )
    session.add(document)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        winner = await _find_by_digest(session, digest)
        if winner is None:
            raise IncomingDocumentError(
                "INCOMING_DOCUMENT_CONFLICT",
                "The incoming document could not be stored",
            ) from None
        return winner, False
    await append_audit(
        session,
        action="incoming_document_imported",
        object_type="incoming_document",
        object_id=document.id,
        actor_id=actor_id,
        reason="Incoming e-invoice imported and validated",
        before=None,
        after={
            "sha256": digest,
            "standard": invoice.standard,
            "syntax": invoice.syntax,
            "profile": invoice.profile,
            "document_number": invoice.document_number,
            "validation_status": "valid",
        },
        correlation_id=correlation_id,
    )
    await session.flush()
    await session.refresh(document)
    return document, True


def original_bytes(document: IncomingDocument) -> bytes:
    """Read the preserved original; it is never rewritten after import."""
    root = resolve_data_dir().resolve()
    target = (root / document.storage_path).resolve()
    if root != target and root not in target.parents:
        raise IncomingDocumentError("INCOMING_DOCUMENT_STORAGE_INVALID", "The storage path escaped DATA_DIR")
    try:
        content = target.read_bytes()
    except OSError as exc:
        raise IncomingDocumentError(
            "INCOMING_DOCUMENT_ORIGINAL_UNAVAILABLE",
            "The preserved original cannot be read",
        ) from exc
    if sha256(content).hexdigest() != document.sha256:
        raise IncomingDocumentError(
            "INCOMING_DOCUMENT_INTEGRITY_FAILED",
            "The preserved original no longer matches its digest",
        )
    return content


__all__ = [
    "MAX_CONTAINER_BYTES",
    "MAX_INCOMING_BYTES",
    "ExtractedInvoice",
    "IncomingDocumentError",
    "IncomingDocumentInvalid",
    "extract_xml",
    "import_document",
    "original_bytes",
    "read_incoming",
    "store_original",
    "supported_invoice_root",
]
