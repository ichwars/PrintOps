"""Liquidity forecast: when the money from the open items is expected to arrive.

The curve is derived from the open items on every call, never stored: an invoice
drops out of the forecast the moment its payment is recorded, so the plan cannot
drift from the documents it is made of. Two rules keep the numbers honest —
overdue money is not a future payment, so it stays in the first bucket as its own
figure, and different currencies are never added up.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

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


def _bucket_index(due_date: date, as_of: date, horizon_days: int, bucket_days: int) -> int | None:
    """Return the bucket a due date falls into, or nothing when it is past the horizon."""
    if due_date < as_of:
        # Overdue money has no predictable arrival, so it opens the curve.
        return 0
    offset = (due_date - as_of).days
    if offset >= horizon_days:
        return None
    return offset // bucket_days


def _forecast_for_currency(
    currency: str,
    items: list[OpenItemRead],
    *,
    as_of: date,
    horizon_days: int,
    bucket_days: int,
    include_payments: bool,
) -> LiquidityCurrencyForecast:
    """Bucket the open items of one currency and add up what each bucket expects."""
    bounds = _window(as_of, horizon_days, bucket_days)
    amounts = [_ZERO] * len(bounds)
    counts = [0] * len(bounds)
    overdue_amounts = [_ZERO] * len(bounds)
    overdue_total = _ZERO
    overdue_count = 0
    within_horizon = _ZERO
    beyond_horizon = _ZERO
    undated_total = _ZERO
    undated_count = 0
    counted = 0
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
        index = _bucket_index(item.due_date, as_of, horizon_days, bucket_days)
        if index is None:
            beyond_horizon += amount
            continue
        amounts[index] += amount
        counts[index] += 1
        if item.due_date < as_of:
            overdue_amounts[index] += amount
            overdue_total += amount
            overdue_count += 1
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
        )
        for index, (start, end) in enumerate(bounds)
    ]
    payments = (
        LiquidityPaymentShareRead(paid_amount=paid_total, discount_total=discount_total) if include_payments else None
    )
    return LiquidityCurrencyForecast(
        currency=currency,
        item_count=counted,
        open_total=overdue_total + within_horizon + beyond_horizon + undated_total,
        overdue_total=overdue_total,
        overdue_item_count=overdue_count,
        expected_within_horizon=within_horizon,
        expected_beyond_horizon=beyond_horizon,
        no_due_date_total=undated_total,
        no_due_date_count=undated_count,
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

    ``include_payments`` only decides whether the payment shares are reported; the
    curve itself needs nothing a payment permission would gate, because every
    figure here is an expectation about the remaining open amount.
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
    "BUCKET_DAYS",
    "DEFAULT_HORIZON_DAYS",
    "MAX_HORIZON_DAYS",
    "MIN_HORIZON_DAYS",
    "build_liquidity_forecast",
]
