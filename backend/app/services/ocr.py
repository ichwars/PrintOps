"""Local text recognition for photographed receipts.

Tesseract runs on this machine: no page ever leaves the installation for a
recognition service. The module reads the picture, keeps the recognized lines
with their confidence, and proposes the four header fields an invoice carries.
Everything it returns is a proposal with the lines it was read from, so the
operator can check the guess against the scan before anything is recorded.

A missing Tesseract binary is a named failure (``OcrUnavailable``), not a crash:
the intake reports "text recognition is not installed" and keeps the picture.
"""

from __future__ import annotations

import io
import os
import re
import shutil
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Final

from PIL import Image, ImageOps

try:
    import pytesseract
except ImportError:
    pytesseract = None

DEFAULT_LANGUAGE: Final = "deu+eng"
"""German receipts first, English terms as the fallback spelling."""

LANGUAGE_ENV: Final = "PRINTOPS_TESSERACT_LANGUAGE"
COMMAND_ENV: Final = "PRINTOPS_TESSERACT_CMD"

MAX_TEXT_CHARS: Final = 60_000
EXCERPT_LINES: Final = 14
MIN_CONFIDENCE: Final = 0.05
MAX_CONFIDENCE: Final = 0.99

FIELD_KEYS: Final = ("supplier", "date", "amount", "invoice_number")

_LABELS: Final[dict[str, tuple[str, ...]]] = {
    "invoice_number": (
        "rechnungsnummer",
        "rechnungs-nr",
        "rechnungsnr",
        "rechnung nr",
        "belegnummer",
        "beleg-nr",
        "belegnr",
        "invoice number",
        "invoice no",
        "invoice nr",
        "invoice #",
        "document number",
    ),
    "date": ("rechnungsdatum", "belegdatum", "invoice date", "date"),
    "amount": (
        "gesamtbetrag",
        "rechnungsbetrag",
        "bruttobetrag",
        "endbetrag",
        "zahlbetrag",
        "zu zahlen",
        "summe",
        "gesamt",
        "amount due",
        "total amount",
        "total",
        "amount",
    ),
}

# Longest label first, so "rechnungsnummer" wins over "rechnung nr".
_SORTED_LABELS: Final[dict[str, tuple[str, ...]]] = {
    key: tuple(sorted(labels, key=len, reverse=True)) for key, labels in _LABELS.items()
}

_COMPANY_FORMS: Final = (
    "gmbh",
    "mbh",
    "ag",
    "kg",
    "ug",
    "ohg",
    "gbr",
    "e.k.",
    "e.k",
    "gmbh & co",
    "co. kg",
    "ltd",
    "limited",
    "inc",
    "llc",
    "corp",
    "s.a.",
    "b.v.",
    "s.r.l.",
    "sarl",
    "sas",
    "spa",
    "oy",
    "ab",
)

_SUPPLIER_NOISE: Final = (
    "rechnung",
    "invoice",
    "datum",
    "date",
    "betrag",
    "amount",
    "total",
    "summe",
    "telefon",
    "telefax",
    "phone",
    "fax",
    "e-mail",
    "email",
    "www.",
    "http",
    "iban",
    "bic",
    "ust-id",
    "ust.-id",
    "vat",
    "steuernummer",
    "seite",
    "page",
    "kundennummer",
    "customer",
    "bestellnummer",
    "auftrag",
    "order",
)

# German dotted dates come first: a receipt printed here writes 03.04.2026.
_DATE_DOTTED: Final = re.compile(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})(?!\d)")
_DATE_ISO: Final = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_DATE_SLASH: Final = re.compile(r"(?<!\d)(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?!\d)")

_AMOUNT_DE: Final = re.compile(r"(?<![\d.,])(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{1,2}))?(?![\d.,])")
_AMOUNT_EN: Final = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?(?![\d.,])")
_CURRENCY: Final = re.compile(r"(?:€|\$|eur|usd|chf|gbp)", re.IGNORECASE)

_INVOICE_TOKEN: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/+-]{1,40}")
_LEADING_SEPARATOR: Final = re.compile(r"^[\s:.,;•·\-–—|]+")

_MIN_YEAR: Final = 1990
_MAX_YEAR: Final = 2100


class OcrUnavailable(RuntimeError):
    """Text recognition cannot run on this installation."""

    code = "INCOMING_SCAN_OCR_UNAVAILABLE"

    def __init__(self, message: str) -> None:
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class TextLine:
    """One recognized line, with the confidence Tesseract reported for it."""

    text: str
    confidence: float


@dataclass(frozen=True, slots=True)
class RecognizedText:
    """Everything recognition returned for one picture."""

    text: str
    lines: tuple[TextLine, ...]
    language: str


@dataclass(frozen=True, slots=True)
class ScannedField:
    """One proposed header field and the lines it was read from."""

    key: str
    value: str | None
    raw: str | None
    confidence: float
    evidence: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "value": self.value,
            "raw": self.raw,
            "confidence": round(self.confidence, 3),
            "evidence": list(self.evidence),
        }


@dataclass(frozen=True, slots=True)
class ScanProposal:
    """The four header fields a scan suggests, never a booking."""

    supplier: ScannedField
    date: ScannedField
    amount: ScannedField
    invoice_number: ScannedField
    language: str
    text_excerpt: tuple[str, ...]

    def field(self, key: str) -> ScannedField:
        return {field.key: field for field in self.fields()}[key]

    def fields(self) -> tuple[ScannedField, ...]:
        return (self.supplier, self.date, self.amount, self.invoice_number)

    def as_dict(self) -> dict[str, object]:
        return {
            "language": self.language,
            "text_excerpt": list(self.text_excerpt),
            "fields": [field.as_dict() for field in self.fields()],
        }


def configured_language() -> str:
    """The recognition language, overridable per installation."""
    value = os.environ.get(LANGUAGE_ENV, "").strip()
    return value or DEFAULT_LANGUAGE


def _apply_command() -> None:
    configured = os.environ.get(COMMAND_ENV, "").strip()
    if configured and pytesseract is not None:
        pytesseract.pytesseract.tesseract_cmd = configured


def tesseract_available() -> bool:
    """Whether this installation can actually recognize text right now."""
    if pytesseract is None:
        return False
    _apply_command()
    command = getattr(pytesseract.pytesseract, "tesseract_cmd", "tesseract")
    if os.path.isabs(command):
        return os.path.isfile(command) and os.access(command, os.X_OK)
    return shutil.which(command) is not None


def require_tesseract() -> None:
    """Raise the named failure instead of letting Tesseract's error escape."""
    if pytesseract is None:
        raise OcrUnavailable(
            "Text recognition is not installed: the pytesseract package is missing from this installation"
        )
    if not tesseract_available():
        raise OcrUnavailable(
            "Text recognition is not installed: the tesseract program was not found"
            f" (set {COMMAND_ENV} to its full path, and install the deu and eng language data)"
        )


def recognize(image: bytes, *, language: str | None = None) -> RecognizedText:
    """Read the text of one picture locally.

    ``image`` is the raw bytes of a JPEG, PNG or WebP picture; the caller has
    already validated the format and the size.
    """
    require_tesseract()
    if pytesseract is None:
        raise OcrUnavailable("Text recognition is not installed: the pytesseract package is missing")

    spoken = (language or configured_language()).strip() or DEFAULT_LANGUAGE
    try:
        with Image.open(io.BytesIO(image)) as picture:
            # A phone photo often stores its upright orientation in EXIF only.
            # Tesseract reads pixels, not metadata, so the picture is turned
            # before it is handed over.
            prepared = ImageOps.exif_transpose(picture).convert("L")
    except Exception as error:
        raise OcrUnavailable(f"The picture could not be prepared for recognition: {error}") from error
    try:
        try:
            data = pytesseract.image_to_data(
                prepared,
                lang=spoken,
                config="--psm 6",
                output_type=pytesseract.Output.DICT,
            )
        finally:
            prepared.close()
    except Exception as error:  # Tesseract reports a missing language pack this way.
        raise OcrUnavailable(f"Text recognition failed: {error}") from error
    lines = _lines_from_data(data)
    text = "\n".join(line.text for line in lines)[:MAX_TEXT_CHARS]
    return RecognizedText(text=text, lines=lines, language=spoken)


def _lines_from_data(data: dict[str, Any]) -> tuple[TextLine, ...]:
    """Group Tesseract's words back into the lines it recognized them in."""
    grouped: dict[tuple[int, int, int], list[tuple[str, float]]] = {}
    keys = ("block_num", "par_num", "line_num", "text", "conf")
    columns = {key: data.get(key) or [] for key in keys}
    count = len(columns["text"])
    for index in range(count):
        word = str(columns["text"][index] or "").strip()
        if not word:
            continue
        try:
            raw_confidence = float(columns["conf"][index])
        except (TypeError, ValueError):
            raw_confidence = -1.0
        group = (
            int(columns["block_num"][index] or 0),
            int(columns["par_num"][index] or 0),
            int(columns["line_num"][index] or 0),
        )
        grouped.setdefault(group, []).append((word, raw_confidence))
    lines: list[TextLine] = []
    for group in sorted(grouped):
        words = grouped[group]
        text = " ".join(word for word, _ in words)
        values = [value for _, value in words if value >= 0]
        confidence = (sum(values) / len(values) / 100.0) if values else 0.0
        lines.append(TextLine(text=text, confidence=max(0.0, min(1.0, confidence))))
    return tuple(lines)


def _bounded(confidence: float) -> float:
    return max(MIN_CONFIDENCE, min(MAX_CONFIDENCE, confidence))


def _normalized(line: str) -> str:
    return " ".join(line.lower().split())


def _label_hit(line: str, key: str) -> tuple[str, str] | None:
    """The matched label and what follows it on the same line."""
    lowered = _normalized(line)
    for label in _SORTED_LABELS[key]:
        start = 0
        while True:
            index = lowered.find(label, start)
            if index < 0:
                break
            before = lowered[index - 1] if index else " "
            if not before.isalnum():
                rest = line[index + len(label) :]
                return label, rest
            start = index + 1
    return None


def _line_confidence(lines: tuple[TextLine, ...], text: str) -> float:
    for line in lines:
        if _normalized(line.text) == _normalized(text):
            return line.confidence
    return 0.0


def _year(raw: str) -> int | None:
    value = int(raw)
    if len(raw) == 2:
        value += 2000 if value < 70 else 1900
    return value if _MIN_YEAR <= value <= _MAX_YEAR else None


def _build_day(day: int, month: int, year: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def dates_in(text: str) -> tuple[tuple[date, str], ...]:
    """Every plausible date in ``text``, German spelling before English.

    ``03.04.2026`` is the third of April, because a receipt written in German
    spells it that way. A slash date is read the German way first and only
    swapped to month-first when the German reading cannot exist.
    """
    found: list[tuple[date, str]] = []
    for match in _DATE_DOTTED.finditer(text):
        year = _year(match.group(3))
        if year is None:
            continue
        candidates = [(int(match.group(1)), int(match.group(2))), (int(match.group(2)), int(match.group(1)))]
        for day, month in candidates:
            parsed = _build_day(day, month, year)
            if parsed is not None:
                found.append((parsed, match.group(0)))
                break
    for match in _DATE_ISO.finditer(text):
        parsed = _build_day(int(match.group(3)), int(match.group(2)), int(match.group(1)))
        if parsed is not None:
            found.append((parsed, match.group(0)))
    for match in _DATE_SLASH.finditer(text):
        year = _year(match.group(3))
        if year is None:
            continue
        candidates = [(int(match.group(1)), int(match.group(2))), (int(match.group(2)), int(match.group(1)))]
        for day, month in candidates:
            parsed = _build_day(day, month, year)
            if parsed is not None:
                found.append((parsed, match.group(0)))
                break
    return tuple(found)


def amounts_in(text: str) -> tuple[tuple[Decimal, str], ...]:
    """Every amount in ``text`` as a number, ``1.234,56`` read as German first."""
    found: list[tuple[Decimal, str]] = []
    for pattern, thousands in (
        (_AMOUNT_DE, "."),
        (_AMOUNT_EN, ","),
    ):
        for match in pattern.finditer(text):
            digits = (match.group(1) or "").replace(thousands, "")
            fraction = match.group(2)
            raw = digits if fraction is None else f"{digits}.{fraction}"
            try:
                found.append((Decimal(raw), match.group(0)))
            except InvalidOperation:
                continue
    return tuple(found)


def _pick_date(lines: tuple[TextLine, ...]) -> ScannedField:
    for line in lines:
        hit = _label_hit(line.text, "date")
        if hit is None:
            continue
        _, rest = hit
        candidates = dates_in(rest) or dates_in(line.text)
        if candidates:
            parsed, raw = candidates[0]
            return ScannedField(
                key="date",
                value=parsed.isoformat(),
                raw=raw,
                confidence=_bounded(line.confidence + 0.15),
                evidence=(line.text,),
            )
    for line in lines:
        candidates = dates_in(line.text)
        if candidates:
            parsed, raw = candidates[0]
            return ScannedField(
                key="date",
                value=parsed.isoformat(),
                raw=raw,
                confidence=_bounded(line.confidence - 0.15),
                evidence=(line.text,),
            )
    return _empty("date")


def _pick_amount(lines: tuple[TextLine, ...]) -> ScannedField:
    for line in lines:
        hit = _label_hit(line.text, "amount")
        if hit is None:
            continue
        _, rest = hit
        candidates = amounts_in(rest) or amounts_in(line.text)
        if candidates:
            amount, raw = candidates[0]
            confidence = line.confidence + 0.15
            if _CURRENCY.search(line.text):
                confidence += 0.05
            return ScannedField(
                key="amount",
                value=str(amount),
                raw=raw,
                confidence=_bounded(confidence),
                evidence=(line.text,),
            )
    for line in lines:
        candidates = amounts_in(line.text)
        if candidates and _CURRENCY.search(line.text):
            amount, raw = candidates[0]
            return ScannedField(
                key="amount",
                value=str(amount),
                raw=raw,
                confidence=_bounded(line.confidence - 0.15),
                evidence=(line.text,),
            )
    return _empty("amount")


def _is_date_token(token: str) -> bool:
    """Whether the whole token is a date, not just a number inside it."""
    return any(raw == token for _, raw in dates_in(token))


def _is_amount_token(token: str) -> bool:
    """Whether the whole token is an amount: currency, or a decimal amount."""
    if _CURRENCY.search(token):
        return True
    return bool(
        re.fullmatch(r"\d{1,3}(?:\.\d{3})+,\d{1,2}|\d+,\d{1,2}|\d{1,3}(?:,\d{3})+\.\d{1,2}|\d+\.\d{1,2}", token)
    )


def _pick_invoice_number(lines: tuple[TextLine, ...]) -> ScannedField:
    for line in lines:
        hit = _label_hit(line.text, "invoice_number")
        if hit is None:
            continue
        _, rest = hit
        for token in _INVOICE_TOKEN.findall(_LEADING_SEPARATOR.sub("", rest)):
            if len(token) < 2 or _is_date_token(token) or _is_amount_token(token):
                continue
            return ScannedField(
                key="invoice_number",
                value=token,
                raw=token,
                confidence=_bounded(line.confidence + 0.1),
                evidence=(line.text,),
            )
    return _empty("invoice_number")


def _supplier_score(line: str) -> float:
    lowered = _normalized(line)
    if len(lowered) < 3 or len(lowered) > 120:
        return 0.0
    if any(noise in lowered for noise in _SUPPLIER_NOISE):
        return 0.0
    if re.fullmatch(r"[\d\s.,:/+\-]+", lowered):
        return 0.0
    if dates_in(line) or amounts_in(line):
        return 0.0
    score = 0.15
    if any(form in lowered for form in _COMPANY_FORMS):
        score += 0.45
    if "&" in line or " und " in lowered:
        score += 0.05
    words = [word for word in lowered.split() if word.isalpha()]
    if len(words) >= 2:
        score += 0.15
    return score


def _pick_supplier(lines: tuple[TextLine, ...]) -> ScannedField:
    best: tuple[float, TextLine] | None = None
    for line in lines[:12]:
        # The confidence of a line never lifts a line that carries no supplier:
        # punctuation would otherwise win on a clean scan of an unreadable page.
        score = _supplier_score(line.text)
        if score <= 0.0:
            continue
        weighted = score + line.confidence * 0.2
        if best is None or weighted > best[0]:
            best = (weighted, line)
    if best is None:
        return _empty("supplier")
    score, line = best
    return ScannedField(
        key="supplier",
        value=_normalized(line.text)[:200],
        raw=line.text,
        confidence=_bounded(score),
        evidence=(line.text,),
    )


def _empty(key: str) -> ScannedField:
    return ScannedField(key=key, value=None, raw=None, confidence=0.0, evidence=())


def parse_fields(recognized: RecognizedText) -> ScanProposal:
    """Turn recognized lines into the four proposed header fields."""
    lines = recognized.lines
    return ScanProposal(
        supplier=_pick_supplier(lines),
        date=_pick_date(lines),
        amount=_pick_amount(lines),
        invoice_number=_pick_invoice_number(lines),
        language=recognized.language,
        text_excerpt=tuple(line.text for line in lines[:EXCERPT_LINES]),
    )


def read_proposal(image: bytes, *, language: str | None = None) -> ScanProposal:
    """Recognize one picture and propose the fields it carries."""
    return parse_fields(recognize(image, language=language))


def line_confidence(recognized: RecognizedText, text: str) -> float:
    """The confidence of the line a proposal cites, for callers that report it."""
    return _line_confidence(recognized.lines, text)


__all__ = [
    "COMMAND_ENV",
    "DEFAULT_LANGUAGE",
    "FIELD_KEYS",
    "LANGUAGE_ENV",
    "OcrUnavailable",
    "RecognizedText",
    "ScanProposal",
    "ScannedField",
    "TextLine",
    "amounts_in",
    "configured_language",
    "dates_in",
    "line_confidence",
    "parse_fields",
    "read_proposal",
    "recognize",
    "require_tesseract",
    "tesseract_available",
]
