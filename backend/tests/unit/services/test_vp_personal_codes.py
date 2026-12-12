"""Role and printer-scope checks for personal virtual-printer sessions."""

import pytest

from backend.app.core.permissions import Permission
from backend.app.models.group import Group
from backend.app.models.user import User
from backend.app.models.virtual_printer import VirtualPrinter
from backend.app.services.virtual_printer.personal_codes import can_use_personal_vp


def _user(permissions, printer_ids=None, *, active=True):
    return User(
        id=1,
        role="user",
        username="slicer-owner",
        is_active=active,
        allowed_printer_ids=printer_ids,
        groups=[Group(name="Slicer fixture", permissions=[permission.value for permission in permissions])],
    )


@pytest.mark.parametrize(
    ("mode", "permissions", "allowed"),
    [
        ("archive", [Permission.ARCHIVES_CREATE], True),
        ("immediate", [Permission.ARCHIVES_CREATE], True),
        ("archive", [Permission.LIBRARY_UPLOAD], False),
        ("review", [Permission.LIBRARY_UPLOAD], True),
        ("queue", [Permission.QUEUE_CREATE], False),
        ("queue", [Permission.LIBRARY_UPLOAD], False),
        ("print_queue", [Permission.LIBRARY_UPLOAD, Permission.QUEUE_CREATE], True),
        ("proxy", [Permission.LIBRARY_UPLOAD, Permission.QUEUE_CREATE], False),
        ("unknown", [Permission.LIBRARY_UPLOAD, Permission.QUEUE_CREATE], False),
    ],
)
def test_permissions_follow_destination(mode, permissions, allowed):
    assert can_use_personal_vp(_user(permissions), VirtualPrinter(mode=mode, enabled=True)) is allowed


@pytest.mark.parametrize(
    ("printer_ids", "target_id", "active", "enabled", "allowed"),
    [
        (None, 42, True, True, True),
        ([42], 42, True, True, True),
        ([41], 42, True, True, False),
        ([], 42, True, True, False),
        ([], None, True, True, False),
        ([42], None, True, True, True),
        (None, None, False, True, False),
        (None, None, True, False, False),
    ],
)
def test_personal_code_keeps_its_account_printer_scope(printer_ids, target_id, active, enabled, allowed):
    user = _user([Permission.LIBRARY_UPLOAD, Permission.QUEUE_CREATE], printer_ids, active=active)
    printer = VirtualPrinter(mode="queue", enabled=enabled, target_printer_id=target_id)
    assert can_use_personal_vp(user, printer) is allowed
