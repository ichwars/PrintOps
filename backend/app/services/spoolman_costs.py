"""Spoolman price semantics and durable archive-cost provenance."""

from __future__ import annotations

import math

from backend.app.services.spoolman_weights import spoolman_net_weight

SPOOLMAN_COST_SOURCE_KEY = "cost_source"
SPOOLMAN_COST_SOURCE = "spoolman"


def positive_finite_number(value) -> float | None:
    """Return a positive finite float while rejecting bools and invalid input."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def nonnegative_finite_number(value) -> float | None:
    """Return a finite float greater than or equal to zero."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def spoolman_full_price_from_cost_per_kg(cost_per_kg, filament_weight) -> float | None:
    """Convert PrintOps' per-kilogram input to Spoolman's full-spool price."""
    rate = nonnegative_finite_number(cost_per_kg)
    weight = positive_finite_number(filament_weight)
    if rate is None or weight is None:
        return None
    price = rate * (weight / 1000.0)
    return price if math.isfinite(price) else None


def cost_per_kg_from_spoolman_full_price(price, filament_weight) -> float | None:
    """Convert Spoolman's full-spool price to PrintOps' per-kilogram contract."""
    full_price = nonnegative_finite_number(price)
    weight = positive_finite_number(filament_weight)
    if full_price is None or weight is None:
        return None
    rate = full_price * (1000.0 / weight)
    return rate if math.isfinite(rate) else None


def spoolman_usage_cost(spool: dict | None, grams_used) -> float | None:
    """Price consumed grams using Spoolman's full-spool price and net weight."""
    grams = positive_finite_number(grams_used)
    if not isinstance(spool, dict) or grams is None:
        return None
    filament = spool.get("filament")
    if not isinstance(filament, dict):
        filament = {}

    price = nonnegative_finite_number(spool.get("price"))
    weight = positive_finite_number(spoolman_net_weight(spool))
    if price is None:
        price = nonnegative_finite_number(filament.get("price"))
        weight = positive_finite_number(filament.get("weight"))
    if price == 0:
        return 0.0  # free filament costs nothing whatever it weighs
    if price is None or weight is None:
        return None

    cost = grams * (price / weight)
    return cost if math.isfinite(cost) else None


def resolve_print_log_cost(
    spoolman_run_cost: float | None,
    usage_results: list[dict],
    status: str,
    archive_cost: float | None,
    print_grams: float | None = None,
) -> float | None:
    """Choose this run's measured cost before falling back to the archive estimate."""
    measured_cost = nonnegative_finite_number(spoolman_run_cost)
    if measured_cost is not None:
        return measured_cost
    costs = [nonnegative_finite_number(result.get("cost")) for result in usage_results]
    usage_cost = nonnegative_finite_number(sum(cost or 0.0 for cost in costs))
    if usage_cost is not None and usage_cost > 0:
        return usage_cost
    # 0 is this run's cost only when every row is free and, for a completed
    # print, no grams are left that the archive prices at the default rate.
    tracked_grams = sum(result.get("weight_used") or 0.0 for result in usage_results)
    covered = status != "completed" or (print_grams or 0.0) - tracked_grams < 0.1
    if usage_cost is not None and costs and None not in costs and covered:
        return 0.0
    return nonnegative_finite_number(archive_cost) if status == "completed" else None


def has_spoolman_actual_cost(archive) -> bool:
    """Return whether an archive cost was measured from charged Spoolman spools."""
    extra_data = getattr(archive, "extra_data", None)
    return isinstance(extra_data, dict) and extra_data.get(SPOOLMAN_COST_SOURCE_KEY) == SPOOLMAN_COST_SOURCE


def mark_spoolman_actual_cost(archive) -> bool:
    """Persist the Spoolman cost source without discarding other archive metadata."""
    if has_spoolman_actual_cost(archive):
        return False
    extra_data = getattr(archive, "extra_data", None)
    archive.extra_data = {
        **(extra_data if isinstance(extra_data, dict) else {}),
        SPOOLMAN_COST_SOURCE_KEY: SPOOLMAN_COST_SOURCE,
    }
    return True


def without_spoolman_actual_cost(extra_data) -> dict:
    """Copy metadata without provenance that belongs only to the printed source."""
    copied = dict(extra_data) if isinstance(extra_data, dict) else {}
    if copied.get(SPOOLMAN_COST_SOURCE_KEY) == SPOOLMAN_COST_SOURCE:
        copied.pop(SPOOLMAN_COST_SOURCE_KEY)
    return copied
