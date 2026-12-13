"""Resolve the queue's plate-clear requirement for each printer."""

_overrides: dict[int, bool] = {}


def set_override(printer_id: int, requirement: bool | None) -> None:
    if requirement is None:
        _overrides.pop(printer_id, None)
    else:
        _overrides[printer_id] = requirement


def load_overrides(requirements: dict[int, bool]) -> None:
    _overrides.clear()
    _overrides.update(requirements)


def applies(printer_id: int, app_requirement: bool) -> bool:
    return _overrides.get(printer_id, app_requirement)
