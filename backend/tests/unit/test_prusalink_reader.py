"""Contract checks for the local PrusaLink read adapter."""

from contextlib import asynccontextmanager
from hashlib import sha256

import httpx
import pytest

from backend.app.services.printer_providers import prusalink, transport
from backend.app.services.printer_providers.prusalink import PrusaLinkClient, PrusaLinkStorage, PrusaLinkUsbFile
from backend.app.services.printer_providers.transport import PrinterTarget, ProviderError

_TARGET = PrinterTarget("http://fixture.lan:8080/printer", "192.168.11.87")


@pytest.mark.asyncio
async def test_progress_and_filename_share_one_current_job_id():
    state = "PRINTING"
    detail_id = 17
    reported_id = 17
    detail_status = 200

    def simulate(request):
        assert request.url.host == "192.168.11.87"
        assert request.headers["Host"] == "fixture.lan:8080"
        assert request.headers["X-Api-Key"] == "fixture-key"
        assert request.method == "GET"
        if request.url.path.endswith("/status"):
            return httpx.Response(
                200,
                json={
                    "printer": {"state": state, "temp_nozzle": 218.5, "temp_bed": 57},
                    "job": {"id": reported_id, "progress": 0.6},
                },
            )
        assert request.url.path.endswith("/job")
        return httpx.Response(detail_status, json={"id": detail_id, "file": {"display_name": "demo.gcode"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(simulate), trust_env=False) as client:
        reader = PrusaLinkClient(client, _TARGET, api_key="fixture-key")
        current = await reader.observe()
        assert current.current_job_id == 17 and current.observation.filename == "demo.gcode"
        assert current.observation.progress == 0.6 and current.observation.nozzle_temperature == 218.5
        detail_id = 18
        changed = await reader.observe()
        assert changed.current_job_id is None and changed.observation.filename is None
        reported_id = detail_id = 2**31
        oversized = await reader.observe()
        assert oversized.current_job_id is None and oversized.observation.filename is None
        detail_status = 204
        state = "BUSY"
        missing = await reader.observe()
        assert missing.current_job_id is None and missing.observation.activity == "not_ready"


@pytest.mark.asyncio
async def test_storage_observation_never_falls_back_to_an_unavailable_mount():
    rows = [
        {"path": "/usb/", "type": "USB", "available": True, "read_only": False},
        {"path": "/local", "type": "LOCAL", "available": True},
        {"path": "/sd", "type": "SDCARD", "available": False, "read_only": False},
        {"path": "/../usb", "type": "USB", "available": True, "read_only": False},
    ]

    def simulate(request):
        assert request.url.path.endswith("/storage")
        return httpx.Response(200, json={"storage_list": rows})

    async with httpx.AsyncClient(transport=httpx.MockTransport(simulate), trust_env=False) as client:
        reader = PrusaLinkClient(client, _TARGET, api_key="fixture-key")
        assert await reader.storages() == (
            PrusaLinkStorage("/usb", "USB", True),
            PrusaLinkStorage("/local", "LOCAL", False),
        )
        rows.append(rows[0])
        with pytest.raises(ProviderError, match="ambiguous_storage"):
            await reader.storages()


@pytest.mark.asyncio
async def test_digest_auth_and_redirects_remain_bound_to_the_configured_host():
    authenticated = []

    def simulate(request):
        assert request.url.host == "192.168.11.87" and request.method == "GET"
        assert "X-Api-Key" not in request.headers
        header = request.headers.get("Authorization")
        if header is None:
            return httpx.Response(401, headers={"WWW-Authenticate": 'Digest realm="fixture", nonce="1234", qop="auth"'})
        assert header.startswith("Digest ")
        authenticated.append(request.url.path)
        if request.url.path.endswith("/version"):
            return httpx.Response(200, json={"api": "1.0.0", "text": "PrusaLink"})
        if request.url.path.endswith("/info"):
            return httpx.Response(200, json={"firmware": "6.4.0"})
        return httpx.Response(302, headers={"Location": "http://other-fixture.lan/api/v1/status"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(simulate), trust_env=False) as client:
        reader = PrusaLinkClient(client, _TARGET, digest_auth=httpx.DigestAuth("fixture-user", "fixture-password"))
        assert await reader.identify() == ("1.0.0", "6.4.0")
        with pytest.raises(ProviderError, match="invalid_response"):
            await reader.observe()
    assert authenticated == ["/printer/api/version", "/printer/api/v1/info", "/printer/api/v1/status"]


@pytest.mark.asyncio
async def test_file_upload_has_no_start_or_overwrite_and_uses_reported_storage():
    available = True
    payload = b"G90\n"
    path = "printops-" + "f" * 32 + ".gcode"
    uploads = []

    async def simulate(request):
        if request.method == "GET":
            assert request.url.path.endswith("/storage")
            return httpx.Response(
                200,
                json={
                    "storage_list": [
                        {"path": "/usb", "type": "USB", "available": available, "read_only": False},
                    ]
                },
            )
        assert request.method == "PUT" and request.url.path == f"/printer/api/v1/files/usb/{path}"
        assert request.headers["Print-After-Upload"] == "?0"
        assert request.headers["Overwrite"] == "?0"
        uploads.append(await request.aread())
        return httpx.Response(201)

    async with httpx.AsyncClient(transport=httpx.MockTransport(simulate), trust_env=False) as client:
        link = PrusaLinkClient(client, _TARGET, api_key="fixture-key")
        await link.upload("/usb", path, payload)
        available = False
        with pytest.raises(ProviderError, match="storage_unavailable"):
            await link.upload("/usb", path, payload)
        with pytest.raises(ProviderError, match="invalid_attempt_path"):
            await link.upload("/usb", "../" + path, payload)
    assert uploads == [payload]


@pytest.mark.asyncio
async def test_controls_use_the_current_job_id_and_reject_a_changed_job():
    status = "PRINTING"
    detail_id = 17
    commands = []
    expected = PrusaLinkUsbFile("printops-" + "7" * 32 + ".gcode", "PRINTO~1.GCO")

    async def simulate(request):
        path = request.url.path
        if request.method == "GET" and path.endswith("/status"):
            return httpx.Response(200, json={"printer": {"state": status}, "job": {"id": 17}})
        if request.method == "GET" and path.endswith("/job"):
            return httpx.Response(
                200,
                json={
                    "id": detail_id,
                    "state": status,
                    "file": {"display_name": expected.long_name, "name": expected.short_name, "path": "/usb"},
                },
            )
        commands.append((request.method, path))
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(simulate), trust_env=False) as client:
        link = PrusaLinkClient(client, _TARGET, api_key="fixture-key")
        await link.control(17, "pause", expected_file=expected)
        status = "PAUSED"
        await link.control(17, "resume", expected_file=expected)
        await link.control(17, "cancel", expected_file=expected)
        detail_id = 18
        with pytest.raises(ProviderError, match="different_device_job"):
            await link.control(17, "cancel", expected_file=expected)
    assert commands == [
        ("PUT", "/printer/api/v1/job/17/pause"),
        ("PUT", "/printer/api/v1/job/17/resume"),
        ("DELETE", "/printer/api/v1/job/17"),
    ]


@pytest.mark.asyncio
async def test_usb_download_requires_exact_long_and_short_names_and_original_bytes():
    name = "printops-" + "f" * 32 + ".gcode"
    content = b"G90\n"
    blob = content
    download_name = "PRINTO~1.GCO"
    download_ref = f"/usb/{download_name}"
    reads = []

    def simulate(request):
        assert request.method == "GET" and request.url.host == "192.168.11.87"
        if request.url.path == "/printer/api/v1/storage":
            return httpx.Response(
                200, json={"storage_list": [{"path": "/usb/", "type": "USB", "available": True, "read_only": False}]}
            )
        if request.url.path == f"/printer/api/v1/files/usb/{name}":
            return httpx.Response(
                200,
                json={
                    "name": download_name,
                    "display_name": name,
                    "ro": False,
                    "type": "PRINT_FILE",
                    "size": len(content),
                    "refs": {"download": download_ref},
                },
            )
        assert request.url.path == f"/printer/usb/{download_name}"
        reads.append(request.url.path)
        return httpx.Response(200, content=blob)

    async with httpx.AsyncClient(transport=httpx.MockTransport(simulate), trust_env=False) as client:
        link = PrusaLinkClient(client, _TARGET, api_key="fixture-key")
        digest = sha256(content).hexdigest()
        assert await link.verify_usb_file(name, digest, len(content)) == download_name
        blob = b"G91\n"
        with pytest.raises(ProviderError, match="unverified_remote_file"):
            await link.verify_usb_file(name, digest, len(content))
        download_ref = "http://another-host.lan/usb/PRINTO~1.GCO"
        with pytest.raises(ProviderError, match="unverified_remote_file"):
            await link.verify_usb_file(name, digest, len(content))
    assert reads == [f"/printer/usb/{download_name}"] * 2


@pytest.mark.asyncio
async def test_terminal_response_must_identify_the_same_usb_job():
    expected = "printops-" + "f" * 32 + ".gcode"
    short_name = "PRINTO~1.GCO"
    job = {"id": 17, "state": "FINISHED", "file": {"name": short_name, "display_name": expected, "path": "/usb"}}
    reply = job

    def simulate(request):
        assert request.method == "GET" and request.url.path == "/printer/api/v1/job"
        return httpx.Response(204) if reply is None else httpx.Response(200, json=reply)

    async with httpx.AsyncClient(transport=httpx.MockTransport(simulate), trust_env=False) as client:
        link = PrusaLinkClient(client, _TARGET, api_key="fixture-key")
        assert await link.terminal_job(17, expected, short_name) == "completed"
        assert await link.terminal_job(18, expected, short_name) is None
        assert await link.terminal_job(17, expected, "PRINTO~2.GCO") is None
        reply = {**job, "state": "STOPPED"}
        assert await link.terminal_job(17, expected, short_name) == "stopped"
        reply = {**job, "file": {**job["file"], "path": "/other"}}
        assert await link.terminal_job(17, expected, short_name) is None
        reply = None
        assert await link.terminal_job(17, expected, short_name) is None


@pytest.mark.asyncio
async def test_usb_start_opens_the_persisted_window_with_the_verified_short_name():
    name = "printops-" + "0" * 32 + ".gcode"
    content = b"G90\n"
    blob = content
    state = "IDLE"
    allowed = False
    actions = []

    async def open_window(alias):
        assert alias == "PRINTO~9.GCO"
        actions.append("window")
        return allowed

    def simulate(request):
        path = request.url.path
        if request.method == "POST":
            assert path == f"/printer/api/v1/files/usb/{name}"
            assert not request.content
            actions.append("start")
            return httpx.Response(204)
        assert request.method == "GET"
        if path == "/printer/api/v1/storage":
            return httpx.Response(
                200, json={"storage_list": [{"path": "/usb/", "type": "USB", "available": True, "read_only": False}]}
            )
        if path == "/printer/api/v1/status":
            return httpx.Response(200, json={"printer": {"state": state}})
        if path == f"/printer/api/v1/files/usb/{name}":
            return httpx.Response(
                200,
                json={
                    "name": "PRINTO~9.GCO",
                    "display_name": name,
                    "ro": False,
                    "type": "PRINT_FILE",
                    "size": len(content),
                    "refs": {"download": "/usb/PRINTO~9.GCO"},
                },
            )
        assert path == "/printer/usb/PRINTO~9.GCO"
        return httpx.Response(200, content=blob)

    async with httpx.AsyncClient(transport=httpx.MockTransport(simulate), trust_env=False) as client:
        link = PrusaLinkClient(client, _TARGET, api_key="fixture-key")
        digest = sha256(content).hexdigest()

        async def start():
            await link.start_usb(name, digest, len(content), open_window=open_window)

        with pytest.raises(ProviderError, match="start_not_authorized"):
            await start()
        state = "ATTENTION"
        with pytest.raises(ProviderError, match="printer_not_idle"):
            await start()
        state = "IDLE"
        blob = b"G91\n"
        with pytest.raises(ProviderError, match="unverified_remote_file"):
            await start()
        blob = content
        allowed = True
        await start()
    assert actions == ["window", "window", "start"]


@pytest.mark.asyncio
async def test_usb_transfers_use_payload_scaled_deadlines(monkeypatch):
    content = b"G91\n"
    name = "printops-" + "a" * 32 + ".gcode"
    short = "PRINTO~1.GCO"
    calls = []

    @asynccontextmanager
    async def recording(_client, _target, method, endpoint, _key, **options):
        calls.append((endpoint, options["timeout"]))
        if method == "PUT":
            yield httpx.Response(201)
        else:
            yield httpx.Response(200, content=content)

    async def storages(_self):
        return (PrusaLinkStorage("/usb", "USB", True),)

    async def metadata(_self, _endpoint, **_options):
        return {
            "display_name": name,
            "name": short,
            "ro": False,
            "type": "PRINT_FILE",
            "size": len(content),
            "refs": {"download": f"/usb/{short}"},
        }

    monkeypatch.setattr(prusalink, "stream_response", recording)
    monkeypatch.setattr(PrusaLinkClient, "storages", storages)
    monkeypatch.setattr(PrusaLinkClient, "_get", metadata)
    async with httpx.AsyncClient() as client:
        link = PrusaLinkClient(client, _TARGET, api_key="fixture-key")
        await link.upload("/usb", name, content)
        assert await link.verify_usb_file(name, sha256(content).hexdigest(), len(content)) == short
    assert calls == [
        (f"api/v1/files/usb/{name}", transport.upload_timeout(len(content))),
        (f"usb/{short}", transport.verify_timeout(len(content))),
    ]
