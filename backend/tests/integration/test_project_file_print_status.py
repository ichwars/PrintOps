from datetime import datetime

import pytest

from backend.app.core.auth import create_access_token
from backend.app.core.permissions import Permission
from backend.app.models.group import Group
from backend.app.models.library import LibraryFile, LibraryFolder
from backend.app.models.print_log import PrintLogEntry
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.project import Project
from backend.app.models.user import User
from backend.tests.integration.test_media_tokens import _admin_token

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


def _file(folder, path, **values):
    return LibraryFile(
        folder=folder,
        filename="shared.gcode.3mf",
        file_path=path,
        file_type="3mf",
        file_size=4096,
        **values,
    )


async def _statuses(async_client, project, **kwargs):
    response = await async_client.get(f"/api/v1/projects/{project.id}", **kwargs)
    assert response.status_code == 200, response.text
    return response.json()["file_print_status"]


async def test_file_status_uses_project_run_and_file_ids(async_client, db_session, printer_factory, archive_factory):
    printer = await printer_factory()
    project, another = Project(name="First project"), Project(name="Second project")
    folder, other_folder = (
        LibraryFolder(name="First files", project=project),
        LibraryFolder(name="Other files", project=another),
    )
    active, empty = _file(folder, "first.3mf"), _file(folder, "empty.3mf")
    other_file = _file(other_folder, "second.3mf")
    deleted = _file(folder, "trashed.3mf", deleted_at=datetime(2026, 12, 12))
    db_session.add_all([active, empty, other_file, deleted])
    await db_session.commit()
    assert await _statuses(async_client, project) == {}

    archive = await archive_factory(printer.id, project_id=another.id, source_library_file_id=active.id, with_run=False)
    unknown_source = await archive_factory(printer.id, project_id=project.id, filename=active.filename, with_run=False)
    db_session.add_all(
        [
            PrintQueueItem(project_id=project.id, library_file_id=active.id, printer_id=printer.id, status="pending"),
            PrintQueueItem(project_id=project.id, archive_id=archive.id, printer_id=printer.id, status="printing"),
            PrintQueueItem(project_id=another.id, library_file_id=active.id, printer_id=printer.id, status="pending"),
            PrintQueueItem(project_id=project.id, library_file_id=deleted.id, printer_id=printer.id, status="pending"),
            PrintQueueItem(library_file_id=active.id, printer_id=printer.id, status="pending"),
            PrintQueueItem(
                project_id=another.id, library_file_id=other_file.id, printer_id=printer.id, status="pending"
            ),
            PrintLogEntry(project_id=project.id, archive_id=archive.id, printer_id=printer.id, status="completed"),
            PrintLogEntry(
                project_id=project.id,
                archive_id=archive.id,
                printer_id=printer.id,
                status="completed",
                user_verdict="reject",
            ),
            PrintLogEntry(project_id=project.id, archive_id=archive.id, printer_id=printer.id, status="failed"),
            PrintLogEntry(project_id=another.id, archive_id=archive.id, printer_id=printer.id, status="failed"),
            PrintLogEntry(
                project_id=project.id, archive_id=unknown_source.id, printer_id=printer.id, status="completed"
            ),
            PrintLogEntry(archive_id=archive.id, printer_id=printer.id, status="failed"),
        ]
    )
    await db_session.commit()

    assert await _statuses(async_client, project) == {
        str(active.id): {"queued": 1, "printing": 1, "completed": 1, "failed": 1, "rejected": 1}
    }
    assert await _statuses(async_client, another) == {
        str(other_file.id): {"queued": 1, "printing": 0, "completed": 0, "failed": 0, "rejected": 0}
    }


async def test_file_status_respects_file_run_owner_and_printer_scope(
    async_client, db_session, printer_factory, archive_factory
):
    visible, hidden = await printer_factory(), await printer_factory()
    await _admin_token(async_client, "project_file_status")
    project = Project(name="Restricted project")
    reader = User(
        username="project_file_status_reader",
        allowed_printer_ids=[visible.id],
        groups=[
            Group(
                name="Own project rows",
                permissions=[
                    Permission.PROJECTS_READ.value,
                    Permission.LIBRARY_READ_OWN.value,
                    Permission.ARCHIVES_READ_OWN.value,
                    Permission.QUEUE_READ_OWN.value,
                ],
            )
        ],
    )
    project_only = User(
        username="project_status_only",
        groups=[Group(name="Project metadata only", permissions=[Permission.PROJECTS_READ.value])],
    )
    db_session.add_all([project, reader, project_only])
    await db_session.flush()
    folder = LibraryFolder(name="Restricted files", project=project)
    own_file = _file(folder, "own.3mf", created_by_id=reader.id)
    foreign_file = _file(folder, "foreign.3mf")
    db_session.add_all([own_file, foreign_file])
    await db_session.flush()
    archive = await archive_factory(
        visible.id, source_library_file_id=own_file.id, created_by_id=reader.id, with_run=False
    )
    foreign_archive = await archive_factory(visible.id, source_library_file_id=own_file.id, with_run=False)
    db_session.add_all(
        [
            PrintQueueItem(
                project_id=project.id,
                library_file_id=own_file.id,
                created_by_id=reader.id,
                printer_id=visible.id,
                status="pending",
            ),
            PrintQueueItem(
                project_id=project.id,
                library_file_id=own_file.id,
                created_by_id=reader.id,
                printer_id=hidden.id,
                status="printing",
            ),
            PrintQueueItem(
                project_id=project.id, library_file_id=own_file.id, printer_id=visible.id, status="printing"
            ),
            PrintQueueItem(
                project_id=project.id,
                library_file_id=foreign_file.id,
                created_by_id=reader.id,
                printer_id=visible.id,
                status="printing",
            ),
            PrintLogEntry(
                project_id=project.id,
                archive_id=archive.id,
                created_by_id=reader.id,
                printer_id=visible.id,
                status="completed",
            ),
            PrintLogEntry(
                project_id=project.id,
                archive_id=archive.id,
                created_by_id=reader.id,
                printer_id=hidden.id,
                status="failed",
            ),
            PrintLogEntry(project_id=project.id, archive_id=archive.id, printer_id=visible.id, status="failed"),
            PrintLogEntry(
                project_id=project.id,
                archive_id=foreign_archive.id,
                created_by_id=reader.id,
                printer_id=visible.id,
                status="failed",
            ),
        ]
    )
    await db_session.commit()

    headers = {"Authorization": f"Bearer {create_access_token({'sub': reader.username})}"}
    assert await _statuses(async_client, project, headers=headers) == {
        str(own_file.id): {"queued": 1, "printing": 0, "completed": 1, "failed": 0, "rejected": 0}
    }
    headers = {"Authorization": f"Bearer {create_access_token({'sub': project_only.username})}"}
    assert await _statuses(async_client, project, headers=headers) == {}
