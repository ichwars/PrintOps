"""Batch invoices: several orders of one customer on a single draft (#641).

The billable content of an order is its ``accepted_snapshot`` — what the
customer actually accepted — so a batch invoice is a projection of that
snapshot and not a fresh calculation. Every projected line keeps the order it
came from in ``source_data``; that is what lets the finished document prove the
individual positions survived the merge.

An order whose snapshot cannot produce a position is reported with a reason
instead of silently disappearing from the candidate list: a customer asking why
order 4711 is missing gets an answer, not a shrug.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.business_profile import BusinessProfile
from backend.app.models.commerce import CustomerOrder
from backend.app.models.customer import Customer
from backend.app.schemas.commercial_document import CommercialDocumentDraft, CommercialDocumentLineDraft
from backend.app.schemas.customer_file import (
    BatchInvoiceCandidate,
    BatchInvoiceCreate,
    BatchInvoiceDraftResponse,
    BatchInvoiceLine,
    BatchInvoicePreviewResponse,
    BatchInvoiceSkipReason,
)
from backend.app.services import commercial_documents
from backend.app.services.document_tax import round_money
from backend.app.services.order_errors import ResourceInUseError, ResourceNotFoundError

# The candidate list is a working surface, not an export. Older orders beyond
# this cap are left out and the response says so instead of pretending the list
# is complete.
CANDIDATE_CAP = 200

_BILLABLE_ORDER_STATUS = "active"
_MAX_RATE = Decimal("100")
# ``CommercialDocumentLineDraft.description`` tops out at 2000 characters while
# a calculation line allows 10000; a position that does not fit is reported
# instead of raising on the way into the document.
_MAX_DESCRIPTION = 2000
_PRICE_STEP = Decimal("0.000001")
# UNTDID 5305 the way ``offers.create_offer`` already writes it: a charged rate
# is standard rated, no charged rate is exempt rather than zero rated.
_STANDARD_TAX_CATEGORY = "S"
_EXEMPT_TAX_CATEGORY = "E"
_FALLBACK_UNIT = "C62"
_FALLBACK_LANGUAGE = "en"
_FALLBACK_CURRENCY = "EUR"


@dataclass(frozen=True)
class _OrderProjection:
    """One order reduced to what the draft would take from it."""

    order_id: int
    order_number: str
    ordered_on: date
    business_profile_id: int
    currency: str
    lines: tuple[BatchInvoiceLine, ...]
    reason: BatchInvoiceSkipReason | None

    @property
    def net_amount(self) -> Decimal:
        return sum((line.net_amount for line in self.lines), Decimal("0.00"))

    def rejected(self, reason: BatchInvoiceSkipReason) -> _OrderProjection:
        return _OrderProjection(
            order_id=self.order_id,
            order_number=self.order_number,
            ordered_on=self.ordered_on,
            business_profile_id=self.business_profile_id,
            currency=self.currency,
            lines=self.lines,
            reason=reason,
        )

    def as_candidate(self) -> BatchInvoiceCandidate:
        return BatchInvoiceCandidate(
            order_id=self.order_id,
            order_number=self.order_number,
            ordered_on=self.ordered_on,
            net_amount=self.net_amount,
            currency=self.currency,
            billable=self.reason is None,
            reason=self.reason,
            # A rejected order contributes no position, so it must not suggest
            # any either.
            lines=[] if self.reason is not None else list(self.lines),
        )


def _decimal(value: object) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return amount if amount.is_finite() else None


def _as_date(value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.today()


def _snapshot_dict(snapshot: object) -> dict:
    return cast("dict[str, Any]", snapshot) if isinstance(snapshot, dict) else {}


def _calculation_dict(snapshot: dict) -> dict:
    calculation = snapshot.get("calculation")
    return cast("dict[str, Any]", calculation) if isinstance(calculation, dict) else {}


def _preferred_variant(snapshot: dict) -> dict | None:
    """The preferred variant, else the first one — the same choice the UI shows."""

    variants = snapshot.get("variants")
    if not isinstance(variants, list):
        return None
    candidates = [cast("dict[str, Any]", item) for item in variants if isinstance(item, dict)]
    for variant in candidates:
        if variant.get("is_preferred") is True:
            return variant
    return candidates[0] if candidates else None


def _tax_rate(snapshot: dict, profile: BusinessProfile | None) -> Decimal:
    """Rate for this order in percent, the snapshot's own override first.

    ``commercial_overrides.tax_rate`` is stored as a fraction (0 .. < 1) while
    the profile's ``default_tax_rate`` is already a percentage. Only a profile
    in ``tax_mode='standard'`` charges anything; ``exempt`` and ``none`` mean
    zero, which is also what an order without any override inherits.
    """

    overrides = _calculation_dict(snapshot).get("commercial_overrides")
    if isinstance(overrides, dict):
        raw = _decimal(overrides.get("tax_rate"))
        if raw is not None:
            return round_money(min(max(raw * _MAX_RATE, Decimal("0")), _MAX_RATE))
    if profile is None or profile.tax_mode != "standard":
        return Decimal("0.00")
    rate = _decimal(profile.default_tax_rate)
    if rate is None:
        return Decimal("0.00")
    return round_money(min(max(rate, Decimal("0")), _MAX_RATE))


def _account_currency(customer: Customer, business_profile_id: int) -> str | None:
    """The currency agreed with this customer for that business profile."""

    for account in customer.accounts:
        if account.business_profile_id != business_profile_id:
            continue
        value = account.preferred_currency.strip().upper() if account.preferred_currency else ""
        if value:
            return value
    return None


def _currency(
    snapshot: dict,
    profile: BusinessProfile | None,
    customer: Customer,
    business_profile_id: int,
) -> str:
    agreed = _calculation_dict(snapshot).get("currency")
    if isinstance(agreed, str) and agreed.strip():
        return agreed.strip().upper()
    fallbacks = (_account_currency(customer, business_profile_id), profile.default_currency if profile else None)
    for value in fallbacks:
        if isinstance(value, str) and value.strip():
            return value.strip().upper()
    return _FALLBACK_CURRENCY


def _accepted_total(snapshot: dict) -> Decimal | None:
    """The net amount the customer actually accepted for this order.

    ``offers.create_offer`` freezes ``CalculationRevision.selling_price`` into
    the snapshot's ``revision`` block, and that single figure is the accepted
    price of the whole variant: production cost, margin and discount are all
    already inside it. The variant's own lines are the itemisation, not the
    price, so they have to add up to this amount. A snapshot without the block
    predates that flow and offers no such figure.
    """

    revision = snapshot.get("revision")
    if not isinstance(revision, dict):
        return None
    total = _decimal(revision.get("selling_price"))
    if total is None or total <= 0:
        return None
    return round_money(total)


def _allocate(total: Decimal, weights: list[Decimal]) -> list[Decimal]:
    """Split ``total`` over the positions by weight, exact to the cent.

    The last position absorbs the rounding remainder, so the positions always
    add up to the accepted amount instead of drifting a cent away from it.
    """

    summed = sum(weights, Decimal("0"))
    if summed <= 0:
        return [Decimal("0.00")] * len(weights)
    amounts: list[Decimal] = []
    remaining = total
    for index, weight in enumerate(weights):
        if index == len(weights) - 1:
            amount = remaining
        else:
            amount = round_money(total * weight / summed)
        remaining -= amount
        amounts.append(amount)
    return amounts


def _project_lines(
    snapshot: dict,
    *,
    order: CustomerOrder,
    tax_rate: Decimal,
) -> tuple[tuple[BatchInvoiceLine, ...], BatchInvoiceSkipReason | None]:
    """Turn the accepted snapshot into document lines, or name what blocks it."""

    variant = _preferred_variant(snapshot)
    if variant is None:
        return (), "no_accepted_variant"
    raw_lines = variant.get("lines")
    entries = (
        [cast("dict[str, Any]", item) for item in raw_lines if isinstance(item, dict)]
        if isinstance(raw_lines, list)
        else []
    )
    if not entries:
        return (), "no_lines"

    descriptions: list[str] = []
    quantities: list[Decimal] = []
    prices: list[Decimal] = []
    unit_codes: list[str] = []
    for entry in entries:
        description = entry.get("description")
        if not isinstance(description, str) or not description.strip():
            return (), "no_lines"
        if len(description.strip()) > _MAX_DESCRIPTION:
            return (), "description_too_long"
        unit_price = _decimal(entry.get("unit_price"))
        quantity = _decimal(entry.get("quantity"))
        if unit_price is None or quantity is None:
            # An unpriced line cannot be billed, and billing it at zero would
            # quietly hand the work away.
            return (), "missing_unit_price"
        unit_code = entry.get("unit_code")
        descriptions.append(description.strip())
        quantities.append(quantity)
        prices.append(unit_price)
        unit_codes.append(unit_code.strip() if isinstance(unit_code, str) and unit_code.strip() else _FALLBACK_UNIT)

    amounts = [round_money(quantity * price) for quantity, price in zip(quantities, prices, strict=True)]
    accepted = _accepted_total(snapshot)
    if accepted is not None and accepted != sum(amounts, Decimal("0.00")):
        # Keep the itemisation, but price it at what the customer accepted.
        amounts = _allocate(accepted, amounts)

    category = _STANDARD_TAX_CATEGORY if tax_rate > 0 else _EXEMPT_TAX_CATEGORY
    projected: list[BatchInvoiceLine] = []
    for position, (description, quantity, unit_code, amount) in enumerate(
        zip(descriptions, quantities, unit_codes, amounts, strict=True),
        start=1,
    ):
        projected.append(
            BatchInvoiceLine(
                position=position,
                description=description,
                quantity=quantity,
                unit_code=unit_code,
                unit_price=(amount / quantity).quantize(_PRICE_STEP) if quantity > 0 else Decimal("0.00"),
                net_amount=amount,
                tax_category_code=category,
                tax_rate=tax_rate,
                order_id=order.id,
                order_number=order.number,
            )
        )
    return tuple(projected), None


def _projection(
    order: CustomerOrder,
    snapshot: dict,
    profile: BusinessProfile | None,
    customer: Customer,
) -> _OrderProjection:
    tax_rate = _tax_rate(snapshot, profile)
    lines: tuple[BatchInvoiceLine, ...] = ()
    reason: BatchInvoiceSkipReason | None = None
    if order.status != _BILLABLE_ORDER_STATUS:
        reason = "cancelled_order"
    else:
        lines, reason = _project_lines(snapshot, order=order, tax_rate=tax_rate)
    return _OrderProjection(
        order_id=order.id,
        order_number=order.number,
        ordered_on=_as_date(order.created_at),
        business_profile_id=order.business_profile_id,
        currency=_currency(snapshot, profile, customer, order.business_profile_id),
        lines=lines,
        reason=reason,
    )


async def _load_orders(
    session: AsyncSession,
    customer_id: int,
    *,
    order_ids: list[int] | None = None,
) -> tuple[list[CustomerOrder], bool]:
    """Orders of this customer, newest first, and whether the cap cut them off."""

    statement = select(CustomerOrder).where(CustomerOrder.customer_id == customer_id)
    if order_ids is not None:
        statement = statement.where(CustomerOrder.id.in_(order_ids)).order_by(CustomerOrder.id.desc())
        return list((await session.scalars(statement)).all()), False
    rows = list((await session.scalars(statement.order_by(CustomerOrder.id.desc()).limit(CANDIDATE_CAP + 1))).all())
    return rows[:CANDIDATE_CAP], len(rows) > CANDIDATE_CAP


async def _require_customer(session: AsyncSession, customer_id: int) -> Customer:
    customer = await session.get(Customer, customer_id)
    if customer is None:
        raise ResourceNotFoundError(f"Customer {customer_id} was not found")
    return customer


async def _project_orders(
    session: AsyncSession,
    customer: Customer,
    orders: list[CustomerOrder],
) -> list[_OrderProjection]:
    profile_ids = {order.business_profile_id for order in orders}
    profiles: dict[int, BusinessProfile] = {}
    if profile_ids:
        rows = (await session.scalars(select(BusinessProfile).where(BusinessProfile.id.in_(profile_ids)))).all()
        profiles = {profile.id: profile for profile in rows}
    return [
        _projection(order, _snapshot_dict(order.accepted_snapshot), profiles.get(order.business_profile_id), customer)
        for order in orders
    ]


def _anchor(projections: list[_OrderProjection]) -> _OrderProjection | None:
    """The newest order that can stand for the document as a whole.

    A commercial document carries exactly one business profile and one currency,
    so an order outside that frame cannot join it. Naming the frame from the
    list instead of hard-coding a profile keeps preview and create on one rule.
    """

    for projection in projections:
        if projection.reason is None:
            return projection
    return None


def _apply_frame(projections: list[_OrderProjection], anchor: _OrderProjection | None) -> list[_OrderProjection]:
    if anchor is None:
        return projections
    framed: list[_OrderProjection] = []
    for projection in projections:
        if projection.reason is not None:
            framed.append(projection)
        elif projection.business_profile_id != anchor.business_profile_id:
            framed.append(projection.rejected("different_business_profile"))
        elif projection.currency != anchor.currency:
            framed.append(projection.rejected("different_currency"))
        else:
            framed.append(projection)
    return framed


async def preview_batch_invoice(session: AsyncSession, customer_id: int) -> BatchInvoicePreviewResponse:
    """Every order of the customer with what it would contribute, and why not."""

    customer = await _require_customer(session, customer_id)
    orders, truncated = await _load_orders(session, customer_id)
    projections = await _project_orders(session, customer, orders)
    anchor = _anchor(projections)
    framed = _apply_frame(projections, anchor)
    billable = [projection for projection in framed if projection.reason is None]
    return BatchInvoicePreviewResponse(
        customer_id=customer_id,
        business_profile_id=anchor.business_profile_id if anchor is not None else None,
        currency=anchor.currency if anchor is not None else None,
        net_total=round_money(sum((projection.net_amount for projection in billable), Decimal("0.00"))),
        billable_count=len(billable),
        truncated=truncated,
        candidates=[projection.as_candidate() for projection in framed],
    )


def _document_language(customer: Customer) -> str:
    language = customer.preferred_locale.strip() if customer.preferred_locale else ""
    return language or _FALLBACK_LANGUAGE


def _draft_lines(projections: list[_OrderProjection]) -> tuple[CommercialDocumentLineDraft, ...]:
    """Re-number the chosen positions 1..n and keep each order in ``source_data``."""

    drafts: list[CommercialDocumentLineDraft] = []
    position = 0
    for projection in projections:
        for line in projection.lines:
            position += 1
            drafts.append(
                CommercialDocumentLineDraft(
                    position=position,
                    description=line.description,
                    quantity=line.quantity,
                    unit_code=line.unit_code,
                    unit_price=line.unit_price,
                    net_amount=line.net_amount,
                    tax_category_code=line.tax_category_code,
                    tax_rate=line.tax_rate,
                    line_kind="text",
                    source_data={
                        "order_id": projection.order_id,
                        "order_number": projection.order_number,
                        "batch_invoice_position": line.position,
                    },
                )
            )
    return tuple(drafts)


async def create_batch_invoice(
    session: AsyncSession,
    customer_id: int,
    data: BatchInvoiceCreate,
    *,
    actor_id: int | None,
) -> BatchInvoiceDraftResponse:
    """Build one draft invoice from the chosen orders and hand it to the flow.

    The document is created through ``commercial_documents.create_draft``, so
    numbering, validation and the audit trail stay exactly where they already
    were; this module only decides which positions go in.
    """

    customer = await _require_customer(session, customer_id)
    orders, _ = await _load_orders(session, customer_id, order_ids=data.order_ids)
    found = {order.id for order in orders}
    missing = sorted(order_id for order_id in data.order_ids if order_id not in found)
    if missing:
        # Another customer's order looks exactly like a missing one, on purpose:
        # neither is this customer's business.
        raise ResourceNotFoundError(f"Order {missing[0]} was not found for this customer")

    by_id = {order.id: order for order in orders}
    projections = await _project_orders(session, customer, [by_id[order_id] for order_id in data.order_ids])
    blocked = [projection for projection in projections if projection.reason is not None]
    if blocked:
        raise ResourceInUseError(f"Order {blocked[0].order_number} is not billable: {blocked[0].reason}")
    anchor = _anchor(projections)
    if anchor is None:
        raise ResourceInUseError("The chosen orders have no billable position")
    rejected = [projection for projection in _apply_frame(projections, anchor) if projection.reason is not None]
    if rejected:
        raise ResourceInUseError(f"Order {rejected[0].order_number} is not billable: {rejected[0].reason}")

    lines = _draft_lines(projections)
    document = await commercial_documents.create_draft(
        session,
        CommercialDocumentDraft(
            document_type="invoice",
            business_profile_id=anchor.business_profile_id,
            customer_id=customer_id,
            language=_document_language(customer),
            currency=anchor.currency,
            lines=lines,
        ),
        actor_id=actor_id,
    )
    return BatchInvoiceDraftResponse(
        document_id=document.id,
        document_type=document.document_type,
        customer_id=document.customer_id,
        business_profile_id=document.business_profile_id,
        language=document.language,
        currency=document.currency,
        net_amount=document.subtotal_amount,
        tax_amount=document.tax_amount,
        total_amount=document.total_amount,
        line_count=len(lines),
        order_ids=list(data.order_ids),
        target_path=f"/orders/lexware?document={document.id}",
    )
