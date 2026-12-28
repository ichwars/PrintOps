"""Simulate Moonraker at the boundary of the actual raw-file dispatch."""

import hashlib
import re
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.app.core.auth import create_access_token
from backend.app.core.config import settings
from backend.app.core.printer_provider_migration import moonraker_identity_fields
from backend.app.models.library import LibraryFile
from backend.app.models.print_log import PrintLogEntry
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import MoonrakerPrinter
from backend.app.models.printer_preview import PrinterPreview
from backend.app.models.provider_dispatch import DispatchPhase, ProviderDispatchAttempt
from backend.app.models.settings import Settings
from backend.app.models.user import User
from backend.app.services.printer_providers.monitor import MOONRAKER_BETA_KEY
from backend.app.services.printer_providers.moonraker_jobs import MoonrakerJobClient
from backend.app.services.printer_providers.transport import PrinterTarget, ProviderError, verify_timeout
from backend.app.services.provider_raw_gcode_dispatch import dispatch_staged_raw_job, resolve_uncertain_raw_job
from backend.app.services.raw_gcode_compatibility import StoredRawGcodePrinterProfile
from backend.app.utils.library_files import MAX_RAW_GCODE_BYTES, inspect_raw_gcode

_PAYLOAD = (
    b"; printer_model = Sample\n; printer_settings_id = Test\n; nozzle_diameter = 0.4\n; filament_type = PLA\nG90\n"
)
_HASH = hashlib.sha256(_PAYLOAD).hexdigest()


@pytest.fixture
async def staged_job(db_session):
    user = User(username="sample-owner", role="admin")
    printer = MoonrakerPrinter(**moonraker_identity_fields("Sample"))
    db_session.add_all([user, printer, Settings(key=MOONRAKER_BETA_KEY, value="true")])
    await db_session.flush()
    profile = StoredRawGcodePrinterProfile(name="Test", printer_model="Sample", nozzle_mm=0.4, binding_id=uuid4())
    source_path = settings.archive_dir / "library" / "files" / (uuid4().hex + ".gcode")
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_bytes(_PAYLOAD)
    file = LibraryFile(
        filename="fixture.gcode",
        file_path=source_path.relative_to(settings.base_dir).as_posix(),
        file_type="gcode",
        file_size=len(_PAYLOAD),
        file_hash=_HASH,
        created_by_id=user.id,
        file_metadata={"raw_gcode": inspect_raw_gcode(_PAYLOAD)},
    )
    db_session.add_all(
        [
            file,
            PrinterPreview(
                printer_id=printer.id,
                provider="moonraker",
                name="Sample",
                url="http://simulator.lan:7125",
                address="192.168.100.45",
                raw_gcode_profile=profile.model_dump(mode="json"),
                approved_dispatch_profile_sha256=profile.sha256,
            ),
        ]
    )
    await db_session.flush()
    item = PrintQueueItem(
        printer_id=printer.id,
        created_by_id=user.id,
        library_file_id=file.id,
        manual_start=True,
        raw_gcode_binding={
            "printer_id": printer.id,
            "profile_sha256": profile.sha256,
            "source_sha256": _HASH,
            "plate_ready": True,
            "material": "PLA",
            "confirmed_metadata_fields": [],
        },
    )
    db_session.add(item)
    await db_session.commit()
    return {"queue_id": item.id, "printer_id": printer.id, "operator_id": user.id, "plate_confirmed": True}


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize(
    ("scenario", "error", "phase", "starts"),
    [
        ("ok", None, DispatchPhase.ACKNOWLEDGED, 1),
        ("modified", "unverified_remote_file", DispatchPhase.NOT_STARTED, 0),
        ("disabled", "provider_beta_disabled", DispatchPhase.NOT_STARTED, 0),
        ("reapproved", "start_not_authorized", DispatchPhase.NOT_STARTED, 0),
        ("busy", "printer_not_idle", DispatchPhase.NOT_STARTED, 0),
        ("timeout", "unreachable", DispatchPhase.UNKNOWN, 1),
    ],
)
async def test_raw_dispatch_uploads_only_to_the_bound_target_and_starts_at_most_once(
    test_engine, staged_job, scenario, error, phase, starts, async_client
):
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    if scenario == "reapproved":
        async with sessions() as db:
            db.add(Settings(key="auth_enabled", value="true"))
            profile_sha256 = await db.scalar(select(PrinterPreview.approved_dispatch_profile_sha256))
            await db.commit()
        headers = {"Authorization": f"Bearer {create_access_token({'sub': 'sample-owner'})}"}
        approval_path = f"/api/v1/printer-previews/{staged_job['printer_id']}/gcode-profile/approval"
    requests = []
    uploaded_path = ""

    async def simulate(request):
        nonlocal uploaded_path
        assert request.url.host == "192.168.100.45"
        assert request.headers["host"] == "simulator.lan:7125"
        requests.append(request.url.path)
        if request.url.path == "/server/files/upload":
            assert request.method == "POST"
            body = await request.aread()
            assert b'name="print"\r\n\r\nfalse\r\n' in body
            assert b'name="checksum"\r\n\r\n' + _HASH.encode() in body
            assert _PAYLOAD in body
            uploaded_path = re.search(rb'filename="(printops-[a-f0-9]{32}\.gcode)"', body)[1].decode()
            if scenario == "disabled":
                async with sessions() as db:
                    (await db.scalar(select(Settings).where(Settings.key == MOONRAKER_BETA_KEY))).value = "false"
                    await db.commit()
            if scenario == "reapproved":
                for approved in (False, True):
                    result = await async_client.put(
                        approval_path, headers=headers, json={"profile_sha256": profile_sha256, "approved": approved}
                    )
                    assert result.status_code == 200, result.text
            return httpx.Response(
                201,
                json={
                    "print_started": False,
                    "print_queued": False,
                    "item": {"root": "gcodes", "path": uploaded_path, "size": len(_PAYLOAD)},
                },
            )
        if request.url.path == f"/server/files/gcodes/{uploaded_path}":
            return httpx.Response(200, content=_PAYLOAD if scenario != "modified" else _PAYLOAD[:-1] + b"X")
        if request.url.path == "/printer/objects/query":
            return httpx.Response(
                200,
                json={
                    "result": {
                        "status": {
                            "webhooks": {"state": "ready"},
                            "virtual_sdcard": {"is_active": scenario == "busy"},
                            "print_stats": {"state": "printing" if scenario == "busy" else "standby", "filename": ""},
                        }
                    }
                },
            )
        assert request.url.path == "/printer/print/start"
        assert request.method == "POST" and request.url.params["filename"] == uploaded_path
        async with sessions() as db:
            attempt = await db.scalar(select(ProviderDispatchAttempt))
            assert attempt.phase == DispatchPhase.START_WINDOW and attempt.start_window_at
        if scenario == "timeout":
            raise httpx.ReadTimeout("simulated failure", request=request)
        return httpx.Response(200, json={"result": "ok"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(simulate), trust_env=False) as client:
        if error is None:
            await dispatch_staged_raw_job(sessions, client, **staged_job)
        else:
            with pytest.raises(ProviderError, match=error):
                await dispatch_staged_raw_job(sessions, client, **staged_job)
        if phase in (DispatchPhase.ACKNOWLEDGED, DispatchPhase.UNKNOWN):
            with pytest.raises(ProviderError, match="already_claimed"):
                await dispatch_staged_raw_job(sessions, client, **staged_job)

    assert requests[0] == "/server/files/upload"
    assert requests.count("/printer/print/start") == starts
    async with sessions() as db:
        attempt = await db.scalar(select(ProviderDispatchAttempt))
        assert attempt.phase == phase and attempt.remote_path == uploaded_path
        item = await db.get(PrintQueueItem, staged_job["queue_id"])
        assert item.status == "pending" and item.started_at is None
        if scenario == "timeout":
            attempt.start_window_at -= timedelta(minutes=1)
            await db.commit()
        attempt_id = attempt.id

    if scenario == "timeout":
        resolution = {
            "queue_id": staged_job["queue_id"],
            "printer_id": staged_job["printer_id"],
            "operator_id": staged_job["operator_id"],
            "reason": "Observed the idle printer.",
        }
        async with httpx.AsyncClient(transport=httpx.MockTransport(simulate), trust_env=False) as client:
            with pytest.raises(ProviderError, match="dispatch_access_denied"):
                await resolve_uncertain_raw_job(sessions, client, **{**resolution, "operator_id": 100000})
            assert await resolve_uncertain_raw_job(sessions, client, **resolution) == attempt_id
        async with sessions() as db:
            attempt = await db.get(ProviderDispatchAttempt, attempt_id)
            assert attempt.phase == DispatchPhase.RESOLVED
            assert attempt.resolved_by_id == resolution["operator_id"]
            assert attempt.resolution_note == resolution["reason"]
            assert (await db.get(PrintQueueItem, staged_job["queue_id"])).status == "cancelled"
            assert await db.scalar(select(PrintLogEntry.id)) is None
        assert requests.count("/printer/print/start") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("action", "state"), [("pause", "printing"), ("resume", "paused"), ("cancel", "paused")])
async def test_control_requires_the_exact_active_job(action, state):
    path = "printops-" + "a" * 32 + ".gcode"
    filename = "external/" + path
    commands = []

    async def simulate(request):
        if request.url.path == "/printer/objects/query":
            return httpx.Response(
                200,
                json={
                    "result": {
                        "status": {
                            "webhooks": {"state": "ready"},
                            "virtual_sdcard": {"is_active": state == "printing"},
                            "print_stats": {"state": state, "filename": filename},
                        }
                    }
                },
            )
        commands.append(request.url.path)
        return httpx.Response(200, json={"result": "ok"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(simulate), trust_env=False) as client:
        job = MoonrakerJobClient(client, PrinterTarget("http://fixture.lan:7125", "192.168.100.45"), None)
        with pytest.raises(ProviderError, match="different_device_job"):
            await job.control(path, action)
        assert not commands
        filename = path
        await job.control(path, action)
        assert commands == ["/printer/print/" + action]


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize("test_engine", ["file"], indirect=True)
@pytest.mark.parametrize("observe_start", [False, True])
async def test_exact_history_finishes_a_confirmed_run_once_after_restart(test_engine, staged_job, observe_start):
    import asyncio
    from datetime import UTC, datetime

    from backend.app.models.archive import PrintArchive
    from backend.app.services.provider_dispatch_state import reserve_attempt
    from backend.app.services.provider_print_reconciliation import reconcile_provider_attempt

    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    async with sessions() as db:
        item = await db.get(PrintQueueItem, staged_job["queue_id"])
        archive = PrintArchive(
            filename="fixture.gcode",
            file_path="fixture.gcode",
            file_size=len(_PAYLOAD),
            status="archived",
            printer_id=item.printer_id,
            source_library_file_id=item.library_file_id,
            created_by_id=item.created_by_id,
            content_hash=_HASH,
            extra_data={"raw_gcode": {}},
            print_name="Fixture",
        )
        file_id = item.library_file_id
        db.add(archive)
        await db.commit()
        archive_id = archive.id
    async with sessions() as db:
        attempt = await reserve_attempt(
            db, queue_id=staged_job["queue_id"], printer_id=staged_job["printer_id"], archive_id=archive_id
        )
        assert attempt is not None
        began = datetime.now(UTC) - timedelta(minutes=1)
        attempt.phase = DispatchPhase.START_WINDOW
        attempt.start_window_at = began.replace(tzinfo=None)
        flag = await db.scalar(select(Settings).where(Settings.key == MOONRAKER_BETA_KEY))
        flag.value = "false"
        await db.commit()

    current_file = "other/" + attempt.remote_path
    current_state = "printing"
    history = [
        {
            "filename": current_file,
            "job_id": "ABC0",
            "exists": True,
            "status": "completed",
            "start_time": began.timestamp(),
            "end_time": began.timestamp() + 2,
        },
        {
            "filename": attempt.remote_path,
            "job_id": "ABC1",
            "exists": True,
            "status": "completed",
            "start_time": began.timestamp() - 300,
            "end_time": began.timestamp() - 298,
        },
    ]

    async def simulate(request):
        assert request.method == "GET"
        if request.url.path == "/server/history/list":
            return httpx.Response(200, json={"result": {"jobs": history}})
        assert request.url.path == "/printer/objects/query"
        return httpx.Response(
            200,
            json={
                "result": {
                    "status": {
                        "webhooks": {"state": "ready"},
                        "virtual_sdcard": {"is_active": current_state == "printing"},
                        "print_stats": {"state": current_state, "filename": current_file},
                    }
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(simulate), trust_env=False) as client:
        assert await reconcile_provider_attempt(sessions, client, attempt.id) == DispatchPhase.UNKNOWN
        if observe_start:
            current_file = attempt.remote_path
            assert await reconcile_provider_attempt(sessions, client, attempt.id) == DispatchPhase.PRINTING
            async with sessions() as db:
                assert (await db.get(PrintQueueItem, staged_job["queue_id"])).status == "printing"
        current_file = "external.gcode"
        current_state = "standby"
        history.append(
            {
                "filename": attempt.remote_path,
                "job_id": "ABC2",
                "exists": True,
                "status": "completed",
                "start_time": began.timestamp(),
                "end_time": began.timestamp() + 3,
                "print_duration": 2,
                "filament_used": 20.0,
            }
        )
        outcomes = await asyncio.gather(
            reconcile_provider_attempt(sessions, client, attempt.id),
            reconcile_provider_attempt(sessions, client, attempt.id),
        )
        assert outcomes.count(DispatchPhase.COMPLETED) == 1
        assert await reconcile_provider_attempt(sessions, client, attempt.id) is None

    async with sessions() as db:
        item = await db.get(PrintQueueItem, staged_job["queue_id"])
        saved = await db.get(ProviderDispatchAttempt, attempt.id)
        assert item.status == "completed" and item.archive_id == archive_id
        assert saved.phase == DispatchPhase.COMPLETED and saved.external_job_id == "ABC2"
        assert saved.filament_mm == 20
        (run,) = (await db.scalars(select(PrintLogEntry))).all()
        assert run.status == "completed" and run.provider_attempt_id == attempt.id
        assert run.duration_seconds == 2 and run.filament_used_grams is None and run.good_quantity is None
        assert (await db.get(LibraryFile, file_id)).print_count == 1


@pytest.mark.asyncio
@pytest.mark.integration
async def test_device_dispatch_requires_approval_before_any_provider_request(test_engine, staged_job):
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    async with sessions() as db:
        preview = await db.scalar(select(PrinterPreview).where(PrinterPreview.printer_id == staged_job["printer_id"]))
        preview.approved_dispatch_profile_sha256 = None
        await db.commit()

    def simulate(_):
        pytest.fail("A preview without dispatch approval must never contact the printer")

    async with httpx.AsyncClient(transport=httpx.MockTransport(simulate), trust_env=False) as client:
        with pytest.raises(ProviderError, match="provider_dispatch_unapproved"):
            await dispatch_staged_raw_job(sessions, client, **staged_job)
    async with sessions() as db:
        assert await db.scalar(select(ProviderDispatchAttempt.id)) is None


@pytest.mark.asyncio
@pytest.mark.integration
async def test_switch_revoked_during_source_verification_prevents_upload(test_engine, staged_job, monkeypatch):
    from backend.app.services import provider_raw_gcode_dispatch as dispatch

    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    read_source = dispatch.resolve_verified_raw_gcode

    async def verify_then_disable(*args, **kwargs):
        source = await read_source(*args, **kwargs)
        async with sessions() as db:
            flag = await db.scalar(select(Settings).where(Settings.key == MOONRAKER_BETA_KEY))
            flag.value = "false"
            await db.commit()
        return source

    monkeypatch.setattr(dispatch, "resolve_verified_raw_gcode", verify_then_disable)

    def simulate(_):
        pytest.fail("The upload was scheduled after the beta switch was revoked")

    async with httpx.AsyncClient(transport=httpx.MockTransport(simulate), trust_env=False) as client:
        with pytest.raises(ProviderError, match="provider_beta_disabled"):
            await dispatch_staged_raw_job(sessions, client, **staged_job)
    async with sessions() as db:
        assert await db.scalar(select(ProviderDispatchAttempt.phase)) == DispatchPhase.NOT_STARTED


def _attempt_row(slot, phase, *, reserved, uploaded=None):
    """Build a reservation row; ``slot`` keeps queue and printer IDs unique.

    Active attempts are unique per printer and per queue item, so the reaper
    fixture needs its own synthetic IDs instead of the single staged job.
    """
    now = datetime.now(UTC).replace(tzinfo=None)
    return ProviderDispatchAttempt(
        id=uuid4().hex,
        queue_id=100 + slot,
        printer_id=100 + slot,
        archive_id=1,
        provider="moonraker",
        profile_sha256="0" * 64,
        source_sha256="0" * 64,
        remote_path=f"printops-{uuid4().hex}.gcode",
        phase=phase,
        reserved_at=now - reserved,
        uploaded_at=None if uploaded is None else now - uploaded,
    )


@pytest.mark.asyncio
@pytest.mark.integration
async def test_reaper_covers_the_transfer_and_the_verify_of_a_large_payload(test_engine, staged_job):
    from backend.app.services import provider_print_reconciliation as reconciliation

    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    budget = reconciliation._UPLOADED_TIMEOUT
    rows = {
        "uploading": _attempt_row(1, DispatchPhase.RESERVED, reserved=timedelta(minutes=5)),
        "abandoned_upload": _attempt_row(2, DispatchPhase.RESERVED, reserved=timedelta(minutes=16)),
        # The verify of the largest payload runs inside UPLOADED and takes longer
        # than three minutes, so 250 s after the upload must still be untouched.
        "verifying": _attempt_row(
            3, DispatchPhase.UPLOADED, reserved=timedelta(minutes=10), uploaded=timedelta(seconds=250)
        ),
        "awaiting_start": _attempt_row(
            4, DispatchPhase.UPLOADED, reserved=timedelta(minutes=10), uploaded=timedelta(minutes=1)
        ),
        "abandoned_start": _attempt_row(
            5, DispatchPhase.UPLOADED, reserved=timedelta(minutes=10), uploaded=budget + timedelta(seconds=60)
        ),
    }
    async with sessions() as db:
        db.add_all(rows.values())
        await db.commit()

    assert await reconciliation._reconciliation_cycle(sessions) == []

    async with sessions() as db:
        saved = {name: await db.get(ProviderDispatchAttempt, row.id) for name, row in rows.items()}
    phases = {name: (row.phase, row.closed_at) for name, row in saved.items()}
    # A running upload of the largest accepted payload must not be reaped ...
    assert phases["uploading"] == (DispatchPhase.RESERVED, None)
    # ... while an abandoned reservation is released eventually.
    assert phases["abandoned_upload"][0] == DispatchPhase.NOT_STARTED and phases["abandoned_upload"][1] is not None
    # Mid-verify and mid-start attempts keep their reservation ...
    assert phases["verifying"] == (DispatchPhase.UPLOADED, None)
    assert phases["awaiting_start"] == (DispatchPhase.UPLOADED, None)
    # ... and only an attempt past the whole verify budget is reclaimed.
    assert phases["abandoned_start"][0] == DispatchPhase.NOT_STARTED and phases["abandoned_start"][1] is not None


@pytest.mark.asyncio
@pytest.mark.integration
async def test_uploaded_budget_outlives_the_longest_device_verify():
    from backend.app.services import provider_print_reconciliation as reconciliation

    # ``mark_upload_verified`` runs before ``start`` re-reads the bytes, so the
    # UPLOADED budget has to cover the payload-scaled verify deadline.
    longest_verify = timedelta(seconds=verify_timeout(MAX_RAW_GCODE_BYTES))
    assert longest_verify < reconciliation._UPLOADED_TIMEOUT < reconciliation._RESERVED_TIMEOUT
