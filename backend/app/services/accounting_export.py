"""Accounting export: documents and payments as a file the tax adviser opens.

Two lists come out of the same figures the open items are computed from, so the
totals in the export cannot disagree with the list a customer sees. Nothing is
stored: an export is a reading of the documents and their recorded payments at
the moment it is asked for.

The shape is the one German accounting tools swallow without rework: UTF-8 with
a byte-order mark, semicolon separated, `CRLF`, amounts with a decimal comma and
dates as `DD.MM.YYYY`.

A cancelled invoice keeps its own line and the cancellation invoice it produced
is exported beside it with negative amounts, so a cancellation nets to zero in
the period it happened. A cancelled document never counts as open, because
nobody owes money on it.
"""

from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.models.bank_transaction import BankTransaction
from backend.app.models.commercial_document import CommercialDocument, DocumentPayment
from backend.app.services.document_recipients import document_recipient, resolve_recipient_names
from backend.app.services.open_items import OPEN_ITEM_STATUSES, OPEN_ITEM_TECHNICAL_STATUS
from backend.app.services.spool_csv import _sanitize_cell

DOCUMENT_COLUMNS = (
    "Belegnummer",
    "Belegart",
    "Belegdatum",
    "Faelligkeit",
    "Kunde",
    "Waehrung",
    "Netto",
    "Umsatzsteuer",
    "Gesamt",
    "Bezahlt",
    "Skonto",
    "Offen",
    "Zahlungsstatus",
    "Mahnstufe",
)
"""One row per document of the period; `Offen` is the figure the open items show."""

PAYMENT_COLUMNS = (
    "Zahlungsdatum",
    "Belegnummer",
    "Belegart",
    "Kunde",
    "Waehrung",
    "Betrag",
    "Skonto",
    "Zahlungsart",
    "Referenz",
    "Notiz",
    "Bankbuchung",
    "Bankkonto",
)
"""One row per recorded payment, with the bank entry that produced it when known."""

_ZERO = Decimal("0.00")
_BOM = "\ufeff"

ACCOUNTED_TECHNICAL_STATUSES = frozenset({"issued", "cancelled", "corrected", "replaced"})
"""States a document reached before it entered the books; a draft never did."""

# Excel and every German accounting import expect these three, not the ISO form.
_DELIMITER = ";"
_LINETERMINATOR = "\r\n"
_DATE_FORMAT = "%d.%m.%Y"


def _money(value: Decimal | None) -> str:
    """Format an amount the way a German spreadsheet reads it back as a number."""
    amount = (value if value is not None else _ZERO).quantize(Decimal("0.01"))
    return f"{amount:.2f}".replace(".", ",")


def _day(value: date | None) -> str:
    return value.strftime(_DATE_FORMAT) if value is not None else ""


def _text(value: str | None) -> str:
    """Render a free-text field as one line, defused for a spreadsheet.

    A customer name, reference or note is arbitrary text, and Excel evaluates a
    cell that begins with `=`, `+`, `-` or `@` as a formula whether or not it is
    quoted. The guard is applied here and never to an amount, whose leading
    minus must survive.
    """
    if not value:
        return ""
    flattened = value.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    return _sanitize_cell(flattened)


def _open_amount(document: CommercialDocument) -> Decimal:
    """Return what is still owed on a document, or nothing when nothing is owed.

    The open-items list defines owing by an issued document whose payment state
    still shows a remainder, so the export uses the same rule instead of its
    own: a cancelled, settled or unused document contributes `0.00` even if a
    figure sat on the row.
    """
    if document.technical_status != OPEN_ITEM_TECHNICAL_STATUS or document.payment_status not in OPEN_ITEM_STATUSES:
        return _ZERO
    return document.open_amount or _ZERO


async def collect_documents(
    session: AsyncSession,
    *,
    from_date: date | None = None,
    to_date: date | None = None,
    business_profile_id: int | None = None,
) -> list[CommercialDocument]:
    """Return every document of the period that made it into the books.

    A cancelled or corrected document is kept: the reversal is a line of its
    own, and without the document it reverses the period would only show the
    negative amount. Oldest first, so a cancellation follows what it cancels.
    """
    statement = (
        select(CommercialDocument)
        .where(CommercialDocument.technical_status.in_(tuple(ACCOUNTED_TECHNICAL_STATUSES)))
        .options(
            selectinload(CommercialDocument.payments),
            selectinload(CommercialDocument.snapshot),
        )
    )
    if from_date is not None:
        statement = statement.where(CommercialDocument.issue_date >= from_date)
    if to_date is not None:
        statement = statement.where(CommercialDocument.issue_date <= to_date)
    if business_profile_id is not None:
        statement = statement.where(CommercialDocument.business_profile_id == business_profile_id)
    return list((await session.scalars(statement.order_by(CommercialDocument.issue_date, CommercialDocument.id))).all())


async def document_rows(
    session: AsyncSession,
    *,
    from_date: date | None = None,
    to_date: date | None = None,
    business_profile_id: int | None = None,
) -> list[list[str]]:
    """Return the document list, one row per document of the period."""
    documents = await collect_documents(
        session,
        from_date=from_date,
        to_date=to_date,
        business_profile_id=business_profile_id,
    )
    names = await resolve_recipient_names(session, {item.id: document_recipient(item) for item in documents})
    rows: list[list[str]] = []
    for document in documents:
        paid = sum((payment.amount for payment in document.payments), _ZERO)
        discounted = sum((payment.discount_amount or _ZERO for payment in document.payments), _ZERO)
        rows.append(
            [
                _text(document.number),
                _text(document.document_type),
                _day(document.issue_date),
                _day(document.due_date),
                _text(names.get(document.id)),
                _text(document.currency),
                _money(document.subtotal_amount),
                _money(document.tax_amount),
                _money(document.total_amount),
                _money(paid),
                _money(discounted),
                _money(_open_amount(document)),
                _text(document.payment_status),
                str(document.dunning_level) if document.dunning_level is not None else "",
            ]
        )
    return rows


async def _bank_entries(session: AsyncSession, payment_ids: list[int]) -> dict[int, BankTransaction]:
    """Return the confirmed bank entries behind the given payments."""
    if not payment_ids:
        return {}
    rows = (
        await session.scalars(
            select(BankTransaction).where(
                BankTransaction.payment_id.in_(payment_ids),
                BankTransaction.status == "confirmed",
            )
        )
    ).all()
    return {row.payment_id: row for row in rows if row.payment_id is not None}


async def payment_rows(
    session: AsyncSession,
    *,
    from_date: date | None = None,
    to_date: date | None = None,
    business_profile_id: int | None = None,
) -> list[list[str]]:
    """Return the recorded payments of the period, oldest first.

    A payment whose document was later cancelled is still money that moved, so
    it stays in the list; the cancelled document is simply not a document row
    anymore.
    """
    statement = (
        select(DocumentPayment)
        .join(CommercialDocument, CommercialDocument.id == DocumentPayment.document_id)
        .options(selectinload(DocumentPayment.document))
    )
    if from_date is not None:
        statement = statement.where(DocumentPayment.paid_at >= from_date)
    if to_date is not None:
        statement = statement.where(DocumentPayment.paid_at <= to_date)
    if business_profile_id is not None:
        statement = statement.where(CommercialDocument.business_profile_id == business_profile_id)
    payments = list((await session.scalars(statement.order_by(DocumentPayment.paid_at, DocumentPayment.id))).all())
    documents = {payment.document.id: payment.document for payment in payments}
    names = await resolve_recipient_names(
        session,
        {document_id: document_recipient(document) for document_id, document in documents.items()},
    )
    bank = await _bank_entries(session, [payment.id for payment in payments])
    rows: list[list[str]] = []
    for payment in payments:
        document = payment.document
        entry = bank.get(payment.id)
        rows.append(
            [
                _day(payment.paid_at),
                _text(document.number),
                _text(document.document_type),
                _text(names.get(document.id)),
                _text(payment.currency),
                _money(payment.amount),
                _money(payment.discount_amount),
                _text(payment.method),
                _text(payment.reference),
                _text(payment.note),
                _day(entry.booked_on) if entry is not None else "",
                _text(entry.account_iban) if entry is not None else "",
            ]
        )
    return rows


def render_csv(columns: tuple[str, ...], rows: list[list[str]]) -> bytes:
    """Render rows as the semicolon separated, `CRLF`, BOM prefixed file Excel expects.

    An empty period still yields the header line: a file with no rows keeps its
    columns, so an import does not have to guess what it is looking at.
    """
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=_DELIMITER, lineterminator=_LINETERMINATOR)
    writer.writerow(columns)
    writer.writerows(rows)
    return (_BOM + buffer.getvalue()).encode("utf-8")


__all__ = [
    "ACCOUNTED_TECHNICAL_STATUSES",
    "DOCUMENT_COLUMNS",
    "PAYMENT_COLUMNS",
    "collect_documents",
    "document_rows",
    "payment_rows",
    "render_csv",
]
