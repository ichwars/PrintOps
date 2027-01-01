"""Render and officially validate an E-invoice from a frozen document snapshot."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

from backend.app.schemas.commercial_document import IssuedDocumentSnapshot
from backend.app.schemas.einvoice import CanonicalInvoice
from backend.app.services.einvoice.canonical import from_snapshot, validate_math
from backend.app.services.einvoice.validator import EInvoiceValidationReport, validate_xml
from backend.app.services.einvoice.xrechnung import render_xrechnung
from backend.app.services.einvoice.zugferd import render_zugferd
from backend.app.services.order_errors import ResourceInUseError

ZugferdProfile = Literal["en16931", "xrechnung"]

_XRECHNUNG_UBL_SYNTAXES = frozenset({"ubl", "ubl_2_1", "ubl-2.1"})
_XRECHNUNG_CII_SYNTAXES = frozenset({"cii", "cii_d16b", "cii-d16b"})


class EInvoiceValidationFailed(ResourceInUseError):
    failure_code = "einvoice_invalid"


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


def _render_xml(
    invoice: CanonicalInvoice,
    *,
    standard: str,
    syntax: str,
    profile: str,
) -> tuple[bytes, str, str, str]:
    """Return the XML, the artifact kind, the normalized syntax and the effective profile."""
    if standard == "xrechnung":
        if syntax in _XRECHNUNG_UBL_SYNTAXES:
            normalized_syntax = "ubl-2.1"
            xml = render_xrechnung(invoice, "ubl")
        elif syntax in _XRECHNUNG_CII_SYNTAXES:
            normalized_syntax = "cii-d16b"
            xml = render_xrechnung(invoice, "cii")
        else:
            raise ValueError(f"Unsupported XRechnung syntax {syntax!r}")
        return xml, "xrechnung_xml", normalized_syntax, "xrechnung"
    if standard == "zugferd":
        if profile == "xrechnung":
            zugferd_profile: ZugferdProfile = "xrechnung"
        elif profile == "en16931":
            zugferd_profile = "en16931"
        else:
            raise ValueError(f"Unsupported ZUGFeRD profile {profile!r}")
        return render_zugferd(invoice, zugferd_profile), "zugferd_xml", "cii-d22b", zugferd_profile
    raise ValueError(f"Unsupported E-invoice standard {standard!r}")


def render_e_invoice(
    snapshot: IssuedDocumentSnapshot,
    *,
    standard: str,
    syntax: str,
    profile: str,
) -> GeneratedArtifact:
    """Render one officially validated E-invoice artifact for the given choice."""
    normalized_standard = standard.strip().lower()
    normalized_syntax = syntax.strip().lower()
    normalized_profile = profile.strip().lower()
    try:
        invoice = from_snapshot(snapshot)
        math_findings = validate_math(invoice)
        if math_findings:
            details = ", ".join(f"{item.code} ({item.path})" for item in math_findings)
            raise EInvoiceValidationFailed(f"E-invoice totals are inconsistent: {details}")
        xml, kind, validated_syntax, validated_profile = _render_xml(
            invoice,
            standard=normalized_standard,
            syntax=normalized_syntax,
            profile=normalized_profile,
        )
    except EInvoiceValidationFailed:
        raise
    except (TypeError, ValueError) as exc:
        raise EInvoiceValidationFailed(f"E-invoice source data is incomplete: {exc}") from exc

    report = validate_xml(
        xml,
        standard=normalized_standard,
        syntax=validated_syntax,
        profile=validated_profile,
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


__all__ = ["EInvoiceValidationFailed", "GeneratedArtifact", "render_e_invoice"]
