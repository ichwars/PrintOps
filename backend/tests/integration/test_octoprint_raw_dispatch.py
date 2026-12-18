"""Run the queue through a simulated host that reports exact local file evidence."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.app.core.auth import create_access_token
from backend.app.core.encryption import mfa_encrypt
from backend.app.core.printer_provider_migration import preview_identity_fields
from backend.app.models.archive import PrintArchive
from backend.app.models.print_log import PrintLogEntry
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import OctoPrintPrinter
from backend.app.models.printer_preview import PrinterPreview
from backend.app.models.provider_dispatch import DispatchPhase, ProviderDispatchAttempt
from backend.app.models.settings import Settings
from backend.app.models.user import User
from backend.app.services.printer_providers import monitor, transport
from backend.app.services.printer_providers.beta import OCTOPRINT_BETA_KEY
from backend.app.services.printer_providers.observation import PrinterObservation
from backend.app.services.printer_providers.octoprint import OctoPrintClient
from backend.app.services.provider_print_reconciliation import reconcile_provider_attempt

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
_GCODE = (
    b"; printer_model = Sample\n; printer_settings_id = Test\n; nozzle_diameter = 0.4\n; filament_type = PLA\nG90\n"
)


@pytest.fixture
async def staged_octoprint(async_client, db_session, monkeypatch):
    owner = User(username="octo-owner", role="admin")
    printer = OctoPrintPrinter(**preview_identity_fields("Sample", "octoprint"))
    db_session.add_all(
        [
            owner,
            printer,
            Settings(key="auth_enabled", value="true"),
            Settings(key=OCTOPRINT_BETA_KEY, value="true"),
        ]
    )
    await db_session.flush()
    preview = PrinterPreview(
        printer_id=printer.id,
        provider="octoprint",
        name=printer.name,
        url="http://octo.fixture.lan/proxy",
        address="192.168.10.11",
        encrypted_key=mfa_encrypt("fixture-key"),
    )
    db_session.add(preview)
    await db_session.commit()
    headers = {"Authorization": f"Bearer {create_access_token({'sub': owner.username})}"}

    async def observe(*_):
        return PrinterObservation(activity="idle")

    monkeypatch.setitem(monitor._OBSERVERS, "octoprint", observe)
    try:
        profile = await async_client.put(
            f"/api/v1/printer-previews/{printer.id}/gcode-profile",
            headers=headers,
            json={"name": "Test", "printer_model": "Sample", "nozzle_mm": 0.4},
        )
        assert profile.status_code == 200, profile.text
        digest = profile.json()["raw_gcode_profile"]["sha256"]
        file = await async_client.post(
            "/api/v1/library/files",
            headers=headers,
            files={"file": ("fixture.gcode", _GCODE)},
            params={"beta_raw_gcode": True},
        )
        assert file.status_code == 200, file.text
        staged = await async_client.post(
            "/api/v1/queue/raw-gcode",
            headers=headers,
            json={
                "printer_id": printer.id,
                "library_file_id": file.json()["id"],
                "source_sha256": sha256(_GCODE).hexdigest(),
                "profile_sha256": digest,
                "material": "PLA",
                "plate_ready": True,
            },
        )
        assert staged.status_code == 201, staged.text
        queue_id = staged.json()["id"]
        route = f"/api/v1/printers/{printer.id}/beta-jobs/{queue_id}"
        blocked = await async_client.post(route + "/start", headers=headers, json={"plate_confirmed": True})
        assert blocked.status_code == 403 and blocked.json()["detail"]["code"] == "provider_dispatch_unapproved"
        await db_session.refresh(preview)
        preview.approved_dispatch_profile_sha256 = digest
        await db_session.commit()
        yield headers, queue_id, route
    finally:
        await monitor.printer_preview_monitor.close()


class SimulatedOctoPrint:
    def __init__(self, sessions):
        self.sessions = sessions
        self.path = ""
        self.starts = 0
        self.controls = []
        self.job_state = "Operational"
        self.job_path = ""
        self.origin = "local"
        self.history = None
        self.download = _GCODE
        self.unexpected_autostart = False

    def client(self):
        return httpx.AsyncClient(transport=httpx.MockTransport(self.respond), trust_env=False)

    async def respond(self, request):
        assert request.url.host == "192.168.10.11" and request.headers["Host"] == "octo.fixture.lan"
        assert request.headers["X-API-Key"] == "fixture-key"
        path = request.url.path.removeprefix("/proxy/")
        if request.method == "GET":
            if path == "api/version":
                return httpx.Response(200, json={"api": "0.1", "server": "1.11.3", "text": "OctoPrint 1.11.3"})
            if path == "api/printer":
                return httpx.Response(200, json={})
            if path == "api/job":
                return httpx.Response(
                    200,
                    json={
                        "state": self.job_state,
                        "job": {"file": {"name": self.path, "origin": self.origin, "path": self.job_path}},
                    },
                )
            if path == f"downloads/files/local/{self.path}":
                return httpx.Response(200, content=self.download)
            assert path == f"api/files/local/{self.path}"
            return httpx.Response(404) if self.history is None else httpx.Response(200, json=self.history)
        assert request.method == "POST"
        if path == "api/files/local":
            async with self.sessions() as db:
                self.path = (await db.scalar(select(ProviderDispatchAttempt))).remote_path
            body = await request.aread()
            assert _GCODE in body and f'filename="{self.path}"'.encode() in body
            assert b'name="noOverwrite"\r\n\r\ntrue' in body and b'name="print"\r\n\r\nfalse' in body
            return httpx.Response(
                201,
                json={
                    "files": {"local": {"origin": "local", "path": self.path}},
                    "done": True,
                    "effectivePrint": self.unexpected_autostart,
                },
            )
        if path == "api/job":
            self.controls.append(json.loads(await request.aread()))
            return httpx.Response(204)
        assert path == f"api/files/local/{self.path}"
        assert json.loads(await request.aread()) == {"command": "select", "print": True}
        async with self.sessions() as db:
            attempt = await db.scalar(select(ProviderDispatchAttempt))
            assert attempt.phase == DispatchPhase.START_WINDOW and attempt.remote_path == self.path
        self.starts += 1
        raise httpx.ReadTimeout("simulated lost response", request=request)


@pytest.mark.parametrize("test_engine", ["file"], indirect=True)
async def test_exact_host_file_and_restart_require_positive_evidence(
    async_client, test_engine, staged_octoprint, monkeypatch
):
    headers, queue_id, route = staged_octoprint
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    host = SimulatedOctoPrint(sessions)
    monkeypatch.setattr(transport, "printer_http_client", host.client)
    result = await async_client.post(route + "/start", headers=headers, json={"plate_confirmed": True})
    assert result.status_code == 502 and result.json()["detail"]["code"] == "unreachable"
    async with sessions() as db:
        attempt = await db.scalar(select(ProviderDispatchAttempt))
        attempt_id = attempt.id
        assert attempt.provider == "octoprint" and attempt.phase == DispatchPhase.UNKNOWN
        attempt.start_window_at -= timedelta(minutes=1)
        await db.commit()
    result = await async_client.post(route + "/start", headers=headers, json={"plate_confirmed": True})
    assert result.status_code == 409 and result.json()["detail"]["code"] == "device_or_job_already_claimed"

    host.job_state, host.job_path = "Printing", f"another/{host.path}"
    async with host.client() as restarted:
        assert await reconcile_provider_attempt(sessions, restarted, attempt_id) == DispatchPhase.UNKNOWN
        host.job_path, host.origin = host.path, "sdcard"
        assert await reconcile_provider_attempt(sessions, restarted, attempt_id) == DispatchPhase.UNKNOWN
        host.origin = "local"
        assert await reconcile_provider_attempt(sessions, restarted, attempt_id) == DispatchPhase.PRINTING
    host.job_path = f"another/{host.path}"
    blocked = await async_client.post(route + "/controls/pause", headers=headers)
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "different_device_job"
    assert host.controls == []
    host.job_path = host.path
    assert (await async_client.post(route + "/controls/pause", headers=headers)).status_code == 202
    assert host.controls == [{"command": "pause", "action": "pause"}]

    host.job_state = "Operational"
    async with host.client() as restarted:
        assert await reconcile_provider_attempt(sessions, restarted, attempt_id) == DispatchPhase.UNKNOWN
        host.history = {
            "path": host.path,
            "origin": "local",
            "type": "machinecode",
            "prints": {"success": 0, "failure": 1, "last": {"date": datetime.now(UTC).timestamp(), "success": False}},
        }
        assert await reconcile_provider_attempt(sessions, restarted, attempt_id) == DispatchPhase.UNKNOWN
        host.history["prints"] = {
            "success": 1,
            "failure": 0,
            "last": {"date": (datetime.now(UTC) - timedelta(days=1)).timestamp(), "success": True},
        }
        assert await reconcile_provider_attempt(sessions, restarted, attempt_id) == DispatchPhase.UNKNOWN
        host.history["prints"]["last"]["date"] = datetime.now(UTC).timestamp()
        assert await reconcile_provider_attempt(sessions, restarted, attempt_id) == DispatchPhase.COMPLETED
        assert await reconcile_provider_attempt(sessions, restarted, attempt_id) is None
    async with sessions() as db:
        assert (await db.get(PrintQueueItem, queue_id)).status == "completed"
        run = (await db.scalars(select(PrintLogEntry).where(PrintLogEntry.provider_attempt_id == attempt_id))).one()
        # The provider reports no duration, so the derived elapsed time must stay.
        assert run.status == "completed" and run.duration_seconds is not None
    assert host.starts == 1


@pytest.mark.parametrize("autostart", [False, True])
async def test_upload_mismatch_never_sends_start(async_client, test_engine, staged_octoprint, monkeypatch, autostart):
    headers, _, route = staged_octoprint
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    host = SimulatedOctoPrint(sessions)
    host.download = b"X" + _GCODE[1:]
    host.unexpected_autostart = autostart
    monkeypatch.setattr(transport, "printer_http_client", host.client)
    result = await async_client.post(route + "/start", headers=headers, json={"plate_confirmed": True})
    expected = "unexpected_upload_start" if autostart else "unverified_remote_file"
    assert result.status_code == 502 and result.json()["detail"]["code"] == expected
    async with sessions() as db:
        attempt = await db.scalar(select(ProviderDispatchAttempt))
        assert attempt.phase == (DispatchPhase.UNKNOWN if autostart else DispatchPhase.NOT_STARTED)
        assert attempt.start_window_at is None
    assert host.starts == 0


async def test_terminal_notice_completes_only_the_observed_attempt(
    async_client, test_engine, staged_octoprint, monkeypatch
):
    from backend.app.services import provider_print_reconciliation as reconciliation

    headers, queue_id, route = staged_octoprint
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    host = SimulatedOctoPrint(sessions)
    monkeypatch.setattr(transport, "printer_http_client", host.client)
    monkeypatch.setattr(reconciliation, "printer_http_client", host.client)
    notices = 0

    async def terminal(client, target, key, expected_file):
        nonlocal notices
        notices += 1
        assert target.address == "192.168.10.11" and key == "fixture-key"
        assert expected_file.origin == "local" and expected_file.path == host.path
        host.job_state = "Operational"
        return "cancelled"

    monkeypatch.setattr(reconciliation, "wait_for_terminal", terminal)
    assert (
        await async_client.post(route + "/start", headers=headers, json={"plate_confirmed": True})
    ).status_code == 502
    async with sessions() as db:
        attempt_id = (await db.scalar(select(ProviderDispatchAttempt))).id
    await reconciliation._watch_octoprint(sessions, attempt_id)
    assert notices == 0

    host.job_state, host.job_path = "Printing", host.path
    async with host.client() as client:
        assert await reconcile_provider_attempt(sessions, client, attempt_id) == DispatchPhase.PRINTING
    await reconciliation._watch_octoprint(sessions, attempt_id)
    await reconciliation._watch_octoprint(sessions, attempt_id)
    assert notices == 1 and host.starts == 1
    async with sessions() as db:
        assert (await db.get(ProviderDispatchAttempt, attempt_id)).phase == DispatchPhase.CANCELLED
        assert (await db.get(PrintQueueItem, queue_id)).status == "cancelled"
        run = (await db.scalars(select(PrintLogEntry).where(PrintLogEntry.provider_attempt_id == attempt_id))).one()
        assert run.status == "cancelled"


@pytest.mark.parametrize("test_engine", ["file"], indirect=True)
async def test_revocation_during_control_status_read_blocks_only_resume(
    async_client, test_engine, staged_octoprint, monkeypatch
):
    headers, _, route = staged_octoprint
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    host = SimulatedOctoPrint(sessions)
    monkeypatch.setattr(transport, "printer_http_client", host.client)
    result = await async_client.post(route + "/start", headers=headers, json={"plate_confirmed": True})
    assert result.status_code == 502 and result.json()["detail"]["code"] == "unreachable"
    async with sessions() as db:
        attempt = await db.scalar(select(ProviderDispatchAttempt))
        attempt_id, printer_id, digest = attempt.id, attempt.printer_id, attempt.profile_sha256
    host.job_state, host.job_path = "Printing", host.path
    async with host.client() as client:
        assert await reconcile_provider_attempt(sessions, client, attempt_id) == DispatchPhase.PRINTING

    read = asyncio.Event()
    proceed = asyncio.Event()
    original = OctoPrintClient.observe

    async def hold_status(client):
        result = await original(client)
        read.set()
        await proceed.wait()
        return result

    monkeypatch.setattr(OctoPrintClient, "observe", hold_status)
    pause = asyncio.create_task(async_client.post(route + "/controls/pause", headers=headers))
    try:
        await asyncio.wait_for(read.wait(), 3)
        response = await async_client.put(
            f"/api/v1/printer-previews/{printer_id}/gcode-profile/approval",
            headers=headers,
            json={"profile_sha256": digest, "approved": False},
        )
        assert response.status_code == 200 and response.json()["approved"] is False
    finally:
        proceed.set()
        result = await asyncio.wait_for(pause, 3)

    # Pause only stops motion, so a revoked approval must not make the running
    # device job uncontrollable; the read re-checks the device identity only.
    assert result.status_code == 202
    assert host.controls == [{"command": "pause", "action": "pause"}]

    # Resume restarts motion, so the same read must see the live approval.
    monkeypatch.setattr(OctoPrintClient, "observe", original)
    host.job_state = "Paused"
    async with host.client() as client:
        assert await reconcile_provider_attempt(sessions, client, attempt_id) == DispatchPhase.PAUSED
    resumed = await async_client.post(route + "/controls/resume", headers=headers)
    assert resumed.status_code == 409 and resumed.json()["detail"]["code"] == "different_device_job"
    assert host.controls == [{"command": "pause", "action": "pause"}]


@pytest.mark.parametrize("test_engine", ["file"], indirect=True)
async def test_completion_without_a_provider_duration_keeps_the_measured_time(
    async_client, test_engine, staged_octoprint, monkeypatch
):
    headers, queue_id, route = staged_octoprint
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    host = SimulatedOctoPrint(sessions)
    monkeypatch.setattr(transport, "printer_http_client", host.client)
    assert (
        await async_client.post(route + "/start", headers=headers, json={"plate_confirmed": True})
    ).status_code == 502
    async with sessions() as db:
        attempt = await db.scalar(select(ProviderDispatchAttempt))
        attempt_id, archive_id = attempt.id, attempt.archive_id
        archive = await db.get(PrintArchive, archive_id)
        archive.print_time_seconds = 1234
        await db.commit()
    host.job_state, host.job_path = "Printing", host.path
    async with host.client() as client:
        assert await reconcile_provider_attempt(sessions, client, attempt_id) == DispatchPhase.PRINTING
        async with sessions() as db:
            attempt = await db.get(ProviderDispatchAttempt, attempt_id)
            attempt.observed_started_at -= timedelta(seconds=90)
            await db.commit()
        host.job_state = "Operational"
        host.history = {
            "path": host.path,
            "origin": "local",
            "type": "machinecode",
            "prints": {"success": 1, "failure": 0, "last": {"date": datetime.now(UTC).timestamp(), "success": True}},
        }
        assert await reconcile_provider_attempt(sessions, client, attempt_id) == DispatchPhase.COMPLETED
    async with sessions() as db:
        run = (await db.scalars(select(PrintLogEntry).where(PrintLogEntry.provider_attempt_id == attempt_id))).one()
        assert run.status == "completed" and run.duration_seconds == 90 and run.duration_unmeasured is True
        archive = await db.get(PrintArchive, archive_id)
        assert archive.print_time_seconds == 1234
        assert (await db.get(PrintQueueItem, queue_id)).status == "completed"
