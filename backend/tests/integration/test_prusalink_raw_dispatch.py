"""Exercise the API and persisted job identity against a local PrusaLink fixture."""

import hashlib
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.app.core.auth import create_access_token
from backend.app.core.encryption import mfa_encrypt
from backend.app.core.printer_provider_migration import preview_identity_fields
from backend.app.models.print_log import PrintLogEntry
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import PrusaLinkPrinter
from backend.app.models.printer_preview import PrinterPreview
from backend.app.models.provider_dispatch import DispatchPhase, ProviderDispatchAttempt
from backend.app.models.settings import Settings
from backend.app.models.user import User
from backend.app.services.printer_providers import monitor, transport
from backend.app.services.printer_providers.beta import MOONRAKER_BETA_KEY, PRUSALINK_BETA_KEY
from backend.app.services.printer_providers.observation import PrinterObservation
from backend.app.services.provider_print_reconciliation import reconcile_provider_attempt

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
_GCODE = (
    b"; printer_model = Sample\n; printer_settings_id = Test\n; nozzle_diameter = 0.4\n; filament_type = PLA\nG90\n"
)
_SHORT = "PRINTO~1.GCO"


@pytest.fixture
async def raw_prusa(async_client, db_session, monkeypatch):
    owner = User(username="prusa-owner", role="admin")
    printer = PrusaLinkPrinter(**preview_identity_fields("Sample", "prusalink"))
    prusa_switch = Settings(key=PRUSALINK_BETA_KEY, value="true")
    db_session.add_all(
        [
            owner,
            printer,
            prusa_switch,
            Settings(key=MOONRAKER_BETA_KEY, value="false"),
            Settings(key="auth_enabled", value="true"),
        ]
    )
    await db_session.flush()
    preview = PrinterPreview(
        printer_id=printer.id,
        provider="prusalink",
        name="Sample",
        url="http://prusa.simulator.lan",
        address="192.168.100.46",
        encrypted_key=mfa_encrypt("fixture-key"),
    )
    db_session.add(preview)
    await db_session.commit()
    headers = {"Authorization": f"Bearer {create_access_token({'sub': owner.username})}"}

    async def observe(*_):
        return PrinterObservation(activity="idle")

    monkeypatch.setitem(monitor._OBSERVERS, "prusalink", observe)
    try:
        profile = await async_client.put(
            f"/api/v1/printer-previews/{printer.id}/gcode-profile",
            headers=headers,
            json={"name": "Test", "printer_model": "Sample", "nozzle_mm": 0.4},
        )
        assert profile.status_code == 200, profile.text
        sha = profile.json()["raw_gcode_profile"]["sha256"]
        upload = await async_client.post(
            "/api/v1/library/files",
            headers=headers,
            files={"file": ("queued.gcode", _GCODE)},
            params={"beta_raw_gcode": True},
        )
        assert upload.status_code == 200, upload.text
        targets = await async_client.get("/api/v1/printer-previews/?provider=all", headers=headers)
        assert [row["id"] for row in targets.json()] == [printer.id]
        request = {
            "printer_id": printer.id,
            "library_file_id": upload.json()["id"],
            "source_sha256": hashlib.sha256(_GCODE).hexdigest(),
            "profile_sha256": sha,
            "material": "PLA",
            "plate_ready": True,
        }
        queue = "/api/v1/queue/raw-gcode"
        assert (
            await async_client.post(queue, headers=headers, json={**request, "profile_sha256": "0" * 64})
        ).status_code == 409
        staged = await async_client.post(queue, headers=headers, json=request)
        assert staged.status_code == 201, staged.text
        queue_id = staged.json()["id"]
        start = f"/api/v1/printers/{printer.id}/beta-jobs/{queue_id}"
        blocked = await async_client.post(start + "/start", headers=headers, json={"plate_confirmed": True})
        assert blocked.status_code == 403 and blocked.json()["detail"]["code"] == "provider_dispatch_unapproved"
        await db_session.refresh(preview)
        preview.approved_dispatch_profile_sha256 = sha
        await db_session.commit()
        yield headers, queue_id, start, prusa_switch
    finally:
        await monitor.printer_preview_monitor.close()


class SimulatedPrinter:
    def __init__(self, sessions, scenario):
        self.sessions = sessions
        self.scenario = scenario
        self.path = ""
        self.starts = 0
        self.controls = []
        self.state = "IDLE"
        self.status_id = 17
        self.job_id = 17
        self.folder = "/usb"
        self.empty_detail = False

    def client(self):
        return httpx.AsyncClient(transport=httpx.MockTransport(self.respond), trust_env=False)

    async def respond(self, request):
        path = request.url.path
        assert request.url.host == "192.168.100.46"
        assert request.headers["Host"] == "prusa.simulator.lan"
        assert request.headers["X-Api-Key"] == "fixture-key"
        if path == "/api/v1/storage":
            return httpx.Response(
                200,
                json={
                    "storage_list": [
                        {
                            "path": "/usb/",
                            "type": "USB",
                            "available": not (self.path and self.scenario == "no_usb"),
                            "read_only": False,
                        }
                    ],
                },
            )
        if path == "/api/v1/status":
            return httpx.Response(200, json={"printer": {"state": self.state}, "job": {"id": self.status_id}})
        if path == "/api/v1/job":
            return (
                httpx.Response(204)
                if self.empty_detail
                else httpx.Response(
                    200,
                    json={
                        "id": self.job_id,
                        "state": self.state,
                        "file": {"display_name": self.path, "name": _SHORT, "path": self.folder},
                    },
                )
            )
        if path == "/usb/" + _SHORT:
            return httpx.Response(200, content=_GCODE if self.scenario != "changed_file" else b"X" + _GCODE[1:])
        if request.method == "PUT" and path.endswith("/pause"):
            self.controls.append(path)
            return httpx.Response(204)
        assert path.startswith("/api/v1/files/usb/printops-")
        if request.method == "PUT":
            self.path = path.rsplit("/", 1)[1]
            assert request.headers["Print-After-Upload"] == "?0"
            assert request.headers["Overwrite"] == "?0"
            assert await request.aread() == _GCODE
            return httpx.Response(201)
        assert path.endswith(self.path)
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "display_name": self.path,
                    "name": _SHORT,
                    "ro": False,
                    "type": "PRINT_FILE",
                    "size": len(_GCODE),
                    "refs": {"download": "/usb/" + _SHORT},
                },
            )
        assert request.method == "POST"
        self.starts += 1
        async with self.sessions() as db:
            attempt = await db.scalar(select(ProviderDispatchAttempt))
            assert attempt.phase == DispatchPhase.START_WINDOW
            assert attempt.remote_file_alias == _SHORT and self.path == attempt.remote_path
        if self.scenario == "lost_ack":
            raise httpx.ReadTimeout("simulated failure", request=request)
        return httpx.Response(204)


@pytest.mark.parametrize(
    ("scenario", "error", "status"),
    [("no_usb", "storage_unavailable", 409), ("changed_file", "unverified_remote_file", 502)],
)
async def test_usb_or_byte_change_refuses_start(
    async_client, test_engine, raw_prusa, monkeypatch, scenario, error, status
):
    headers, queue_id, route, _ = raw_prusa
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    printer = SimulatedPrinter(sessions, scenario)
    monkeypatch.setattr(transport, "printer_http_client", printer.client)
    assert (await async_client.get(f"/api/v1/queue/{queue_id}", headers=headers)).json()["raw_gcode_dispatch_available"]
    result = await async_client.post(route + "/start", headers=headers, json={"plate_confirmed": True})
    assert result.status_code == status and result.json()["detail"]["code"] == error
    async with sessions() as db:
        attempt = await db.scalar(select(ProviderDispatchAttempt))
        assert attempt.phase == DispatchPhase.NOT_STARTED and attempt.remote_file_alias is None
    assert printer.starts == 0


@pytest.mark.parametrize("test_engine", ["file"], indirect=True)
async def test_prusalink_lost_ack_records_only_an_exact_known_job_after_restart(
    async_client, test_engine, raw_prusa, monkeypatch
):
    headers, queue_id, route, _ = raw_prusa
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    printer = SimulatedPrinter(sessions, "lost_ack")
    monkeypatch.setattr(transport, "printer_http_client", printer.client)
    refused = await async_client.post(route + "/start", headers=headers, json={"plate_confirmed": True})
    assert refused.status_code == 502
    assert refused.json()["detail"]["code"] == "unreachable"
    retry = await async_client.post(route + "/start", headers=headers, json={"plate_confirmed": True})
    assert retry.status_code == 409 and retry.json()["detail"]["code"] == "device_or_job_already_claimed"
    async with sessions() as db:
        attempt = await db.scalar(select(ProviderDispatchAttempt))
        attempt_id = attempt.id
        assert attempt.phase == DispatchPhase.UNKNOWN and attempt.provider == "prusalink"
        attempt.start_window_at -= timedelta(minutes=1)
        await db.commit()

    printer.state = "FINISHED"
    async with printer.client() as client:
        assert await reconcile_provider_attempt(sessions, client, attempt_id) == DispatchPhase.UNKNOWN
    printer.state = "PRINTING"
    async with printer.client() as client:
        assert await reconcile_provider_attempt(sessions, client, attempt_id) == DispatchPhase.PRINTING
    async with sessions() as db:
        assert (await db.get(ProviderDispatchAttempt, attempt_id)).external_job_id == "17"

    printer.folder = "/usb/another"
    refused = await async_client.post(route + "/controls/pause", headers=headers)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "different_device_job"
    assert not printer.controls
    printer.folder = "/usb"
    assert (await async_client.post(route + "/controls/pause", headers=headers)).status_code == 202
    assert printer.controls == ["/api/v1/job/17/pause"]

    assert (
        await async_client.put("/api/v1/settings/prusalink-beta", headers=headers, json={"enabled": False})
    ).status_code == 200
    printer.state = "FINISHED"
    printer.empty_detail = True
    async with printer.client() as client:
        assert await reconcile_provider_attempt(sessions, client, attempt_id) == DispatchPhase.UNKNOWN
    printer.empty_detail = False
    printer.job_id = 18
    async with printer.client() as client:
        assert await reconcile_provider_attempt(sessions, client, attempt_id) == DispatchPhase.UNKNOWN
    async with sessions() as db:
        assert await db.scalar(select(PrintLogEntry.id)) is None
    printer.job_id = 17
    async with printer.client() as client:
        assert await reconcile_provider_attempt(sessions, client, attempt_id) == DispatchPhase.COMPLETED
        assert await reconcile_provider_attempt(sessions, client, attempt_id) is None
    async with sessions() as db:
        assert (await db.get(PrintQueueItem, queue_id)).status == "completed"
        assert (
            len((await db.scalars(select(PrintLogEntry).where(PrintLogEntry.provider_attempt_id == attempt_id))).all())
            == 1
        )
    assert printer.starts == 1
