"""Rounding rules for tax amounts on commercial documents.

EN 16931 declares one tax amount per tax category and rate, so the stored total
must be the sum of the rounded group amounts. Rounding the sum of all lines
instead drifts from the e-invoice by a cent at half-cent boundaries.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal

MONEY = Decimal("0.01")


def round_money(value: Decimal) -> Decimal:
    """Round a money amount to cents half up."""
    return value.quantize(MONEY, rounding=ROUND_HALF_UP)


def tax_total(lines: Iterable[tuple[str, Decimal, Decimal]]) -> Decimal:
    """Sum the tax of ``(tax_category_code, tax_rate, net_amount)`` lines.

    Taxes are grouped by tax category and rate, each group is rounded to cents
    half up, and only the rounded group amounts are added up.
    """
    grouped: dict[tuple[str, Decimal], Decimal] = {}
    for category_code, rate, net_amount in lines:
        key = (category_code, rate)
        grouped[key] = grouped.get(key, Decimal("0.00")) + net_amount
    return round_money(
        sum((round_money(net * rate / Decimal("100")) for (_, rate), net in grouped.items()), Decimal("0.00"))
    )
