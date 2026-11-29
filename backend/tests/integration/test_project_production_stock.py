from datetime import timedelta
from decimal import Decimal
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest
from sqlalchemy import select

from backend.app import main
from backend.app.api.routes import printers
from backend.app.core.auth import create_access_token, generate_api_key, get_password_hash
from backend.app.core.config import settings
from backend.app.core.database import get_db
from backend.app.models.api_key import APIKey
from backend.app.models.archive import PrintArchive
from backend.app.models.group import Group
from backend.app.models.location import Location
from backend.app.models.print_log import INCLUDE_OPEN_RUNS, RUN_OPEN, PrintLogEntry
from backend.app.models.project_production import ProjectProductionReceipt
from backend.app.models.settings import Settings
from backend.app.models.small_part import SmallPartUnit
from backend.app.models.user import User
from backend.app.models.warehouse_article import WarehouseArticle
from backend.app.services import active_print_provenance, bambu_ftp, fallback_archive_recovery
from backend.app.services.bambu_ftp import get_cached_3mf
from backend.app.services.fallback_archive_recovery import try_recover_fallback_archive
from backend.app.services.print_completion_setup import prepare_print_completion
from backend.tests.integration.test_archive_run_metadata import quiet_completion  # noqa: F401
from backend.tests.integration.test_reprint_archive_lifecycle import quiet_start  # noqa: F401
from backend.tests.integration.test_running_archive_resolution import running_state
from backend.tests.unit.test_issue_131_archive_recovery import _make_3mf

PROJECTS = "/api/v1/projects"
ARTICLES = "/api/v1/warehouse-articles"


@pytest.fixture
def client(async_client, monkeypatch):
    from backend.app.main import app

    # The shared client rolls back uncommitted writes. Project routes rely on
    # the normal request dependency to commit or roll back the whole request.
    monkeypatch.delitem(app.dependency_overrides, get_db)
    return async_client


@pytest.fixture
async def destination(db_session):
    location = Location(name="Finished stock", name_key="finished stock")
    article = WarehouseArticle(
        sku="FINISHED-1",
        name="Finished article",
        kind="finished",
        stock_source="own",
        unit_code="C62",
        minimum_stock=Decimal(6),
    )
    if await db_session.get(SmallPartUnit, "C62") is None:
        db_session.add(SmallPartUnit(code="C62", label="Piece", decimal_places=0))
        await db_session.flush()
    db_session.add_all([location, article])
    await db_session.commit()
    return {"article_id": article.id, "location_id": location.id}


@pytest.mark.asyncio
async def test_completion_books_good_parts_once(client, db_session, destination):
    created = await client.post(f"{PROJECTS}/", json={"name": "Production", "target_parts_count": 9})
    assert created.status_code == 200
    project_id = created.json()["id"]
    project_url = f"{PROJECTS}/{project_id}"
    article_url = f"{ARTICLES}/{destination['article_id']}"
    bound = await client.patch(project_url, json={"production_output": destination})
    assert bound.status_code == 200, bound.text
    assert bound.json()["production_output"] == destination

    run = PrintLogEntry(project_id=project_id, quantity=8, status="completed", confirm_requested=True)
    db_session.add_all([run, PrintLogEntry(project_id=project_id, quantity=2, status="failed")])
    await db_session.commit()

    before = (await client.get(article_url)).json()["balance"]
    assert Decimal(before["available"]) == 0 and before["is_low_stock"]
    pending = await client.patch(project_url, json={"status": "completed"})
    assert pending.status_code == 409
    assert (await client.get(project_url)).json()["status"] == "active"
    assert (await client.get(f"{article_url}/ledger")).json() == []

    run.good_quantity = 6
    run.reject_quantity = 2
    await db_session.commit()
    for status in ("completed", "completed", "active", "completed"):
        response = await client.patch(project_url, json={"status": status})
        assert response.status_code == 200, response.text
        assert response.json()["status"] == status

    after = (await client.get(article_url)).json()["balance"]
    assert Decimal(after["available"]) == Decimal(after["physical"]) == 6
    assert not after["is_low_stock"]
    [entry] = (await client.get(f"{article_url}/ledger")).json()
    assert entry["entry_kind"] == "receipt" and Decimal(entry["physical_delta"]) == 6
    assert entry["location_id"] == destination["location_id"]
    assert f"Projekt #{project_id}" in entry["reason"] and f"Drucklauf #{run.id}" in entry["reason"]


@pytest.mark.asyncio
@pytest.mark.parametrize("test_engine", ["file"], indirect=True)
@pytest.mark.parametrize("recovery", ["cover", "completion-cache"])
async def test_slicer_resend_recovers_current_3mf_and_books_each_run_once(
    client, db_session, destination, printer_factory, quiet_start, quiet_completion, tmp_path, monkeypatch, recovery
):
    printer = await printer_factory()
    monkeypatch.setattr(settings, "base_dir", tmp_path)
    monkeypatch.setattr(settings, "archive_dir", main.app_settings.archive_dir)
    monkeypatch.setattr(main, "prepare_print_completion", prepare_print_completion)
    monkeypatch.setattr(active_print_provenance, "async_session", main.async_session)
    monkeypatch.setattr(main, "get_cached_3mf", get_cached_3mf)
    monkeypatch.setattr(bambu_ftp, "get_cached_3mf", get_cached_3mf)
    monkeypatch.setattr(fallback_archive_recovery, "try_recover_fallback_archive", try_recover_fallback_archive)
    monkeypatch.setattr(main.mqtt_relay, "on_run_event", AsyncMock())

    sources = [tmp_path / f"slicer-{index}.3mf" for index in (1, 2)]
    for source in sources:
        _make_3mf(source)
        with ZipFile(source, "a") as archive:
            # Same title and plate can contain a different slice on resend.
            archive.writestr("Metadata/plate_1.png", source.name.encode())
    filename = "Widget.gcode.3mf"

    async def initial_download(_address, _code, remote_path, destination_path, **_options):
        if remote_path != f"/cache/{filename}":
            return False
        destination_path.write_bytes(sources[0].read_bytes())
        return True

    monkeypatch.setattr(main, "download_file_async", initial_download)
    project = await client.post(f"{PROJECTS}/", json={"name": "Slicer production", "production_output": destination})
    assert project.status_code == 200, project.text
    project_id = project.json()["id"]
    project_url = f"{PROJECTS}/{project_id}"
    article_url = f"{ARTICLES}/{destination['article_id']}"

    async def start_slicer_job(subtask_id):
        event = {
            "filename": "/data/Metadata/plate_1.gcode",
            "subtask_name": "Widget",
            "subtask_id": subtask_id,
            "raw_data": {"total_layer_num": 120},
        }
        await main.on_print_start(printer.id, event)
        archive = await db_session.scalar(select(PrintArchive).where(PrintArchive.subtask_id == subtask_id))
        assert archive is not None
        run = await db_session.scalar(
            select(PrintLogEntry)
            .where(PrintLogEntry.archive_id == archive.id)
            .execution_options(**{INCLUDE_OPEN_RUNS: True})
        )
        assert run.status == RUN_OPEN and run.subtask_id == subtask_id
        linked = await client.patch(f"/api/v1/archives/{archive.id}", json={"project_id": project_id})
        assert linked.status_code == 200, linked.text
        return archive, run, {**event, "status": "completed"}

    async def confirm(archive, run):
        url = f"/api/v1/archives/{archive.id}/runs/{run.id}/outcome"
        response = await client.post(url, json={"run_id": run.id, "good_quantity": 1, "reject_quantity": 0})
        assert response.status_code == 200, response.text

    original, first_run, first_completion = await start_slicer_job("101")
    original_path = tmp_path / original.file_path
    assert original_path.read_bytes() == sources[0].read_bytes()
    await main.on_print_complete(printer.id, first_completion)
    await confirm(original, first_run)
    booked = await client.patch(project_url, json={"status": "completed"})
    assert booked.status_code == 200, booked.text
    [original_receipt] = (await client.get(f"{article_url}/ledger")).json()
    reopened = await client.patch(project_url, json={"status": "active"})
    assert reopened.status_code == 200, reopened.text

    monkeypatch.setattr(main, "download_file_async", AsyncMock(return_value=False))
    resent, second_run, second_completion = await start_slicer_job("102")
    assert resent.id != original.id and second_run.id != first_run.id
    assert resent.file_path == "", "A fresh slicer job must not borrow the previous job's same-named 3MF"

    try:
        if recovery == "cover":
            state = running_state(job="102", name="Widget")
            monkeypatch.setattr(main.printer_manager, "get_status", lambda _: state)

            async def late_download(_address, _code, remote_paths, destination_path, **_options):
                assert f"/cache/{filename}" in remote_paths
                destination_path.write_bytes(sources[1].read_bytes())
                return True

            monkeypatch.setattr(printers, "download_file_try_paths_async", late_download)
            cover = await client.get(f"/api/v1/printers/{printer.id}/cover")
            assert cover.status_code == 200 and cover.content == sources[1].name.encode(), cover.text
            await db_session.refresh(resent)
            assert (tmp_path / resent.file_path).read_bytes() == sources[1].read_bytes()
        else:
            cached_path = settings.archive_dir / "temp" / "late-download.3mf"
            cached_path.write_bytes(sources[1].read_bytes())
            bambu_ftp.cache_3mf_download(printer.id, filename, cached_path)
        await main.on_print_complete(printer.id, second_completion)
        await main.on_print_complete(printer.id, second_completion)
        assert get_cached_3mf(printer.id, filename) is None
    finally:
        printers.clear_cover_cache(printer.id)
        bambu_ftp.clear_3mf_cache(printer.id)
    await db_session.refresh(resent)
    await db_session.refresh(second_run)
    assert resent.status == second_run.status == "completed"
    assert resent.project_id == project_id and resent.extra_data["recovered_no_3mf"] is True
    assert (tmp_path / resent.file_path).read_bytes() == sources[1].read_bytes()
    assert original_path.read_bytes() == sources[0].read_bytes()
    await confirm(resent, second_run)

    for status in ("completed", "completed", "active", "completed"):
        response = await client.patch(project_url, json={"status": status})
        assert response.status_code == 200, response.text
    receipts = (await client.get(f"{article_url}/ledger")).json()
    assert len(receipts) == 2 and original_receipt in receipts
    assert {Decimal(entry["physical_delta"]) for entry in receipts} == {Decimal(1)}
    links = await db_session.execute(
        select(
            ProjectProductionReceipt.project_id,
            ProjectProductionReceipt.run_id,
            ProjectProductionReceipt.ledger_entry_id,
        ).order_by(ProjectProductionReceipt.run_id)
    )
    assert [tuple(link) for link in links] == [
        (project_id, first_run.id, original_receipt["id"]),
        (project_id, second_run.id, next(entry["id"] for entry in receipts if entry["id"] != original_receipt["id"])),
    ]
    assert Decimal((await client.get(article_url)).json()["balance"]["physical"]) == 2
    logs = await db_session.scalars(select(PrintLogEntry.id).order_by(PrintLogEntry.id))
    assert logs.all() == [first_run.id, second_run.id]


@pytest.mark.asyncio
@pytest.mark.parametrize("historical", [False, True])
async def test_booking_prevents_later_changes_to_the_received_quantity(client, db_session, destination, historical):
    created = await client.post(f"{PROJECTS}/", json={"name": "Production", "production_output": destination})
    assert created.status_code == 200, created.text
    project_id = created.json()["id"]
    archive = PrintArchive(filename="project.3mf", file_path="project.3mf", file_size=1, status="completed", quantity=8)
    db_session.add(archive)
    await db_session.flush()
    run = PrintLogEntry(archive_id=archive.id, project_id=project_id, quantity=8, status="completed")
    db_session.add(run)
    await db_session.commit()
    outcome_path = f"/api/v1/archives/{archive.id}"
    if historical:
        outcome_path += f"/runs/{run.id}"
    outcome_path += "/outcome"
    original = {"run_id": run.id, "good_quantity": 6, "reject_quantity": 2}
    assert (await client.post(outcome_path, json=original)).status_code == 200
    completed = await client.patch(f"{PROJECTS}/{project_id}", json={"status": "completed"})
    assert completed.status_code == 200, completed.text

    corrected = await client.post(outcome_path, json={**original, "good_quantity": 4, "reject_quantity": 4})
    assert corrected.status_code == 409, corrected.text
    await db_session.refresh(run)
    assert (run.good_quantity, run.reject_quantity) == (6, 2)
    [entry] = (await client.get(f"{ARTICLES}/{destination['article_id']}/ledger")).json()
    assert Decimal(entry["physical_delta"]) == 6


@pytest.mark.asyncio
@pytest.mark.parametrize("clear_from_archive", [False, True])
async def test_cleanup_retains_only_stock_booked_runs(
    client, db_session, destination, archive_factory, printer_factory, clear_from_archive
):
    created = await client.post(f"{PROJECTS}/", json={"name": "Production", "production_output": destination})
    project_id = created.json()["id"]
    printer = await printer_factory()
    archive = await archive_factory(printer.id, with_run=False)
    booked = PrintLogEntry(
        archive_id=archive.id, project_id=project_id, quantity=6, good_quantity=6, reject_quantity=0, status="completed"
    )
    other = PrintLogEntry(archive_id=archive.id, quantity=1, status="completed")
    db_session.add_all([booked, other])
    await db_session.commit()
    booked_id, other_id = booked.id, other.id

    completed = await client.patch(f"{PROJECTS}/{project_id}", json={"status": "completed"})
    assert completed.status_code == 200, completed.text
    protected = await client.delete(f"/api/v1/print-log/{booked_id}")
    assert protected.status_code == 409, protected.text
    if clear_from_archive:
        cleared = await client.delete(f"/api/v1/archives/{archive.id}?purge_stats=true")
        assert cleared.status_code == 200, cleared.text
    else:
        cleared = await client.delete("/api/v1/print-log/")
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["deleted"] == 1
    assert await db_session.get(PrintLogEntry, booked_id, populate_existing=True) is not None
    assert await db_session.get(PrintLogEntry, other_id, populate_existing=True) is None
    [entry] = (await client.get(f"{ARTICLES}/{destination['article_id']}/ledger")).json()
    assert Decimal(entry["physical_delta"]) == 6


@pytest.mark.asyncio
async def test_project_editor_needs_inventory_write_for_linked_production(client, db_session, destination):
    created = await client.post(f"{PROJECTS}/", json={"name": "Production", "production_output": destination})
    assert created.json()["production_output"] == destination
    project_url = f"{PROJECTS}/{created.json()['id']}"
    db_session.add(Settings(key="auth_enabled", value="true"))
    editor = User(username="project_editor", password_hash=get_password_hash("test password"), is_active=True)
    editor.groups.append(Group(name="Project editors", permissions=["projects:create", "projects:update"]))
    db_session.add(editor)
    await db_session.commit()

    valid = create_access_token({"sub": editor.username})
    expired = create_access_token({"sub": editor.username}, expires_delta=-timedelta(minutes=5))
    for token, code in [(None, 401), ("invalid", 401), (expired, 401), (valid, 403)]:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        assert (await client.patch(project_url, json={"status": "completed"}, headers=headers)).status_code == code
        assert (
            await client.post(
                f"{PROJECTS}/",
                json={"name": "Production", "production_output": destination},
                headers=headers,
            )
        ).status_code == code

    updated = await client.patch(
        project_url, json={"notes": "Production note"}, headers={"Authorization": f"Bearer {valid}"}
    )
    assert updated.status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("projects, inventory, expected", [(True, False, 403), (False, True, 403), (True, True, 200)])
async def test_api_key_requires_both_scopes_to_set_production_destination(
    client, db_session, destination, projects, inventory, expected
):
    key, digest, prefix = generate_api_key()
    db_session.add_all(
        [
            Settings(key="auth_enabled", value="true"),
            APIKey(
                name="Automation",
                key_hash=digest,
                key_prefix=prefix,
                can_manage_projects=projects,
                can_manage_inventory=inventory,
            ),
        ]
    )
    await db_session.commit()

    response = await client.post(
        f"{PROJECTS}/",
        json={"name": "Production", "production_output": destination},
        headers={"X-API-Key": key},
    )
    assert response.status_code == expected, response.text
