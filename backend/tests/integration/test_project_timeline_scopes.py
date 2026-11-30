from datetime import datetime

from backend.app.core.auth import create_access_token
from backend.app.core.permissions import Permission
from backend.app.models.group import Group
from backend.app.models.print_log import PrintLogEntry
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.project import Project
from backend.app.models.user import User
from backend.tests.integration.test_media_tokens import _admin_token


async def test_timeline_lists_queued_and_active_items_within_printer_grants(
    async_client, db_session, printer_factory, archive_factory
):
    first, second = await printer_factory(), await printer_factory()
    project = Project(name="Workshop timeline")
    db_session.add(project)
    await db_session.commit()
    visible = await archive_factory(first.id, print_name="Visible job", project_id=project.id)
    hidden = await archive_factory(second.id, print_name="Hidden job", project_id=project.id)
    db_session.add_all(
        [
            PrintQueueItem(project_id=project.id, printer_id=first.id, archive_id=visible.id, status="pending"),
            PrintQueueItem(project_id=project.id, printer_id=second.id, archive_id=hidden.id, status="printing"),
        ]
    )
    await db_session.commit()
    route = f"/api/v1/projects/{project.id}/timeline"
    response = await async_client.get(route)
    assert response.status_code == 200, response.text
    entries = {(row["event_type"], row["description"]) for row in response.json()}
    assert {("queued", "Visible job"), ("print_started", "Hidden job")} <= entries

    await _admin_token(async_client, "project_timeline")
    member = User(
        username="timeline_reader",
        allowed_printer_ids=[first.id],
        groups=[
            Group(
                name="Project timeline",
                permissions=[
                    Permission.PROJECTS_READ.value,
                    Permission.ARCHIVES_READ_ALL.value,
                    Permission.QUEUE_READ_ALL.value,
                ],
            )
        ],
    )
    db_session.add(member)
    await db_session.commit()
    headers = {"Authorization": f"Bearer {create_access_token({'sub': member.username})}"}
    response = await async_client.get(route, headers=headers)
    assert response.status_code == 200, response.text
    entries = {(row["event_type"], row["description"]) for row in response.json()}
    assert {("queued", "Visible job"), ("print_completed", "Visible job")} <= entries
    assert not any(description == "Hidden job" for _, description in entries)


async def test_timeline_lists_finished_runs_by_completion_time_and_preserves_legacy_archives(
    async_client, db_session, printer_factory, archive_factory
):
    printer = await printer_factory()
    project = Project(name="Repeated print runs", created_at=datetime(2026, 11, 18))
    other_project = Project(name="Another project")
    db_session.add_all([project, other_project])
    await db_session.commit()
    archive = await archive_factory(
        printer.id, print_name="Reusable file", project_id=project.id, status="printing", with_run=False
    )
    legacy = await archive_factory(
        printer.id,
        print_name="Legacy print",
        project_id=project.id,
        completed_at=datetime(2026, 11, 14),
        with_run=False,
    )
    completed = PrintLogEntry(
        project_id=project.id,
        archive_id=archive.id,
        printer_id=printer.id,
        print_name="First run",
        status="completed",
        completed_at=datetime(2026, 11, 15),
        created_at=datetime(2026, 11, 17),
        duration_seconds=1800,
        filament_used_grams=8.16,
    )
    failed = PrintLogEntry(
        archive_id=archive.id,
        printer_id=printer.id,
        status="failed",
        completed_at=datetime(2026, 11, 16),
        created_at=datetime(2026, 11, 14),
    )
    db_session.add_all(
        [
            completed,
            failed,
            PrintLogEntry(
                project_id=other_project.id,
                archive_id=archive.id,
                printer_id=printer.id,
                print_name="Run for the other project",
                status="completed",
            ),
            PrintLogEntry(
                project_id=project.id,
                archive_id=archive.id,
                printer_id=printer.id,
                print_name="Unfinished run",
                status="printing",
            ),
        ]
    )
    await db_session.commit()

    route = f"/api/v1/projects/{project.id}/timeline"
    response = await async_client.get(route)
    assert response.status_code == 200, response.text
    prints = [row for row in response.json() if row["event_type"] in {"print_completed", "print_failed"}]
    assert [(row["event_type"], row["description"]) for row in prints] == [
        ("print_failed", "Reusable file"),
        ("print_completed", "First run"),
        ("print_completed", "Legacy print"),
    ]
    assert prints[0]["metadata"]["run_id"] == failed.id
    assert prints[1]["metadata"] == {
        "run_id": completed.id,
        "archive_id": archive.id,
        "print_time_hours": 0.5,
        "filament_grams": 8.2,
    }
    assert prints[2]["metadata"]["archive_id"] == legacy.id
    assert "run_id" not in prints[2]["metadata"]

    response = await async_client.get(route, params={"limit": 2})
    assert response.status_code == 200, response.text
    # The project was created after the fixture dates. The latest run must win
    # the other slot even though its database row was created earlier.
    assert [row["event_type"] for row in response.json()] == ["project_created", "print_failed"]

    response = await async_client.get(f"/api/v1/projects/{other_project.id}/timeline")
    assert response.status_code == 200, response.text
    assert [row["description"] for row in response.json() if row["event_type"] == "print_completed"] == [
        "Run for the other project"
    ]


async def test_timeline_uses_both_archive_and_run_visibility(
    async_client, db_session, printer_factory, archive_factory
):
    first, second = await printer_factory(), await printer_factory()
    project = Project(name="Shared history")
    viewer = User(
        username="own_timeline_reader",
        allowed_printer_ids=[first.id],
        groups=[
            Group(
                name="Own timeline",
                permissions=[Permission.PROJECTS_READ.value, Permission.ARCHIVES_READ_OWN.value],
            )
        ],
    )
    other_user = User(username="other_timeline_owner")
    db_session.add_all([viewer, other_user, project])
    await db_session.commit()

    archive = await archive_factory(
        first.id, project_id=project.id, print_name="Archive summary", created_by_id=viewer.id, with_run=False
    )
    private_archive = await archive_factory(
        first.id, project_id=project.id, created_by_id=other_user.id, with_run=False
    )
    hidden_run_archive = await archive_factory(
        first.id,
        project_id=project.id,
        print_name="Summary of a hidden run",
        created_by_id=viewer.id,
        with_run=False,
    )
    deleted_archive = await archive_factory(first.id, project_id=project.id, created_by_id=viewer.id, with_run=False)
    deleted_archive.deleted_at = datetime(2026, 11, 19)
    for name, parent, owner, printer in (
        ("Own run", archive, viewer, first),
        ("Someone else's run", archive, other_user, first),
        ("Different printer", archive, viewer, second),
        ("Unassigned owner", archive, None, first),
        ("Private archive", private_archive, viewer, first),
        ("Hidden run with no visible sibling", hidden_run_archive, other_user, first),
        ("Deleted archive", deleted_archive, viewer, first),
    ):
        db_session.add(
            PrintLogEntry(
                archive_id=parent.id,
                created_by_id=owner.id if owner else None,
                printer_id=printer.id,
                print_name=name,
                status="completed",
            )
        )
    await db_session.commit()

    await _admin_token(async_client, "project_run_visibility")
    headers = {"Authorization": f"Bearer {create_access_token({'sub': viewer.username})}"}
    route = f"/api/v1/projects/{project.id}/timeline"
    response = await async_client.get(route, headers=headers)
    assert response.status_code == 200, response.text
    assert [row["description"] for row in response.json() if row["event_type"] == "print_completed"] == ["Own run"]

    viewer.groups[0].permissions = [Permission.PROJECTS_READ.value]
    await db_session.commit()
    response = await async_client.get(route, headers=headers)
    assert response.status_code == 200, response.text
    assert [row["event_type"] for row in response.json()] == ["project_created"]
