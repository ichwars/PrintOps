"""Exercise the API and persisted job identity against a local PrusaLink fixture."""

import asyncio
import hashlib
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.app.api.routes.library import to_absolute_path
from backend.app.core.auth import create_access_token
from backend.app.core.encryption import mfa_encrypt
from backend.app.core.permissions import Permission
from backend.app.core.printer_provider_migration import preview_identity_fields
from backend.app.models.archive import PrintArchive
from backend.app.models.group import Group
from backend.app.models.library import LibraryFile, LibraryFolder
from backend.app.models.print_log import PrintLogEntry
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import PrusaLinkPrinter
from backend.app.models.printer_preview import PrinterPreview
from backend.app.models.provider_dispatch import DispatchPhase, ProviderDispatchAttempt
from backend.app.models.settings import Settings
from backend.app.models.user import User
from backend.app.services import provider_print_reconciliation
from backend.app.services.printer_providers import beta, monitor, transport
from backend.app.services.printer_providers.beta import MOONRAKER_BETA_KEY, PRUSALINK_BETA_KEY
from backend.app.services.printer_providers.observation import PrinterObservation
from backend.app.services.printer_providers.prusalink import PrusaLinkClient
from backend.app.services.printer_providers.transport import PrinterTarget, ProviderError
from backend.app.services.provider_print_reconciliation import reconcile_provider_attempt
from backend.tests._fixtures.bgcode import make_bgcode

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
    def __init__(self, sessions, scenario, *, content=_GCODE, alias=_SHORT, on_upload=None):
        self.sessions = sessions
        self.scenario = scenario
        self.content = content
        self.alias = alias
        self.on_upload = on_upload
        self.uploads = 0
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
                        "file": {"display_name": self.path, "name": self.alias, "path": self.folder},
                    },
                )
            )
        if path == "/usb/" + self.alias:
            return httpx.Response(
                200, content=self.content if self.scenario != "changed_file" else b"X" + self.content[1:]
            )
        if request.method == "PUT" and path.endswith("/pause"):
            self.controls.append(path)
            return httpx.Response(204)
        assert path.startswith("/api/v1/files/usb/printops-")
        if request.method == "PUT":
            self.path = path.rsplit("/", 1)[1]
            assert request.headers["Print-After-Upload"] == "?0"
            assert request.headers["Overwrite"] == "?0"
            assert await request.aread() == self.content
            self.uploads += 1
            if self.on_upload is not None:
                await self.on_upload()
            return httpx.Response(201)
        assert path.endswith(self.path)
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "display_name": self.path,
                    "name": self.alias,
                    "ro": False,
                    "type": "PRINT_FILE",
                    "size": len(self.content),
                    "refs": {"download": "/usb/" + self.alias},
                },
            )
        assert request.method == "POST"
        self.starts += 1
        async with self.sessions() as db:
            attempt = await db.scalar(
                select(ProviderDispatchAttempt).where(ProviderDispatchAttempt.remote_path == self.path)
            )
            assert attempt.phase == DispatchPhase.START_WINDOW
            assert attempt.remote_file_alias == self.alias and self.path == attempt.remote_path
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


async def test_bgcode_storage_round_trips_bytes_and_cannot_reach_the_printer(
    async_client, db_session, raw_prusa, printer_factory, monkeypatch
):
    headers, queue_id, _, _ = raw_prusa
    content = make_bgcode()
    digest = hashlib.sha256(content).hexdigest()
    library_url = "/api/v1/library/files"
    params = {"beta_raw_gcode": True}
    request = {"headers": headers, "files": {"file": ("sample.BGCODE", content, "application/octet-stream")}}
    original_job = await db_session.get(PrintQueueItem, queue_id)
    printer_id = original_job.printer_id
    profile_digest = original_job.raw_gcode_binding["profile_sha256"]

    def reject_request(request):
        pytest.fail(f"Storage-only file reached the simulated printer: {request.method} {request.url.path}")

    def client():
        return httpx.AsyncClient(transport=httpx.MockTransport(reject_request), trust_env=False)

    monkeypatch.setattr(transport, "printer_http_client", client)
    assert (await async_client.post(library_url, **request)).status_code == 400
    assert (await async_client.post(library_url, params=params, files=request["files"])).status_code == 401
    corrupt = {"file": ("truncated.bgcode", content[:-1], "application/octet-stream")}
    rejected = await async_client.post(library_url, params=params, headers=headers, files=corrupt)
    assert rejected.status_code == 400 and "Truncated" in rejected.json()["detail"]
    assert await db_session.scalar(select(LibraryFile.id).where(LibraryFile.filename == "truncated.bgcode")) is None

    external = LibraryFolder(name="External", is_external=True)
    db_session.add(external)
    await db_session.commit()
    assert (
        await async_client.post(library_url, params={**params, "folder_id": external.id}, **request)
    ).status_code == 400

    stored = await async_client.post(library_url, params=params, **request)
    assert stored.status_code == 200, stored.text
    upload = stored.json()
    assert upload["filename"] == "sample.BGCODE" and upload["file_type"] == "bgcode"
    assert upload["metadata"] == {"bgcode": {"version": 1, "crc32": True, "block_count": 4}}
    entry = await db_session.get(LibraryFile, upload["id"])
    assert not entry.is_external and entry.file_size == len(content)
    assert entry.file_hash == digest and entry.file_path.endswith(".bgcode")
    assert to_absolute_path(entry.file_path).read_bytes() == content
    download = await async_client.get(f"{library_url}/{entry.id}/download", headers=headers)
    assert download.status_code == 200 and download.content == content

    stage = await async_client.post(
        "/api/v1/queue/raw-gcode",
        headers=headers,
        json={
            "printer_id": printer_id,
            "library_file_id": entry.id,
            "source_sha256": digest,
            "profile_sha256": profile_digest,
            "material": "PLA",
            "plate_ready": True,
        },
    )
    assert stage.status_code == 409 and "G-code source" in stage.json()["detail"]
    other = await printer_factory()
    conventional = await async_client.post(
        "/api/v1/queue/", headers=headers, json={"printer_id": other.id, "library_file_id": entry.id}
    )
    assert conventional.status_code == 400 and "compatible beta" in conventional.json()["detail"]
    assert (await db_session.scalars(select(ProviderDispatchAttempt))).all() == []

    async with client() as http:
        simulator = PrusaLinkClient(
            http, PrinterTarget("http://prusa.simulator.lan", "192.168.100.46"), api_key="fixture"
        )
        with pytest.raises(ProviderError, match="invalid_attempt_path"):
            await simulator.upload("/usb", "printops-" + "0" * 32 + ".bgcode", content)


async def test_bgcode_storage_requires_prusalink_even_when_another_beta_is_on(async_client, db_session, raw_prusa):
    headers, _, _, prusa_switch = raw_prusa
    prusa_switch.value = "false"
    moonraker_switch = await db_session.scalar(select(Settings).where(Settings.key == MOONRAKER_BETA_KEY))
    moonraker_switch.value = "true"
    await db_session.commit()

    response = await async_client.post(
        "/api/v1/library/files",
        params={"beta_raw_gcode": True},
        headers=headers,
        files={"file": ("blocked.bgcode", make_bgcode())},
    )
    assert response.status_code == 403 and "PrusaLink" in response.json()["detail"]
    assert await db_session.scalar(select(LibraryFile.id).where(LibraryFile.filename == "blocked.bgcode")) is None


@pytest.fixture
async def binary_queue(async_client, db_session, raw_prusa, monkeypatch):
    headers, text_queue_id, _, _ = raw_prusa
    text_job = await db_session.get(PrintQueueItem, text_queue_id)
    printer_id = text_job.printer_id
    profile_digest = text_job.raw_gcode_binding["profile_sha256"]
    content = make_bgcode()
    digest = hashlib.sha256(content).hexdigest()
    library = await async_client.post(
        "/api/v1/library/files",
        headers=headers,
        params={"beta_raw_gcode": True},
        files={"file": ("sample.bgcode", content)},
    )
    assert library.status_code == 200, library.text
    library_id = library.json()["id"]
    detail = await async_client.get(f"/api/v1/library/files/{library_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["file_type"] == "bgcode" and detail.json()["file_hash"] == digest
    assert detail.json()["metadata"]["bgcode"]["version"] == 1
    queue_url = "/api/v1/queue/raw-gcode"
    queue_data = {
        "printer_id": printer_id,
        "source_sha256": digest,
        "profile_sha256": profile_digest,
        "material": "PLA",
        "plate_ready": True,
    }

    monkeypatch.setattr(beta, "_PRUSALINK_BGCODE_RELEASED", True)
    source_data = {**queue_data, "library_file_id": library_id}
    needs_confirmation = await async_client.post(queue_url, headers=headers, json=source_data)
    assert needs_confirmation.status_code == 409
    assert needs_confirmation.json()["detail"]["code"] == "raw_gcode_metadata_missing"
    staged = await async_client.post(queue_url, headers=headers, json={**source_data, "confirm_missing_metadata": True})
    assert staged.status_code == 201, staged.text
    return headers, text_queue_id, staged.json()["id"], queue_data, library_id, content


@pytest.mark.parametrize("test_engine", ["file"], indirect=True)
@pytest.mark.parametrize("revoke_while_printing", [False, True])
async def test_bgcode_app_queue_archives_and_books_once_after_reconnect(
    async_client, db_session, test_engine, binary_queue, monkeypatch, revoke_while_printing
):
    headers, text_queue_id, queue_id, queue_data, library_id, content = binary_queue
    printer_id = queue_data["printer_id"]
    profile_digest = queue_data["profile_sha256"]
    digest = queue_data["source_sha256"]
    queue_url = "/api/v1/queue/raw-gcode"
    job_url = f"/api/v1/printers/{printer_id}/beta-jobs/{queue_id}"
    approval_url = f"/api/v1/printer-previews/{printer_id}/gcode-profile/approval?file_type=bgcode"
    approval = {"profile_sha256": profile_digest, "approved": True}
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    simulator = SimulatedPrinter(sessions, "lost_ack", content=content, alias="PRINTO~1.BGC")
    monkeypatch.setattr(transport, "printer_http_client", simulator.client)

    async def start():
        return await async_client.post(job_url + "/start", headers=headers, json={"plate_confirmed": True})

    async def reconcile(attempt_id):
        async with simulator.client() as client:
            return await reconcile_provider_attempt(sessions, client, attempt_id)

    async def approval_view():
        previews = await async_client.get("/api/v1/printer-previews/?provider=prusalink", headers=headers)
        assert previews.status_code == 200
        return previews.json()[0]

    monkeypatch.setattr(beta, "_PRUSALINK_BGCODE_RELEASED", False)
    metadata = await approval_view()
    assert not metadata["bgcode_approval_available"] and not metadata["bgcode_profile_approved"]
    assert "bgcode_staging_available" not in metadata
    view = await async_client.get(f"/api/v1/queue/{queue_id}", headers=headers)
    assert not view.json()["raw_gcode_dispatch_available"]
    denied = await start()
    assert denied.status_code == 409 and denied.json()["detail"]["code"] == "unverified_source"
    assert simulator.uploads == simulator.starts == 0
    assert (await async_client.put(approval_url, headers=headers, json=approval)).status_code == 403

    monkeypatch.setattr(beta, "_PRUSALINK_BGCODE_RELEASED", True)
    denied = await start()
    assert denied.status_code == 403 and denied.json()["detail"]["code"] == "provider_dispatch_unapproved"
    assert (await async_client.put(approval_url, json=approval)).status_code == 401
    viewer = User(
        username="bgcode-viewer-fixture",
        role="user",
        groups=[Group(name="Prusa simulator readers", permissions=[Permission.PRINTERS_READ.value])],
        allowed_printer_ids=[printer_id],
    )
    db_session.add(viewer)
    await db_session.commit()
    scoped_headers = {"Authorization": f"Bearer {create_access_token({'sub': viewer.username})}"}
    targets = await async_client.get("/api/v1/printer-previews/?provider=all", headers=scoped_headers)
    assert targets.status_code == 200 and [target["id"] for target in targets.json()] == [printer_id]
    assert targets.json()[0]["bgcode_staging_available"] is True
    assert "bgcode_approval_available" not in targets.json()[0]
    assert "can_dispatch_bgcode" not in targets.json()[0]
    assert (await async_client.put(approval_url, headers=scoped_headers, json=approval)).status_code == 403
    stale = await async_client.put(approval_url, headers=headers, json={**approval, "profile_sha256": "0" * 64})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "profile_changed"
    granted = await async_client.put(approval_url, headers=headers, json=approval)
    assert granted.status_code == 200 and granted.json() == approval
    metadata = await approval_view()
    assert metadata["bgcode_approval_available"] and metadata["bgcode_profile_approved"]
    assert metadata["can_dispatch_bgcode"]
    view = await async_client.get(f"/api/v1/queue/{queue_id}", headers=headers)
    assert view.json()["raw_gcode_dispatch_available"]
    response = await start()
    assert response.status_code == 502 and response.json()["detail"]["code"] == "unreachable"
    retry = await start()
    assert retry.status_code == 409 and retry.json()["detail"]["code"] == "device_or_job_already_claimed"
    assert simulator.uploads == simulator.starts == 1

    async with sessions() as db:
        attempt = await db.scalar(select(ProviderDispatchAttempt).where(ProviderDispatchAttempt.queue_id == queue_id))
        attempt_id, archive_id = attempt.id, attempt.archive_id
        assert attempt.phase == DispatchPhase.UNKNOWN
        assert attempt.remote_path == f"printops-{attempt_id}.bgcode" == simulator.path
        assert attempt.remote_file_alias == simulator.alias and attempt.source_sha256 == digest
        archive = await db.get(PrintArchive, archive_id)
        assert archive.content_hash == digest and archive.filename == "sample.bgcode"
        assert archive.file_path.endswith("/source.bgcode") and archive.source_library_file_id == library_id
        assert archive.extra_data == {"bgcode": {"version": 1, "crc32": True, "block_count": 4}}
        assert to_absolute_path(archive.file_path).read_bytes() == content
        assert await db.scalar(select(PrintLogEntry.id)) is None
        attempt.start_window_at -= timedelta(minutes=1)
        await db.commit()

    downloaded = await async_client.get(f"/api/v1/archives/{archive_id}/download", headers=headers)
    assert downloaded.status_code == 200 and downloaded.content == content
    assert downloaded.headers["Content-Type"] == "application/octet-stream"
    assert "sample.bgcode" in downloaded.headers["Content-Disposition"]
    archived = await async_client.get(f"/api/v1/archives/{archive_id}", headers=headers)
    assert archived.status_code == 200
    assert archived.json()["content_hash"] == digest
    assert archived.json()["extra_data"]["bgcode"]["version"] == 1

    if revoke_while_printing:
        simulator.state = "PRINTING"
        # The background poll must select an approved binary attempt by its own hash.
        monkeypatch.setattr(provider_print_reconciliation, "printer_http_client", simulator.client)
        await provider_print_reconciliation._reconciliation_cycle(sessions)
        async with sessions() as db:
            assert (await db.get(ProviderDispatchAttempt, attempt_id)).phase == DispatchPhase.PRINTING

    monkeypatch.setattr(beta, "_PRUSALINK_BGCODE_RELEASED", False)
    metadata = await approval_view()
    assert not metadata["bgcode_approval_available"] and metadata["bgcode_profile_approved"]
    assert not metadata["can_dispatch_bgcode"]
    for _ in range(2):
        revoked = await async_client.put(approval_url, headers=headers, json={**approval, "approved": False})
        assert revoked.status_code == 200, revoked.text
    metadata = await approval_view()
    assert not metadata["bgcode_approval_available"] and not metadata["bgcode_profile_approved"]
    assert metadata["can_dispatch_raw_gcode"]
    async with sessions() as db:
        preview = await db.scalar(select(PrinterPreview).where(PrinterPreview.printer_id == printer_id))
        assert preview.approved_bgcode_profile_sha256 is None
        assert preview.approved_dispatch_profile_sha256 == profile_digest
        assert (await db.get(ProviderDispatchAttempt, attempt_id)).approval_revoked is True
    text_view = await async_client.get(f"/api/v1/queue/{text_queue_id}", headers=headers)
    assert text_view.json()["raw_gcode_dispatch_available"]

    if not revoke_while_printing:
        simulator.state = "FINISHED"
        assert await reconcile(attempt_id) == DispatchPhase.UNKNOWN
        simulator.state = "PRINTING"
        assert await reconcile(attempt_id) == DispatchPhase.PRINTING
    paused = await async_client.post(job_url + "/controls/pause", headers=headers)
    assert paused.status_code == 202, paused.text
    simulator.state = "PAUSED"
    assert await reconcile(attempt_id) == DispatchPhase.PAUSED
    blocked_resume = await async_client.post(job_url + "/controls/resume", headers=headers)
    assert blocked_resume.status_code == 409 and simulator.controls == ["/api/v1/job/17/pause"]
    simulator.state = "FINISHED"
    simulator.job_id = 18
    assert await reconcile(attempt_id) == DispatchPhase.UNKNOWN
    simulator.job_id = 17
    simulator.empty_detail = True
    assert await reconcile(attempt_id) == DispatchPhase.UNKNOWN
    simulator.empty_detail = False
    results = await asyncio.gather(reconcile(attempt_id), reconcile(attempt_id))
    assert results.count(DispatchPhase.COMPLETED) == 1 and results.count(None) == 1
    assert await reconcile(attempt_id) is None
    assert simulator.uploads == simulator.starts == 1

    async with sessions() as db:
        item = await db.get(PrintQueueItem, queue_id)
        attempt = await db.get(ProviderDispatchAttempt, attempt_id)
        archive = await db.get(PrintArchive, archive_id)
        row = await db.get(LibraryFile, library_id)
        assert item.status == archive.status == attempt.phase == "completed"
        assert item.archive_id == archive_id and attempt.external_job_id == "17"
        assert item.completed_at == archive.completed_at == attempt.closed_at
        assert archive.filament_used_grams is None and row.print_count == 1
        logs = (await db.scalars(select(PrintLogEntry).where(PrintLogEntry.provider_attempt_id == attempt_id))).all()
        assert len(logs) == 1 and logs[0].archive_id == archive_id
        assert len((await db.scalars(select(PrintArchive).where(PrintArchive.content_hash == digest))).all()) == 1
        to_absolute_path(row.file_path).write_bytes(b"changed library original")
        archive_path = to_absolute_path(archive.file_path)

    monkeypatch.setattr(beta, "_PRUSALINK_BGCODE_RELEASED", True)
    archive_stage = await async_client.post(
        queue_url, headers=headers, json={**queue_data, "archive_id": archive_id, "confirm_missing_metadata": True}
    )
    assert archive_stage.status_code == 201, archive_stage.text
    assert (await async_client.put(approval_url, headers=headers, json=approval)).status_code == 200
    archive_path.write_bytes(b"changed archived original")
    reprint_url = f"/api/v1/printers/{printer_id}/beta-jobs/{archive_stage.json()['id']}/start"
    refused = await async_client.post(reprint_url, headers=headers, json={"plate_confirmed": True})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "unverified_source"
    assert simulator.uploads == simulator.starts == 1

    # A fresh queue entry can start from the original archive even after the
    # library copy changed. The simulator verifies exact bytes and no autostart.
    archive_path.write_bytes(content)
    reprint = await async_client.post(
        queue_url, headers=headers, json={**queue_data, "archive_id": archive_id, "confirm_missing_metadata": True}
    )
    assert reprint.status_code == 201, reprint.text
    reprint_id = reprint.json()["id"]
    reprint_device = SimulatedPrinter(sessions, "lost_ack", content=content, alias="PRINTO~2.BGC")
    reprint_device.job_id = reprint_device.status_id = 18
    monkeypatch.setattr(transport, "printer_http_client", reprint_device.client)
    result = await async_client.post(
        f"/api/v1/printers/{printer_id}/beta-jobs/{reprint_id}/start",
        headers=headers,
        json={"plate_confirmed": True},
    )
    assert result.status_code == 502 and result.json()["detail"]["code"] == "unreachable"
    assert reprint_device.uploads == reprint_device.starts == 1
    async with sessions() as db:
        reprint_attempt = await db.scalar(
            select(ProviderDispatchAttempt).where(ProviderDispatchAttempt.queue_id == reprint_id)
        )
        assert reprint_attempt.archive_id == archive_id and reprint_attempt.source_sha256 == digest
        assert reprint_attempt.phase == DispatchPhase.UNKNOWN and reprint_attempt.remote_path.endswith(".bgcode")
    async with reprint_device.client() as client:
        reprint_device.state = "PRINTING"
        assert await reconcile_provider_attempt(sessions, client, reprint_attempt.id) == DispatchPhase.PRINTING
        reprint_device.state = "FINISHED"
        assert await reconcile_provider_attempt(sessions, client, reprint_attempt.id) == DispatchPhase.COMPLETED
        assert await reconcile_provider_attempt(sessions, client, reprint_attempt.id) is None
    async with sessions() as db:
        reprint_logs = (
            await db.scalars(select(PrintLogEntry).where(PrintLogEntry.provider_attempt_id == reprint_attempt.id))
        ).all()
        assert len(reprint_logs) == 1 and reprint_logs[0].archive_id == archive_id


@pytest.mark.parametrize("test_engine", ["file"], indirect=True)
async def test_bgcode_reapproval_during_upload_does_not_clear_revocation(
    async_client, test_engine, binary_queue, monkeypatch
):
    headers, _, queue_id, queue_data, _, content = binary_queue
    printer_id = queue_data["printer_id"]
    profile_digest = queue_data["profile_sha256"]
    approval_url = f"/api/v1/printer-previews/{printer_id}/gcode-profile/approval"
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)

    async def approval(file_type, approved):
        response = await async_client.put(
            approval_url,
            headers=headers,
            params={"file_type": file_type},
            json={"profile_sha256": profile_digest, "approved": approved},
        )
        assert response.status_code == 200, response.text

    async def on_upload():
        await approval("gcode", False)
        async with sessions() as db:
            attempt = await db.scalar(select(ProviderDispatchAttempt))
            assert attempt.file_type == "bgcode" and not attempt.approval_revoked
        await approval("bgcode", False)
        await approval("bgcode", True)

    await approval("bgcode", True)
    simulator = SimulatedPrinter(sessions, "ok", content=content, alias="PRINTO~1.BGC", on_upload=on_upload)
    monkeypatch.setattr(transport, "printer_http_client", simulator.client)
    result = await async_client.post(
        f"/api/v1/printers/{printer_id}/beta-jobs/{queue_id}/start", headers=headers, json={"plate_confirmed": True}
    )
    assert result.status_code == 409 and result.json()["detail"]["code"] == "start_not_authorized"
    assert simulator.uploads == 1 and simulator.starts == 0

    async with sessions() as db:
        attempt = await db.scalar(select(ProviderDispatchAttempt))
        preview = await db.scalar(select(PrinterPreview).where(PrinterPreview.printer_id == printer_id))
        assert attempt.phase == DispatchPhase.NOT_STARTED and attempt.approval_revoked
        assert preview.approved_bgcode_profile_sha256 == profile_digest
        assert preview.approved_dispatch_profile_sha256 is None


async def test_bgcode_approval_is_cleared_on_profile_change(async_client, db_session, raw_prusa, monkeypatch):
    headers, queue_id, _, _ = raw_prusa
    item = await db_session.get(PrintQueueItem, queue_id)
    profile_url = f"/api/v1/printer-previews/{item.printer_id}/gcode-profile"
    approval_url = profile_url + "/approval?file_type=bgcode"
    body = {"profile_sha256": item.raw_gcode_binding["profile_sha256"], "approved": True}
    monkeypatch.setattr(beta, "_PRUSALINK_BGCODE_RELEASED", True)
    assert (await async_client.put(approval_url, headers=headers, json=body)).status_code == 200
    updated = await async_client.put(
        profile_url, headers=headers, json={"name": "Test", "printer_model": "Sample", "nozzle_mm": 0.6}
    )
    assert updated.status_code == 200
    view = updated.json()
    assert not view["can_dispatch_bgcode"] and not view["can_dispatch_raw_gcode"]
    assert view["raw_gcode_profile"]["sha256"] != body["profile_sha256"]
    assert (await async_client.put(approval_url, headers=headers, json=body)).status_code == 409
    approval = await db_session.scalar(select(PrinterPreview.approved_bgcode_profile_sha256))
    assert approval is None
