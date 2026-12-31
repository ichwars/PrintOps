"""Open items: what a customer still owes, and which payment is still discountable.

The figures are derived from the commercial documents and their recorded
payments; nothing here is stored, so an open item cannot drift from the
document it belongs to. A discount is only reported as a hint — granting it
happens when the payment is recorded, never on its own.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.models.commercial_document import CommercialDocument, DocumentPayment
from backend.app.models.customer import Customer
from backend.app.models.document_configuration import DocumentConfiguration
from backend.app.schemas.commercial_document import (
    CustomerOpenItemsRead,
    OpenItemDiscountRead,
    OpenItemRead,
    OpenItemsResponse,
    OpenItemsTotals,
)
from backend.app.services.document_recipients import document_recipient, resolve_recipient_names

OPEN_ITEM_STATUSES = frozenset({"unpaid", "partially_paid"})
"""Payment states that still owe money; a settled or unused document is none."""

OPEN_ITEM_TECHNICAL_STATUS = "issued"
"""Only an issued document is owed by a customer."""

_ZERO = Decimal("0.00")


def _as_decimal(value) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return _ZERO


def _discount_rule(configuration: DocumentConfiguration | None) -> tuple[int, Decimal] | None:
    """Return the early-payment rule of a configuration, if it grants one."""
    payment = configuration.payment_policy if configuration is not None else None
    if payment is None or not payment.early_payment_rules:
        return None
    rule = payment.early_payment_rules[0]
    if not isinstance(rule, dict):
        return None
    days = int(rule.get("days") or 0)
    percent = _as_decimal(rule.get("percent")).quantize(Decimal("0.01"))
    if days <= 0 or percent <= 0:
        return None
    return days, percent


def _discount_hint(
    document: CommercialDocument,
    rule: tuple[int, Decimal] | None,
    today: date,
) -> OpenItemDiscountRead | None:
    """Return the discount a payment would earn today, or nothing."""
    if rule is None or document.issue_date is None:
        return None
    days, percent = rule
    deadline = document.issue_date + timedelta(days=days)
    amount = (document.total_amount * percent / Decimal("100")).quantize(Decimal("0.01"))
    if amount <= 0:
        return None
    return OpenItemDiscountRead(
        percent=percent,
        days=days,
        deadline=deadline,
        amount=amount,
        expired=today > deadline,
    )


def _is_active_at(configuration: DocumentConfiguration, day: date) -> bool:
    """Whether this configuration was already in force on the given day."""
    effective_from = configuration.effective_from
    return configuration.status == "active" and effective_from is not None and effective_from <= day


async def _issued_configurations(
    session: AsyncSession,
    documents: list[CommercialDocument],
) -> dict[int, DocumentConfiguration]:
    """Load the configurations the documents were actually issued under.

    An invoice keeps the terms it was billed with, so a later configuration
    version must not change the discount an outstanding invoice offers.
    """
    configuration_ids = {
        document.snapshot.configuration_id
        for document in documents
        if document.snapshot is not None and document.snapshot.configuration_id is not None
    }
    if not configuration_ids:
        return {}
    rows = (
        await session.scalars(
            select(DocumentConfiguration)
            .where(DocumentConfiguration.id.in_(configuration_ids))
            .options(selectinload(DocumentConfiguration.payment_policy))
        )
    ).all()
    return {configuration.id: configuration for configuration in rows}


def _configuration_for(
    document: CommercialDocument,
    issued: dict[int, DocumentConfiguration],
    effective: dict[tuple[int, str, str], DocumentConfiguration],
) -> DocumentConfiguration | None:
    """Prefer the issuance configuration, fall back to the one in force.

    Older snapshots carry no configuration id; for those the newest active
    configuration of the document's type is the closest honest answer.
    """
    configuration_id = document.snapshot.configuration_id if document.snapshot is not None else None
    if configuration_id is not None and configuration_id in issued:
        return issued[configuration_id]
    return effective.get((document.business_profile_id, document.document_type, document.language))


async def _effective_configurations(
    session: AsyncSession,
    documents: list[CommercialDocument],
    today: date,
) -> dict[tuple[int, str, str], DocumentConfiguration]:
    """Load the configuration each open item was billed under.

    One query for the profiles in play instead of one per document: the newest
    active configuration of a type wins, a draft only when nothing is active.
    """
    profile_ids = {document.business_profile_id for document in documents}
    if not profile_ids:
        return {}
    rows = (
        await session.scalars(
            select(DocumentConfiguration)
            .where(DocumentConfiguration.business_profile_id.in_(profile_ids))
            .where(DocumentConfiguration.status.in_(("active", "draft")))
            .options(selectinload(DocumentConfiguration.payment_policy))
            .order_by(DocumentConfiguration.effective_from.desc(), DocumentConfiguration.version.desc())
        )
    ).all()
    effective: dict[tuple[int, str, str], DocumentConfiguration] = {}
    for configuration in rows:
        key = (configuration.business_profile_id, configuration.document_type, configuration.language)
        current = effective.get(key)
        if current is None:
            effective[key] = configuration
            continue
        if _is_active_at(configuration, today) and not _is_active_at(current, today):
            effective[key] = configuration
    return effective


def _paid_and_discounted(payments: list[DocumentPayment]) -> tuple[Decimal, Decimal]:
    paid = sum((payment.amount for payment in payments), _ZERO)
    discounted = sum((payment.discount_amount or _ZERO for payment in payments), _ZERO)
    return paid, discounted


async def collect_open_items(
    session: AsyncSession,
    *,
    as_of: date | None = None,
    business_profile_id: int | None = None,
    customer_id: int | None = None,
    currency: str | None = None,
    overdue_only: bool = False,
) -> OpenItemsResponse:
    """Return every unpaid or partially paid document with its totals."""
    today = as_of or date.today()
    statement = (
        select(CommercialDocument)
        .where(CommercialDocument.technical_status == OPEN_ITEM_TECHNICAL_STATUS)
        .where(CommercialDocument.payment_status.in_(tuple(OPEN_ITEM_STATUSES)))
        .options(
            selectinload(CommercialDocument.payments),
            selectinload(CommercialDocument.snapshot),
        )
    )
    if business_profile_id is not None:
        statement = statement.where(CommercialDocument.business_profile_id == business_profile_id)
    if customer_id is not None:
        statement = statement.where(CommercialDocument.customer_id == customer_id)
    if currency is not None:
        statement = statement.where(CommercialDocument.currency == currency.upper())
    documents = list((await session.scalars(statement)).all())
    names = await resolve_recipient_names(session, {item.id: document_recipient(item) for item in documents})
    issued = await _issued_configurations(session, documents)
    fallback = await _effective_configurations(session, documents, today)

    items: list[OpenItemRead] = []
    for document in documents:
        paid, discounted = _paid_and_discounted(document.payments)
        open_amount = document.open_amount if document.open_amount is not None else document.total_amount - paid
        overdue_days = (
            max((today - document.due_date).days, 0) if document.due_date is not None and open_amount > 0 else 0
        )
        if overdue_only and overdue_days <= 0:
            continue
        rule = _discount_rule(_configuration_for(document, issued, fallback))
        items.append(
            OpenItemRead(
                document_id=document.id,
                document_number=document.number,
                document_type=document.document_type,
                business_profile_id=document.business_profile_id,
                customer_id=document.customer_id,
                customer_name=names.get(document.id),
                issue_date=document.issue_date,
                due_date=document.due_date,
                currency=document.currency,
                total_amount=document.total_amount,
                paid_amount=paid,
                discount_total=discounted,
                open_amount=open_amount,
                payment_status=document.payment_status,
                overdue_days=overdue_days,
                discount=_discount_hint(document, rule, today),
            )
        )
    items.sort(key=lambda item: (item.due_date or date.max, item.document_id))
    return OpenItemsResponse(
        as_of=today,
        item_count=len(items),
        totals=_totals(items),
        items=items,
    )


def _totals(items: list[OpenItemRead]) -> list[OpenItemsTotals]:
    grouped: dict[str, list[OpenItemRead]] = defaultdict(list)
    for item in items:
        grouped[item.currency].append(item)
    return [
        OpenItemsTotals(
            currency=currency,
            item_count=len(entries),
            overdue_count=sum(1 for entry in entries if entry.overdue_days > 0),
            open_amount=sum((entry.open_amount for entry in entries), _ZERO),
            overdue_amount=sum((entry.open_amount for entry in entries if entry.overdue_days > 0), _ZERO),
        )
        for currency, entries in sorted(grouped.items())
    ]


def summarise_by_customer(
    items: list[OpenItemRead],
    customer_names: Mapping[int, str] | None = None,
) -> list[CustomerOpenItemsRead]:
    """Group open items per customer and currency, so a customer file adds up.

    A renamed customer keeps one balance: an identified customer is grouped by
    its id, never by the name frozen in an individual invoice, and the name is
    taken from the current customer record. Documents without a customer fall
    back to their own recipient name so unrelated invoices stay apart.
    """
    names = customer_names or {}
    grouped: dict[tuple[int | None, str | None, str], list[OpenItemRead]] = defaultdict(list)
    for item in items:
        # The name is part of the key only when there is no customer id to use.
        name_key = item.customer_name if item.customer_id is None else None
        grouped[(item.customer_id, name_key, item.currency)].append(item)
    summaries = [
        CustomerOpenItemsRead(
            customer_id=customer_id,
            customer_name=(names.get(customer_id) if customer_id is not None else name_key)
            or next((entry.customer_name for entry in entries if entry.customer_name), None),
            currency=currency,
            item_count=len(entries),
            overdue_count=sum(1 for entry in entries if entry.overdue_days > 0),
            open_amount=sum((entry.open_amount for entry in entries), _ZERO),
            overdue_amount=sum((entry.open_amount for entry in entries if entry.overdue_days > 0), _ZERO),
        )
        for (customer_id, name_key, currency), entries in grouped.items()
    ]
    summaries.sort(key=lambda entry: (-entry.open_amount, entry.customer_name or ""))
    return summaries


async def customer_open_items(
    session: AsyncSession,
    *,
    as_of: date | None = None,
    business_profile_id: int | None = None,
    customer_id: int | None = None,
    currency: str | None = None,
    overdue_only: bool = False,
) -> list[CustomerOpenItemsRead]:
    """Return the open items added up per customer, with their current names."""
    response = await collect_open_items(
        session,
        as_of=as_of,
        business_profile_id=business_profile_id,
        customer_id=customer_id,
        currency=currency,
        overdue_only=overdue_only,
    )
    ids = {item.customer_id for item in response.items if item.customer_id is not None}
    names: dict[int, str] = {}
    if ids:
        rows = await session.execute(select(Customer.id, Customer.display_name).where(Customer.id.in_(ids)))
        names.update(dict(rows.tuples().all()))
    return summarise_by_customer(response.items, names)


__all__ = [
    "OPEN_ITEM_STATUSES",
    "collect_open_items",
    "customer_open_items",
    "summarise_by_customer",
]
