"""Queueing and starting are two rights, not one (#625).

A job created with `queue:create` used to be dispatchable immediately, so anyone
who could queue could send an unreviewed job straight to a machine. Without
`queue:start_unreviewed` a job now arrives staged and waits for someone who may
start it.
"""

from __future__ import annotations

import zipfile

import pytest
from sqlalchemy import delete, select

from backend.app.core.config import settings
from backend.app.core.database import seed_default_groups
from backend.app.core.permissions import ALL_PERMISSIONS, PERMISSION_CATEGORIES, Permission
from backend.app.models.group import Group
from backend.app.models.settings import Settings
from backend.app.services.queue_review import may_start_queue_item, queue_review_required_for

pytestmark = pytest.mark.integration


class _User:
    def __init__(self, *permissions: str) -> None:
        self.id = 1
        self.permissions = set(permissions)

    def has_permission(self, permission: str) -> bool:
        return permission in self.permissions


def test_the_permission_exists_and_is_offered_in_the_ui():
    assert Permission.QUEUE_START_UNREVIEWED.value == "queue:start_unreviewed"
    assert "queue:start_unreviewed" in ALL_PERMISSIONS
    offered = {permission for permissions in PERMISSION_CATEGORIES.values() for permission in permissions}
    assert Permission.QUEUE_START_UNREVIEWED in offered


def test_an_installation_without_auth_has_no_reviewer():
    assert queue_review_required_for(None) is False
    assert may_start_queue_item(None, False, None) is True


def test_a_queuer_without_the_permission_waits_for_review():
    queuer = _User(Permission.QUEUE_CREATE.value, Permission.QUEUE_UPDATE_OWN.value)

    assert queue_review_required_for(queuer) is True
    # ... and may not lift the wait themselves.
    assert may_start_queue_item(queuer, False, queuer.id) is False


def test_the_permission_lets_a_job_skip_the_wait():
    starter = _User(Permission.QUEUE_CREATE.value, Permission.QUEUE_START_UNREVIEWED.value)

    assert queue_review_required_for(starter) is False
    assert may_start_queue_item(starter, False, starter.id) is True


def test_the_reviewer_does_not_wait_for_themselves():
    reviewer = _User(Permission.QUEUE_CREATE.value, Permission.QUEUE_UPDATE_ALL.value)

    assert queue_review_required_for(reviewer) is False
    assert may_start_queue_item(reviewer, True, 999) is True


def test_an_unowned_job_may_be_claimed_by_starting_it():
    starter = _User(Permission.QUEUE_CREATE.value, Permission.QUEUE_START_UNREVIEWED.value)

    # A virtual-printer upload has no owner yet.
    assert may_start_queue_item(starter, False, None) is True
    # Someone else's job stays out of reach.
    assert may_start_queue_item(starter, False, 4242) is False


@pytest.mark.asyncio
async def test_an_existing_group_keeps_printing_without_review(db_session):
    """The upgrade must not silently stage every job of an existing installation."""
    await db_session.execute(delete(Settings).where(Settings.key == "_backfill_625_start_unreviewed_permission_done"))
    custom = Group(name="Custom workshop", permissions=[Permission.QUEUE_CREATE.value])
    db_session.add(custom)
    await db_session.commit()

    await seed_default_groups()

    await db_session.refresh(custom)
    assert Permission.QUEUE_START_UNREVIEWED.value in custom.permissions
    assert (
        await db_session.scalar(
            select(Settings.value).where(Settings.key == "_backfill_625_start_unreviewed_permission_done")
        )
        == "true"
    )


@pytest.mark.asyncio
async def test_the_operators_group_may_start_what_it_queues(db_session):
    operators = await db_session.scalar(select(Group).where(Group.name == "Operators"))

    assert operators is not None
    assert Permission.QUEUE_START_UNREVIEWED.value in operators.permissions


@pytest.mark.asyncio
async def test_a_job_still_starts_immediately_with_auth_disabled(
    async_client, db_session, printer_factory, archive_factory, tmp_path, monkeypatch
):
    """A single-user installation has nothing to review; behaviour is unchanged."""
    printer = await printer_factory()
    source = tmp_path / "Bracket.3mf"
    with zipfile.ZipFile(source, "w") as sliced:
        sliced.writestr("Metadata/plate_1.gcode", "G90\n")
    archive = await archive_factory(printer.id, filename="Bracket.3mf", file_path="Bracket.3mf", with_run=False)
    monkeypatch.setattr(settings, "base_dir", tmp_path)

    response = await async_client.post("/api/v1/queue/", json={"archive_id": archive.id, "printer_id": printer.id})

    assert response.status_code == 200, response.text
    assert response.json()["manual_start"] is False
