"""CAMT statements: read the entries, propose a match, record only on confirmation.

The import is read-only with respect to the books: every entry becomes a
transaction with a proposal, and the payment is written when a human confirms
the match. An entry that matches nothing stays visible as an unreconciled item.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256

import lxml.etree as etree
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.bank_transaction import BankTransaction
from backend.app.models.commercial_document import CommercialDocument
from backend.app.schemas.commercial_document import RecordPaymentCommand
from backend.app.services.commercial_documents import record_payment

MAX_STATEMENT_BYTES = 20 * 1024 * 1024
"""Upper bound for a statement file; a year of entries fits easily."""

_MAX_ENTRIES = 5000
"""Ceiling on entries per import, so a hostile file cannot fill the table."""

_OPEN_STATUSES = ("unpaid", "partially_paid")
_ZERO = Decimal("0.00")


class CamtError(ValueError):
    """The statement cannot be read, or a transaction cannot be confirmed."""


@dataclass(frozen=True, slots=True)
class CamtEntry:
    """One booked entry of a CAMT statement."""

    booked_on: date
    valued_on: date | None
    amount: Decimal
    currency: str
    counterparty: str | None
    remittance: str | None
    end_to_end_id: str | None
    account_iban: str | None

    @property
    def fingerprint(self) -> str:
        """Identity of the entry, so importing the same file twice is harmless."""
        material = "|".join(
            (
                self.account_iban or "",
                self.booked_on.isoformat(),
                f"{self.amount:.2f}",
                self.currency,
                self.end_to_end_id or "",
                (self.remittance or "")[:200],
                (self.counterparty or "")[:120],
            )
        )
        return sha256(material.encode("utf-8")).hexdigest()


def _local(node: etree._Element) -> str:
    return etree.QName(node).localname


def _child(node: etree._Element, name: str) -> etree._Element | None:
    return next((child for child in node if _local(child) == name), None)


def _find(node: etree._Element, name: str) -> etree._Element | None:
    return next((child for child in node.iter() if _local(child) == name), None)


def _text(node: etree._Element | None, name: str) -> str | None:
    if node is None:
        return None
    found = _find(node, name)
    if found is None or found.text is None:
        return None
    value = found.text.strip()
    return value or None


def _child_text(node: etree._Element | None, name: str) -> str | None:
    if node is None:
        return None
    child = _child(node, name)
    if child is None or child.text is None:
        return None
    value = child.text.strip()
    return value or None


def _parse_date(node: etree._Element | None) -> date | None:
    if node is None:
        return None
    raw = _child_text(node, "Dt") or _child_text(node, "DtTm")
    if raw is None:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _parse_amount(node: etree._Element | None) -> tuple[Decimal, str] | None:
    if node is None or not (node.text or "").strip():
        return None
    try:
        amount = Decimal(node.text.strip())
    except InvalidOperation:
        return None
    if not amount.is_finite():
        return None
    currency = (node.get("Ccy") or "").strip().upper()
    if not currency:
        return None
    return amount.quantize(Decimal("0.01")), currency


def parse_statement(content: bytes) -> list[CamtEntry]:
    """Read the booked entries of a CAMT statement, without touching the database."""
    if not content:
        raise CamtError("The statement file is empty")
    if len(content) > MAX_STATEMENT_BYTES:
        raise CamtError(f"The statement exceeds the {MAX_STATEMENT_BYTES}-byte limit")
    try:
        root = etree.fromstring(
            content,
            parser=etree.XMLParser(
                resolve_entities=False,
                no_network=True,
                load_dtd=False,
                huge_tree=False,
                recover=False,
            ),
        )
    except etree.XMLSyntaxError as exc:
        raise CamtError(f"The statement cannot be read: {exc}") from exc
    if _local(root) not in {"Document", "DocumentWithDocument"}:
        raise CamtError("This file is not a CAMT statement")
    iban = _text(_find(root, "Acct"), "IBAN")

    entries: list[CamtEntry] = []
    for node in root.iter():
        if _local(node) != "Ntry":
            continue
        if len(entries) >= _MAX_ENTRIES:
            raise CamtError(f"The statement carries more than {_MAX_ENTRIES} entries")
        amount = _parse_amount(_child(node, "Amt"))
        booked_on = _parse_date(_child(node, "BookgDt")) or _parse_date(_child(node, "ValDt"))
        if amount is None or booked_on is None:
            continue
        value, currency = amount
        indicator = (_child_text(node, "CdtDbtInd") or "CRDT").upper()
        # Money leaving the account is negative; a receivable is a credit.
        signed = -value if indicator.startswith("DBIT") else value
        details = _child(node, "NtryDtls")
        entry_iban = iban
        remittance = _child_text(node, "Ustrd")
        counterparty = None
        end_to_end_id = None
        if details is not None:
            transaction = _child(details, "TxDtls") or details
            remittance = remittance or _child_text(_find(transaction, "RmtInf"), "Ustrd")
            end_to_end_id = _child_text(_find(transaction, "Refs"), "EndToEndId")
            parties = _find(transaction, "RltdPties")
            if parties is not None:
                counterparty = _text(_find(parties, "Dbtr"), "Nm") or _text(_find(parties, "Cdtr"), "Nm")
            account = _find(transaction, "Acct")
            if account is not None:
                entry_iban = _text(account, "IBAN") or entry_iban
        entries.append(
            CamtEntry(
                booked_on=booked_on,
                valued_on=_parse_date(_child(node, "ValDt")),
                amount=signed,
                currency=currency,
                counterparty=counterparty,
                remittance=remittance,
                end_to_end_id=end_to_end_id,
                account_iban=entry_iban,
            )
        )
    if not entries:
        raise CamtError("The statement carries no booked entry")
    return entries


def _normalized(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


async def _open_documents(session: AsyncSession, currency: str) -> list[CommercialDocument]:
    rows = await session.scalars(
        select(CommercialDocument)
        .where(CommercialDocument.technical_status == "issued")
        .where(CommercialDocument.payment_status.in_(_OPEN_STATUSES))
        .where(CommercialDocument.currency == currency)
    )
    return list(rows.all())


def _propose(entry: BankTransaction, documents: Iterable[CommercialDocument]) -> tuple[int | None, str | None]:
    """Propose the invoice this credit belongs to, or nothing.

    The invoice number in the remittance wins; a unique amount is next. Two
    candidates with the same amount stay unproposed instead of guessing.
    """
    if entry.amount <= 0:
        return None, None
    target = entry.amount
    haystack = _normalized(f"{entry.remittance or ''}{entry.end_to_end_id or ''}")
    by_amount = [
        document
        for document in documents
        if (document.open_amount if document.open_amount is not None else document.total_amount) == target
    ]
    for document in by_amount:
        if document.number and _normalized(document.number) and _normalized(document.number) in haystack:
            return document.id, "invoice_number_in_remittance"
    if len(by_amount) == 1:
        return by_amount[0].id, "unique_open_amount"
    return None, None


def _apply_proposal(session: AsyncSession, entry: BankTransaction, document_id: int | None, reason: str | None) -> None:
    if document_id is None:
        entry.status = "unmatched"
        entry.proposed_document_id = None
        entry.proposal_reason = None
        return
    entry.status = "proposed"
    entry.proposed_document_id = document_id
    entry.proposal_reason = reason


async def import_statement(
    session: AsyncSession,
    *,
    content: bytes,
    filename: str | None,
    actor_id: int | None,
) -> tuple[list[BankTransaction], int]:
    """Store every entry once and propose a match for each credit."""
    entries = parse_statement(content)
    digest = sha256(content).hexdigest()
    created: list[BankTransaction] = []
    duplicates = 0
    for entry in entries:
        existing = await session.scalar(select(BankTransaction).where(BankTransaction.fingerprint == entry.fingerprint))
        if existing is not None:
            duplicates += 1
            continue
        transaction = BankTransaction(
            fingerprint=entry.fingerprint,
            account_iban=entry.account_iban,
            booked_on=entry.booked_on,
            valued_on=entry.valued_on,
            amount=entry.amount,
            currency=entry.currency,
            counterparty=entry.counterparty,
            remittance=entry.remittance,
            end_to_end_id=entry.end_to_end_id,
            source_file_sha256=digest,
            source_file_name=(filename or "")[:255] or None,
            status="unmatched",
        )
        try:
            # A savepoint keeps a lost race from discarding the entries that
            # were already read from this file.
            async with session.begin_nested():
                session.add(transaction)
                await session.flush()
        except IntegrityError:
            duplicates += 1
            continue
        created.append(transaction)

    cache: dict[str, list[CommercialDocument]] = {}
    for transaction in created:
        if transaction.currency not in cache:
            cache[transaction.currency] = await _open_documents(session, transaction.currency)
        document_id, reason = _propose(transaction, cache[transaction.currency])
        _apply_proposal(session, transaction, document_id, reason)
    await session.flush()
    return created, duplicates


async def confirm_transaction(
    session: AsyncSession,
    transaction_id: int,
    *,
    document_id: int,
    paid_on: date | None = None,
    note: str | None = None,
    actor_id: int | None,
) -> tuple[BankTransaction, CommercialDocument]:
    """Record the payment of a confirmed match; nothing is booked before this."""
    transaction = await session.scalar(
        select(BankTransaction).where(BankTransaction.id == transaction_id).with_for_update()
    )
    if transaction is None:
        raise CamtError("The bank transaction was not found")
    if transaction.status == "confirmed":
        raise CamtError("This bank transaction is already confirmed")
    if transaction.amount <= 0:
        raise CamtError("Only an incoming payment can be confirmed against an invoice")

    command = RecordPaymentCommand(
        amount=transaction.amount,
        paid_at=paid_on or transaction.booked_on,
        method="bank_transfer",
        reference=(transaction.end_to_end_id or transaction.counterparty or "")[:255] or None,
        note=note,
    )
    document = await record_payment(session, document_id, command, actor_id=actor_id)
    payment = document.payments[-1]
    transaction.status = "confirmed"
    transaction.confirmed_document_id = document.id
    transaction.payment_id = payment.id
    transaction.confirmed_at = datetime.now().astimezone()
    transaction.confirmed_by_id = actor_id
    await session.flush()
    return transaction, document


__all__ = [
    "MAX_STATEMENT_BYTES",
    "CamtEntry",
    "CamtError",
    "confirm_transaction",
    "import_statement",
    "parse_statement",
]
