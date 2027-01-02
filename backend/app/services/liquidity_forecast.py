"""Liquidity forecast: when the money from the open items is expected to arrive.

The curve is derived from the open items on every call, never stored: an invoice
drops out of the forecast the moment its payment is recorded, so the plan cannot
drift from the documents it is made of. Three rules keep the numbers honest —
overdue money is not a future payment, so it stays in the first bucket as its own
figure; a customer with a payment history shifts the expected week but never the
amount owed; and different currencies are never added up.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.commercial_document import CommercialDocument, DocumentPayment
from backend.app.schemas.commercial_document import (
    LiquidityBucketRead,
    LiquidityCurrencyForecast,
    LiquidityForecastResponse,
    LiquidityPaymentShareRead,
    OpenItemRead,
)
from backend.app.services.open_items import collect_open_items

MIN_HORIZON_DAYS = 1
"""Shortest horizon a caller may ask for."""

MAX_HORIZON_DAYS = 730
"""Longest horizon a caller may ask for: two years, then the curve only guesses."""

DEFAULT_HORIZON_DAYS = 90
"""Days the curve looks ahead by default: one quarter."""

BUCKET_DAYS = 7
"""Width of one bucket. A week keeps a quarter at thirteen readable rows."""

SETTLED_PAYMENT_STATUSES = frozenset({"paid", "overpaid"})
"""Only a settled document says how late its customer pays; nothing else is evidence."""

BEHAVIOUR_SAMPLE_SIZE = 10
"""How many recently settled documents per customer feed the median."""

BEHAVIOUR_MIN_SAMPLES = 3
"""Fewer settled documents than this are noise, not a pattern, so the due date stays."""

_ZERO = Decimal("0.00")


def _window(as_of: date, horizon_days: int, bucket_days: int) -> list[tuple[date, date]]:
    """Split the horizon into consecutive half-open buckets, last one truncated."""
    window_end = as_of + timedelta(days=horizon_days)
    bounds: list[tuple[date, date]] = []
    start = as_of
    while start < window_end:
        end = min(start + timedelta(days=bucket_days), window_end)
        bounds.append((start, end))
        start = end
    return bounds


def _bucket_index(day: date, as_of: date, horizon_days: int, bucket_days: int) -> int | None:
    """Return the bucket a day falls into, or nothing when it is past the horizon."""
    if day < as_of:
        # Money that is already due has no predictable arrival, so it opens the curve.
        return 0
    offset = (day - as_of).days
    if offset >= horizon_days:
        return None
    return offset // bucket_days


def _median(values: list[int]) -> int:
    """Return the median of the sample; one outlier must not move the whole curve."""
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return round((ordered[middle - 1] + ordered[middle]) / 2)


def _wanted_customer_ids(items: list[OpenItemRead]) -> list[int]:
    """Return the distinct customers of the open items, in a stable order."""
    seen: dict[int, None] = {}
    for item in items:
        if item.customer_id is not None:
            seen[item.customer_id] = None
    return list(seen)


async def _payment_delays(
    session: AsyncSession,
    customer_ids: list[int],
    *,
    business_profile_id: int | None,
) -> dict[int, int]:
    """Return, per customer, the median days between due date and settlement.

    A payment settles a document on the day of its last recorded payment, so that
    date is what counts — not the first instalment. The newest settled documents
    win, because a customer who tightened their payment behaviour should not be
    held to what they did two years ago.
    """
    if not customer_ids:
        return {}
    settled_on = func.max(DocumentPayment.paid_at)
    statement = (
        select(CommercialDocument.customer_id, CommercialDocument.due_date, settled_on)
        .join(DocumentPayment, DocumentPayment.document_id == CommercialDocument.id)
        .where(CommercialDocument.customer_id.in_(customer_ids))
        .where(CommercialDocument.due_date.is_not(None))
        .where(CommercialDocument.payment_status.in_(tuple(SETTLED_PAYMENT_STATUSES)))
        .group_by(CommercialDocument.customer_id, CommercialDocument.id, CommercialDocument.due_date)
        .order_by(settled_on.desc())
    )
    if business_profile_id is not None:
        statement = statement.where(CommercialDocument.business_profile_id == business_profile_id)
    samples: dict[int, list[int]] = defaultdict(list)
    for customer_id, due_date, paid_on in (await session.execute(statement)).all():
        if customer_id is None or due_date is None or paid_on is None:
            continue
        if len(samples[customer_id]) >= BEHAVIOUR_SAMPLE_SIZE:
            continue
        samples[customer_id].append((paid_on - due_date).days)
    return {
        customer_id: _median(delays) for customer_id, delays in samples.items() if len(delays) >= BEHAVIOUR_MIN_SAMPLES
    }


def _forecast_for_currency(
    currency: str,
    items: list[OpenItemRead],
    *,
    as_of: date,
    horizon_days: int,
    bucket_days: int,
    include_payments: bool,
    delays: dict[int, int],
) -> LiquidityCurrencyForecast:
    """Bucket the open items of one currency and add up what each bucket expects."""
    bounds = _window(as_of, horizon_days, bucket_days)
    amounts = [_ZERO] * len(bounds)
    counts = [0] * len(bounds)
    overdue_amounts = [_ZERO] * len(bounds)
    shifted_counts = [0] * len(bounds)
    overdue_total = _ZERO
    overdue_count = 0
    overdue_in_curve = _ZERO
    overdue_beyond = _ZERO
    within_horizon = _ZERO
    beyond_horizon = _ZERO
    undated_total = _ZERO
    undated_count = 0
    counted = 0
    shifted = 0
    paid_total = _ZERO
    discount_total = _ZERO

    for item in items:
        paid_total += item.paid_amount
        discount_total += item.discount_total
        amount = item.open_amount
        if amount <= _ZERO:
            # A settled item owes nothing and therefore expects nothing.
            continue
        counted += 1
        if item.due_date is None:
            undated_total += amount
            undated_count += 1
            continue
        is_overdue = item.due_date < as_of
        if is_overdue:
            overdue_total += amount
            overdue_count += 1
        expected = item.due_date
        delay = delays.get(item.customer_id) if item.customer_id is not None else None
        if delay:
            # Experience moves the week, never the amount: the customer still owes it.
            expected = item.due_date + timedelta(days=delay)
            shifted += 1
        index = _bucket_index(expected, as_of, horizon_days, bucket_days)
        if index is None:
            beyond_horizon += amount
            if is_overdue:
                overdue_beyond += amount
            continue
        amounts[index] += amount
        counts[index] += 1
        if expected != item.due_date:
            shifted_counts[index] += 1
        if is_overdue:
            overdue_amounts[index] += amount
            overdue_in_curve += amount
        else:
            within_horizon += amount

    buckets = [
        LiquidityBucketRead(
            index=index,
            start_date=start,
            end_date=end - timedelta(days=1),
            item_count=counts[index],
            open_amount=amounts[index],
            overdue_amount=overdue_amounts[index],
            shifted_item_count=shifted_counts[index],
        )
        for index, (start, end) in enumerate(bounds)
    ]
    payments = (
        LiquidityPaymentShareRead(paid_amount=paid_total, discount_total=discount_total) if include_payments else None
    )
    return LiquidityCurrencyForecast(
        currency=currency,
        item_count=counted,
        open_total=overdue_in_curve + within_horizon + beyond_horizon + undated_total,
        overdue_total=overdue_total,
        overdue_item_count=overdue_count,
        overdue_within_horizon=overdue_in_curve,
        overdue_beyond_horizon=overdue_beyond,
        expected_within_horizon=within_horizon,
        expected_beyond_horizon=beyond_horizon,
        no_due_date_total=undated_total,
        no_due_date_count=undated_count,
        payment_behaviour_applied=shifted > 0,
        shifted_item_count=shifted,
        payments=payments,
        buckets=buckets,
    )


async def build_liquidity_forecast(
    session: AsyncSession,
    *,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    bucket_days: int = BUCKET_DAYS,
    business_profile_id: int | None = None,
    currency: str | None = None,
    as_of: date | None = None,
    include_payments: bool = False,
) -> LiquidityForecastResponse:
    """Return the expected payment curve of every currency that still owes money.

    ``include_payments`` decides two things: whether the payment shares are
    reported, and whether the payment history may be read at all. A delay derived
    from settlements is itself payment data, so without the permission the curve
    falls back to the due dates instead of quietly shifting money around.
    """
    if not MIN_HORIZON_DAYS <= horizon_days <= MAX_HORIZON_DAYS:
        raise ValueError(f"horizon_days must be {MIN_HORIZON_DAYS}..{MAX_HORIZON_DAYS}, got {horizon_days}")
    if bucket_days < 1:
        raise ValueError(f"bucket_days must be positive, got {bucket_days}")
    open_items = await collect_open_items(
        session,
        as_of=as_of,
        business_profile_id=business_profile_id,
        currency=currency,
    )
    delays: dict[int, int] = {}
    if include_payments:
        delays = await _payment_delays(
            session,
            _wanted_customer_ids(open_items.items),
            business_profile_id=business_profile_id,
        )
    today = open_items.as_of
    grouped: dict[str, list[OpenItemRead]] = defaultdict(list)
    for item in open_items.items:
        grouped[item.currency].append(item)
    forecasts = [
        _forecast_for_currency(
            entry_currency,
            entries,
            as_of=today,
            horizon_days=horizon_days,
            bucket_days=bucket_days,
            include_payments=include_payments,
            delays=delays,
        )
        for entry_currency, entries in sorted(grouped.items())
    ]
    return LiquidityForecastResponse(
        as_of=today,
        horizon_days=horizon_days,
        bucket_days=bucket_days,
        payments_included=include_payments,
        item_count=sum(entry.item_count for entry in forecasts),
        currencies=forecasts,
    )


__all__ = [
    "BEHAVIOUR_MIN_SAMPLES",
    "BEHAVIOUR_SAMPLE_SIZE",
    "BUCKET_DAYS",
    "DEFAULT_HORIZON_DAYS",
    "MAX_HORIZON_DAYS",
    "MIN_HORIZON_DAYS",
    "SETTLED_PAYMENT_STATUSES",
    "build_liquidity_forecast",
]
