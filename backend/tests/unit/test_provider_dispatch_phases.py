"""Keep the dispatch phase sets aligned with the frozen index predicate."""

from backend.app.models.provider_dispatch import ACTIVE_DISPATCH_PHASES, DispatchPhase


def test_active_dispatch_phases_cover_every_phase_that_is_not_terminal():
    """Widening the enum without the tuple (or the reverse) would block the wrong rows."""
    terminal = {
        DispatchPhase.NOT_STARTED,
        DispatchPhase.COMPLETED,
        DispatchPhase.FAILED,
        DispatchPhase.CANCELLED,
        DispatchPhase.RESOLVED,
    }
    assert set(ACTIVE_DISPATCH_PHASES) == set(DispatchPhase) - terminal
    assert set(ACTIVE_DISPATCH_PHASES) | terminal == set(DispatchPhase)
