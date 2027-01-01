"""CAMT statements: read the entries, propose a match, record only on confirmation.

The import is read-only with respect to the books: every entry becomes a
transaction with a proposal, and the payment is written when a human confirms
the match. An entry that matches nothing stays visible as an unreconciled item.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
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
    """One booked transfer of a CAMT statement."""

    booked_on: date
    valued_on: date | None
    amount: Decimal
    currency: str
    counterparty: str | None
    remittance: str | None
    end_to_end_id: str | None
    account_iban: str | None
    entry_reference: str | None = None
    servicer_reference: str | None = None
    occurrence: int = 0

    @property
    def base_fingerprint(self) -> str:
        """Identity of the transfer without its position inside the statement."""
        material = "|".join(
            (
                self.account_iban or "",
                self.booked_on.isoformat(),
                f"{self.amount:.2f}",
                self.currency,
                self.end_to_end_id or "",
                self.entry_reference or "",
                self.servicer_reference or "",
                (self.remittance or "")[:200],
                (self.counterparty or "")[:120],
            )
        )
        return sha256(material.encode("utf-8")).hexdigest()

    @property
    def fingerprint(self) -> str:
        """Identity of the entry, so importing the same file twice is harmless.

        Two transfers with the same descriptive fields stay apart by their
        occurrence inside the file, which is stable for a repeated import.
        """
        return sha256(f"{self.base_fingerprint}|{self.occurrence}".encode()).hexdigest()


def _local(node: etree._Element) -> str:
    tag = node.tag
    if not isinstance(tag, str):
        # Comments and processing instructions have no element name.
        return ""
    return etree.QName(tag).localname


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


def _transaction_amount(node: etree._Element) -> tuple[Decimal, str] | None:
    """The amount of a single transfer inside a batch, if the bank states it."""
    amount_details = _find(node, "AmtDtls")
    if amount_details is None:
        return None
    for wrapper in ("TxAmt", "InstdAmt", "Amt"):
        holder = _find(amount_details, wrapper)
        if holder is not None:
            return _parse_amount(_child(holder, "Amt") if wrapper != "Amt" else holder)
    return None


def _details_of(transaction: etree._Element | None) -> dict[str, str | None]:
    if transaction is None:
        return {"remittance": None, "end_to_end_id": None, "counterparty": None, "servicer_reference": None}
    references = _find(transaction, "Refs")
    parties = _find(transaction, "RltdPties")
    counterparty = None
    if parties is not None:
        counterparty = _text(_find(parties, "Dbtr"), "Nm") or _text(_find(parties, "Cdtr"), "Nm")
    return {
        "remittance": _child_text(_find(transaction, "RmtInf"), "Ustrd"),
        "end_to_end_id": _child_text(references, "EndToEndId"),
        "counterparty": counterparty,
        "servicer_reference": _child_text(references, "AcctSvcrRef"),
    }


def _entries_of(node: etree._Element, account_iban: str | None) -> list[CamtEntry]:
    """Read one booked entry, splitting a batch into its transfers."""
    amount = _parse_amount(_child(node, "Amt"))
    booked_on = _parse_date(_child(node, "BookgDt")) or _parse_date(_child(node, "ValDt"))
    if amount is None or booked_on is None:
        return []
    value, currency = amount
    indicator = (_child_text(node, "CdtDbtInd") or "CRDT").upper()
    # Money leaving the account is negative; a receivable is a credit.
    sign = -1 if indicator.startswith("DBIT") else 1
    valued_on = _parse_date(_child(node, "ValDt"))
    entry_reference = _child_text(node, "NtryRef")
    entry_remittance = _child_text(node, "Ustrd")
    details = _child(node, "NtryDtls")
    transfers = [_item for _item in details.iter() if _local(_item) == "TxDtls"] if details is not None else []
    entry_iban = account_iban
    if details is not None:
        entry_iban = _text(_find(details, "Acct"), "IBAN") or entry_iban

    def build(amount_value: Decimal, fields: dict[str, str | None], remittance: str | None) -> CamtEntry:
        return CamtEntry(
            booked_on=booked_on,
            valued_on=valued_on,
            amount=(sign * amount_value).quantize(Decimal("0.01")),
            currency=currency,
            counterparty=fields["counterparty"],
            remittance=remittance,
            end_to_end_id=fields["end_to_end_id"],
            account_iban=entry_iban,
            entry_reference=entry_reference,
            servicer_reference=fields["servicer_reference"],
        )

    if len(transfers) <= 1:
        fields = _details_of(transfers[0] if transfers else None)
        return [build(value, fields, fields["remittance"] or entry_remittance)]

    entries: list[CamtEntry] = []
    for transfer in transfers:
        split = _transaction_amount(transfer)
        if split is None:
            raise CamtError(
                "The statement carries a batch entry without per-transaction amounts; "
                "import the statement per transfer instead"
            )
        split_value, split_currency = split
        if split_currency != currency:
            raise CamtError("A transfer inside a batch states a different currency than its entry")
        fields = _details_of(transfer)
        entries.append(build(split_value, fields, fields["remittance"]))
    return entries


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
                remove_comments=True,
                remove_pis=True,
            ),
        )
    except etree.XMLSyntaxError as exc:
        raise CamtError(f"The statement cannot be read: {exc}") from exc
    if _local(root) not in {"Document", "DocumentWithDocument"}:
        raise CamtError("This file is not a CAMT statement")

    statements = [node for node in root.iter() if _local(node) == "Stmt"]
    if not statements:
        raise CamtError("The statement carries no account statement")
    raw: list[CamtEntry] = []
    for statement in statements:
        # Every statement names its own account, so entries of a second account
        # are not filed under the first one.
        account_iban = _text(_find(statement, "Acct"), "IBAN")
        for node in statement.iter():
            if _local(node) != "Ntry":
                continue
            raw.extend(_entries_of(node, account_iban))
            if len(raw) > _MAX_ENTRIES:
                raise CamtError(f"The statement carries more than {_MAX_ENTRIES} entries")
    if not raw:
        raise CamtError("The statement carries no booked entry")

    seen: dict[str, int] = defaultdict(int)
    entries: list[CamtEntry] = []
    for entry in raw:
        base = entry.base_fingerprint
        entries.append(replace(entry, occurrence=seen[base]))
        seen[base] += 1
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

    A named invoice wins, even when the receipt is a partial payment. Only
    without a reference does a unique open amount decide; two candidates with
    the same amount stay unproposed instead of guessing.
    """
    if entry.amount <= 0:
        return None, None
    haystack = _normalized(f"{entry.remittance or ''}{entry.end_to_end_id or ''}")
    referenced = [
        document
        for document in documents
        if document.number and _normalized(document.number) and _normalized(document.number) in haystack
    ]
    if len(referenced) == 1:
        return referenced[0].id, "invoice_number_in_remittance"
    if len(referenced) > 1:
        return None, None
    target = entry.amount
    by_amount = [
        document
        for document in documents
        if (document.open_amount if document.open_amount is not None else document.total_amount) == target
    ]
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
        fingerprint = entry.fingerprint
        existing = await session.scalar(select(BankTransaction).where(BankTransaction.fingerprint == fingerprint))
        if existing is not None:
            duplicates += 1
            continue
        transaction = BankTransaction(
            fingerprint=fingerprint,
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
    target = await session.scalar(select(CommercialDocument).where(CommercialDocument.id == document_id))
    if target is None:
        raise CamtError("The commercial document was not found")
    if target.currency != transaction.currency:
        raise CamtError(
            f"The invoice is in {target.currency}, the receipt in {transaction.currency}; "
            "a payment cannot settle across currencies"
        )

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
