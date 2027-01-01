"""The remain% fallback never books more than the run was sliced for (#627).

The rule is one function, so it is pinned here directly: without an estimate the
reading stays as the printer reported it, with one it may only fill the rest of
the estimate, and a spent estimate allows nothing at all.
"""

import pytest

from backend.app.services.usage_fallback import MIN_CHARGE_GRAMS, cap_against_estimate

pytestmark = [pytest.mark.unit]


class TestTheFallbackCeiling:
    def test_an_unknown_estimate_leaves_the_reading_alone(self):
        assert cap_against_estimate(None, 0.0, 42.0) == 42.0
        assert cap_against_estimate(0.0, 0.0, 42.0) == 42.0

    def test_a_spent_estimate_books_nothing_more(self):
        assert cap_against_estimate(293.6, 293.6, 134.9) is None
        assert cap_against_estimate(293.6, 400.0, 5.0) is None

    def test_the_rest_of_the_estimate_is_still_available(self):
        assert cap_against_estimate(293.6, 117.4, 100.0) == 100.0

    def test_a_charge_larger_than_the_headroom_is_trimmed_to_it(self):
        assert cap_against_estimate(293.6, 250.0, 134.9) == pytest.approx(43.6)

    def test_a_sliver_below_the_minimum_counts_as_nothing(self):
        headroom = MIN_CHARGE_GRAMS / 2
        assert cap_against_estimate(100.0, 100.0 - headroom, 5.0) is None
