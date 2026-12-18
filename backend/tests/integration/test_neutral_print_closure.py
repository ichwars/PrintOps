import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from backend.app.models.active_print_session import ActivePrintSession
from backend.app.models.active_print_spoolman import ActivePrintSpoolman
from backend.app.models.print_log import INCLUDE_OPEN_RUNS, PrintLogEntry
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.spool import Spool
from backend.app.models.spool_usage_history import SpoolUsageHistory
from backend.app.services.print_usage_lifecycle import hold_completion_charges

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_neutral_closure_keeps_one_run_without_outcome_or_consumption(
    async_client, db_session, printer_factory, archive_factory, monkeypatch
):
    from backend.app.main import on_print_complete, printer_manager

    printer = await printer_factory(model="P2S")
    other = await printer_factory()
    started = datetime(2026, 12, 13, 16, 20)
    archive = await archive_factory(printer.id, status="printing", started_at=started)
    for status in ("completed", "failed", "aborted", "cancelled"):
        await archive_factory(other.id, status=status)
    run = await db_session.scalar(
        select(PrintLogEntry)
        .where(PrintLogEntry.archive_id == archive.id)
        .execution_options(**{INCLUDE_OPEN_RUNS: True})
    )
    queue = PrintQueueItem(archive_id=archive.id, printer_id=printer.id, status="printing", print_time_seconds=3600)
    spool = Spool(material="PLA", label_weight=1000, weight_used=180)
    db_session.add_all(
        [
            queue,
            spool,
            ActivePrintSpoolman(printer_id=printer.id, archive_id=archive.id, ams_trays={}),
            ActivePrintSpoolman(printer_id=other.id, archive_id=archive.id, ams_trays={}),
        ]
    )
    await db_session.flush()
    run.queue_item_id = queue.id
    db_session.add_all(
        [
            ActivePrintSession(
                printer_id=printer.id, print_name=archive.print_name, started_at=started + timedelta(milliseconds=6)
            ),
            ActivePrintSession(printer_id=other.id, print_name="Unrelated", started_at=started),
        ]
    )
    await db_session.commit()
    base = f"/api/v1/archives/{archive.id}"
    action = f"{base}/runs/{run.id}/close-unknown"
    state = SimpleNamespace(connected=True)
    monkeypatch.setattr(printer_manager, "get_status", lambda printer_id: state)
    before = (await async_client.get("/api/v1/archives/stats")).json()

    candidates = await async_client.get(f"{base}/closable-runs")
    assert candidates.status_code == 200 and candidates.json() == []
    assert (await async_client.post(action)).status_code == 409
    state.connected = False
    assert (await async_client.get(f"{base}/runs")).json()["total"] == 0
    assert (await async_client.get(base)).json()["status"] == "printing"
    candidates = (await async_client.get(f"{base}/closable-runs")).json()
    assert [candidate["id"] for candidate in candidates] == [run.id]

    completion_entered = asyncio.Event()
    release_completion = asyncio.Event()

    @hold_completion_charges
    async def simulated_completion(printer_id, data):
        completion_entered.set()
        await release_completion.wait()

    completion = asyncio.create_task(simulated_completion(printer.id, {}))
    try:
        await asyncio.wait_for(completion_entered.wait(), timeout=2)
        assert (await async_client.get(f"{base}/closable-runs")).json() == []
        assert (await async_client.post(action)).status_code == 409
    finally:
        release_completion.set()
        await completion

    for _ in range(2):
        response = await async_client.post(action)
        assert response.status_code == 200, response.text
        assert response.json() == {"id": run.id, "status": "outcome_unknown"}

    # Buffered firmware report without a start-time job ID for this generation.
    await on_print_complete(printer.id, {"filename": archive.filename, "status": "completed", "subtask_id": "837"})
    history = await async_client.get("/api/v1/print-log/", params={"status": "outcome_unknown"})
    assert history.status_code == 200 and [row["id"] for row in history.json()["items"]] == [run.id]
    queue_history = await async_client.get("/api/v1/queue/history", params={"status": "outcome_unknown"})
    assert queue_history.status_code == 200, queue_history.text
    assert [(row["id"], row["status"]) for row in queue_history.json()["items"]] == [(queue.id, "outcome_unknown")]
    result = (await async_client.get(f"{base}/runs")).json()
    assert result["total"] == 1
    entry = result["items"][0]
    assert (entry["id"], entry["status"]) == (run.id, "outcome_unknown")
    for field in ("filament_used_grams", "completed_at", "duration_seconds", "estimate_seconds", "estimate_grams"):
        assert entry[field] is None
    archived = (await async_client.get(base)).json()
    assert archived["status"] == "outcome_unknown"
    assert archived["completed_at"] is None
    assert archived["filament_used_grams"] is None

    after = (await async_client.get("/api/v1/archives/stats")).json()
    assert after["total_prints"] == before["total_prints"] + 1
    for field in (
        "successful_prints",
        "failed_prints",
        "cancelled_prints",
        "total_print_time_hours",
        "total_filament_grams",
        "total_cost",
    ):
        assert after[field] == before[field]
    assert await db_session.get(ActivePrintSession, printer.id) is None
    assert await db_session.get(ActivePrintSession, other.id) is not None
    assert list(await db_session.scalars(select(ActivePrintSpoolman.printer_id))) == [other.id]
    await db_session.refresh(spool)
    assert (spool.weight_used, spool.last_used) == (180, None)
    assert await db_session.scalar(select(SpoolUsageHistory.id)) is None


async def test_neutral_closure_requires_archive_write_and_printer_scope(
    async_client, db_session, printer_factory, archive_factory
):
    await async_client.post(
        "/api/v1/auth/setup",
        json={"auth_enabled": True, "admin_username": "neutral_admin", "admin_password": "NeutralPass1!"},
    )

    async def login(username):
        response = await async_client.post(
            "/api/v1/auth/login", json={"username": username, "password": "NeutralPass1!"}
        )
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    admin = await login("neutral_admin")
    scoped_printer = await printer_factory()
    other_printer = await printer_factory()
    archive = await archive_factory(other_printer.id, status="printing")
    run_id = await db_session.scalar(
        select(PrintLogEntry.id)
        .where(PrintLogEntry.archive_id == archive.id)
        .execution_options(**{INCLUDE_OPEN_RUNS: True})
    )
    groups = (await async_client.get("/api/v1/groups/", headers=admin)).json()
    viewer_group = next(group["id"] for group in groups if group["name"] == "Viewers")
    for username, permissions in (
        ("neutral_viewer", {"group_ids": [viewer_group]}),
        ("neutral_scoped", {"role": "admin", "allowed_printer_ids": [scoped_printer.id]}),
    ):
        created = await async_client.post(
            "/api/v1/users/",
            headers=admin,
            json={"username": username, "password": "NeutralPass1!", **permissions},
        )
        assert created.status_code == 201, created.text

    action = f"/api/v1/archives/{archive.id}/runs/{run_id}/close-unknown"
    assert (await async_client.post(action)).status_code == 401
    assert (await async_client.post(action, headers={"Authorization": "Bearer invalid"})).status_code == 401
    assert (await async_client.post(action, headers=await login("neutral_viewer"))).status_code == 403
    assert (await async_client.post(action, headers=await login("neutral_scoped"))).status_code == 404
    assert (await async_client.post(action, headers=admin)).status_code == 200
