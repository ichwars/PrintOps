"""Contract checks for the OctoPrint REST adapter."""

import json
import ssl
from contextlib import asynccontextmanager
from hashlib import sha256

import httpx
import pytest

from backend.app.services.printer_providers import octoprint, transport
from backend.app.services.printer_providers.observation import PrinterObservation
from backend.app.services.printer_providers.octoprint import (
    OctoPrintClient,
    OctoPrintFile,
    OctoPrintSnapshot,
    octoprint_terminal_event,
)
from backend.app.services.printer_providers.transport import PrinterTarget, ProviderError

_TARGET = PrinterTarget("https://octo.lan/host", "192.168.11.87")
_PATH = "printops-" + "a" * 32 + ".gcode"
_CONTENT = b"G90\n"
_TEMPERATURE = {"temperature": {"tool0": {"actual": 218.5}, "bed": {"actual": 57}}}


def _job(state="Printing", path=_PATH, origin="local"):
    return {
        "state": state,
        "job": {"file": {"name": _PATH, "path": path, "origin": origin}},
        "progress": {"completion": 5},
    }


@pytest.mark.asyncio
async def test_identify_and_read_keep_origin_and_complete_path():
    api = "0.1"
    printer_status = 200

    def simulate(request):
        assert request.url.host == "192.168.11.87"
        assert request.headers["Host"] == "octo.lan"
        assert request.headers["X-API-Key"] == "fixture-key"
        assert request.method == "GET"
        if request.url.path == "/host/api/version":
            return httpx.Response(200, json={"api": api, "server": "1.11.3", "text": "OctoPrint 1.11.3"})
        if request.url.path == "/host/api/job":
            return httpx.Response(200, json=_job(path="subdir/" + _PATH))
        assert request.url.path == "/host/api/printer" and request.url.params["exclude"] == "sd"
        return httpx.Response(printer_status, json=_TEMPERATURE)

    async with httpx.AsyncClient(transport=httpx.MockTransport(simulate), trust_env=False) as client:
        with pytest.raises(ProviderError, match="octoprint_credentials_required"):
            OctoPrintClient(client, _TARGET, None)
        api_client = OctoPrintClient(client, _TARGET, "fixture-key")
        assert await api_client.identify() == ("0.1", "1.11.3")
        snapshot = await api_client.observe()
        assert snapshot.current_file == OctoPrintFile("local", "subdir/" + _PATH)
        assert snapshot.observation.progress == 5
        assert snapshot.observation.nozzle_temperature == 218.5
        printer_status = 409
        offline = await api_client.observe()
        assert offline.observation.activity == "not_ready" and offline.current_file is None
        api = "9.7"
        with pytest.raises(ProviderError, match="invalid_response"):
            await api_client.identify()


@pytest.mark.asyncio
async def test_upload_bytes_and_start_address_the_exact_root_file():
    content = b"G91\n"
    reported_path = _PATH
    effective_print = True
    state = "Operational"
    proceed = False
    changes = []

    async def open_window():
        changes.append("window")
        return proceed

    async def simulate(request):
        path = request.url.path
        if request.method == "GET":
            if path == f"/host/downloads/files/local/{_PATH}":
                return httpx.Response(200, content=content)
            if path == "/host/api/job":
                return httpx.Response(200, json=_job(state))
            assert path == "/host/api/printer"
            return httpx.Response(200, json=_TEMPERATURE)
        assert request.method == "POST"
        if path == "/host/api/files/local":
            body = await request.aread()
            assert f'filename="{_PATH}"'.encode() in body
            assert _CONTENT in body
            for key, value in (("select", "false"), ("print", "false"), ("noOverwrite", "true")):
                assert f'name="{key}"\r\n\r\n{value}'.encode() in body
            return httpx.Response(
                201,
                json={
                    "files": {"local": {"origin": "local", "name": _PATH, "path": reported_path}},
                    "done": True,
                    "effectivePrint": effective_print,
                },
            )
        assert path == f"/host/api/files/local/{_PATH}"
        assert json.loads(await request.aread()) == {"command": "select", "print": True}
        changes.append("start")
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(simulate), trust_env=False) as client:
        api_client = OctoPrintClient(client, _TARGET, "fixture-key")
        with pytest.raises(ProviderError, match="unexpected_upload_start"):
            await api_client.upload(_PATH, _CONTENT)
        effective_print = False
        reported_path = "subdir/" + _PATH
        with pytest.raises(ProviderError, match="unverified_upload"):
            await api_client.upload(_PATH, _CONTENT)
        reported_path = _PATH
        await api_client.upload(_PATH, _CONTENT)
        digest = sha256(_CONTENT).hexdigest()
        with pytest.raises(ProviderError, match="unverified_remote_file"):
            await api_client.start(_PATH, digest, len(_CONTENT), open_window=open_window)
        content = _CONTENT
        state = "Printing"
        with pytest.raises(ProviderError, match="printer_not_idle"):
            await api_client.start(_PATH, digest, len(_CONTENT), open_window=open_window)
        assert not changes
        state = "Operational"
        with pytest.raises(ProviderError, match="start_not_authorized"):
            await api_client.start(_PATH, digest, len(_CONTENT), open_window=open_window)
        proceed = True
        await api_client.start(_PATH, digest, len(_CONTENT), open_window=open_window)
    assert changes == ["window", "window", "start"]


@pytest.mark.asyncio
async def test_controls_require_both_origin_and_full_path_and_use_explicit_actions():
    current = _job(path="subdir/" + _PATH)
    commands = []

    async def simulate(request):
        if request.method == "GET":
            if request.url.path == "/host/api/job":
                return httpx.Response(200, json=current)
            assert request.url.path == "/host/api/printer"
            return httpx.Response(200, json=_TEMPERATURE)
        assert request.method == "POST" and request.url.path == "/host/api/job"
        commands.append(json.loads(await request.aread()))
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(simulate), trust_env=False) as client:
        api_client = OctoPrintClient(client, _TARGET, "fixture-key")
        with pytest.raises(ProviderError, match="different_device_job"):
            await api_client.control(_PATH, "cancel")
        current = _job(origin="sdcard")
        with pytest.raises(ProviderError, match="different_device_job"):
            await api_client.control(_PATH, "pause")
        current = _job()
        await api_client.control(_PATH, "pause")
        current = _job("Paused")
        await api_client.control(_PATH, "resume")
        await api_client.control(_PATH, "cancel")
    assert commands == [
        {"command": "pause", "action": "pause"},
        {"command": "pause", "action": "resume"},
        {"command": "cancel"},
    ]


def test_terminal_events_need_explicit_origin_path_and_outcome():
    payload = {"name": _PATH, "path": "subdir/" + _PATH, "origin": "local"}
    assert octoprint_terminal_event("PrintDone", payload) == (OctoPrintFile("local", "subdir/" + _PATH), "completed")
    assert octoprint_terminal_event("PrintCancelled", payload) == (
        OctoPrintFile("local", "subdir/" + _PATH),
        "cancelled",
    )
    assert octoprint_terminal_event("PrintFailed", payload) == (OctoPrintFile("local", "subdir/" + _PATH), "failed")
    assert octoprint_terminal_event("Disconnected", payload) is None
    assert octoprint_terminal_event("PrintDone", {"name": _PATH, "origin": "local"}) is None
    assert octoprint_terminal_event("PrintDone", {"path": "../" + _PATH, "origin": "local"}) is None


@pytest.mark.asyncio
async def test_exact_host_file_history_can_recover_one_positive_record_after_a_restart():
    meta = {"origin": "local", "path": _PATH, "type": "machinecode"}
    successful = {"success": 1, "failure": 0, "last": {"date": 150.25, "success": True}}
    status = 200
    prints = successful

    def simulate(request):
        assert request.method == "GET" and request.url.path == f"/host/api/files/local/{_PATH}"
        assert request.url.params["force"] == "true"
        return httpx.Response(status, json={**meta, "prints": prints})

    transport = httpx.MockTransport(simulate)
    # A recreated client has no in-memory state from the request that started the print.
    async with httpx.AsyncClient(transport=transport, trust_env=False) as client:
        restored = OctoPrintClient(client, _TARGET, "fixture-key")
        assert await restored.completed_at(_PATH, start_epoch=100, observed_epoch=200) == 150.25
        assert await restored.completed_at(_PATH, start_epoch=160, observed_epoch=200) is None
        assert await restored.completed_at(_PATH, start_epoch=100, observed_epoch=140) is None
        for rejected in ({"success": 2}, {"failure": 1}, {"last": {"date": 150.25, "success": False}}):
            prints = {**successful, **rejected}
            assert await restored.completed_at(_PATH, start_epoch=100, observed_epoch=200) is None
        prints = successful
        meta["path"] = "elsewhere/" + _PATH
        assert await restored.completed_at(_PATH, start_epoch=100, observed_epoch=200) is None
        status = 404
        assert await restored.completed_at(_PATH, start_epoch=100, observed_epoch=200) is None


@pytest.mark.asyncio
async def test_terminal_stream_discards_unbound_and_pre_auth_messages(monkeypatch):
    from backend.app.services.printer_providers import octoprint_events

    def terminal(path, origin="local"):
        return {"event": {"type": "PrintDone", "payload": {"path": path, "origin": origin}}}

    messages = [
        terminal(_PATH),
        {"event": {"type": "ClientAuthed", "payload": {"username": "someone-else"}}},
        terminal(_PATH),
        {"event": {"type": "ClientAuthed", "payload": {"username": "fixture-user"}}},
        terminal("subdir/" + _PATH),
        terminal(_PATH, "sdcard"),
        {"event": {"type": "PrintFailed", "payload": {"path": _PATH, "origin": "local", "reason": "cancelled"}}},
    ]
    requests = []

    from websockets.asyncio.server import serve

    async def socket_fixture(socket):
        assert socket.request.path == "/host/sockjs/websocket"
        assert socket.request.headers["Host"] == f"octo.lan:{port}"
        requests.extend([json.loads(await socket.recv()), json.loads(await socket.recv())])
        for message in messages:
            await socket.send(json.dumps(message))

    async def login(request):
        assert request.method == "POST" and request.url.path == "/host/api/login"
        assert request.headers["X-API-Key"] == "fixture-key"
        assert json.loads(await request.aread()) == {"passive": True}
        return httpx.Response(200, json={"name": "fixture-user", "session": "Session1"})

    from backend.app.services.printer_providers import transport

    # The fixture alone permits loopback. The real connector still dials the pinned
    # address and uses the configured host and base path in its handshake.
    monkeypatch.setattr(octoprint_events, "_allowed_address", lambda addr: addr == "127.0.0.1")
    monkeypatch.setattr(transport, "_allowed_address", lambda addr: addr == "127.0.0.1")
    async with (
        serve(socket_fixture, "127.0.0.1", 0) as server,
        httpx.AsyncClient(transport=httpx.MockTransport(login), trust_env=False) as client,
    ):
        port = server.sockets[0].getsockname()[1]
        target = PrinterTarget(f"http://octo.lan:{port}/host", "127.0.0.1")
        expected = OctoPrintFile("local", _PATH)
        assert await octoprint_events.wait_for_terminal(client, target, "fixture-key", expected) == "cancelled"
        assert "subscribe" in requests[0]
        assert requests[1] == {"auth": "fixture-user:Session1"}
        messages.insert(4, {"reauthRequired": {"reason": "stale"}})
        with pytest.raises(ProviderError, match="access_denied"):
            await octoprint_events.wait_for_terminal(client, target, "fixture-key", expected)


@pytest.mark.asyncio
async def test_transfers_use_payload_scaled_deadlines(monkeypatch):
    content = b"G91\n"
    calls = []

    @asynccontextmanager
    async def recording(_client, _target, _method, endpoint, _key, *, timeout, **_options):
        calls.append((endpoint, timeout))
        if endpoint == "api/files/local":
            yield httpx.Response(
                201,
                json={"files": {"local": {"origin": "local", "path": _PATH}}, "done": True, "effectivePrint": False},
            )
        else:
            yield httpx.Response(200, content=content)

    async def idle(_self):
        return OctoPrintSnapshot(PrinterObservation(activity="idle"), None)

    async def sent(_self, _endpoint, _payload):
        return None

    async def open_window():
        return True

    monkeypatch.setattr(octoprint, "stream_response", recording)
    monkeypatch.setattr(OctoPrintClient, "observe", idle)
    monkeypatch.setattr(OctoPrintClient, "_command", sent)
    async with httpx.AsyncClient() as client:
        api_client = OctoPrintClient(client, _TARGET, "fixture-key")
        await api_client.upload(_PATH, content)
        await api_client.start(_PATH, sha256(content).hexdigest(), len(content), open_window=open_window)
    assert calls == [
        ("api/files/local", transport.upload_timeout(len(content))),
        (f"downloads/files/local/{_PATH}", transport.verify_timeout(len(content))),
    ]


@pytest.mark.asyncio
async def test_terminal_watch_verifies_secure_targets_against_the_pinned_store(monkeypatch, caplog):
    from backend.app.services.printer_providers import octoprint_events

    seen = {}

    class RecordingConnection:
        def __init__(self, uri, **options):
            seen.update(uri=uri, **options)
            raise OSError("handshake refused")

    async def login(request):
        assert request.method == "POST" and request.url.path == "/host/api/login"
        return httpx.Response(200, json={"name": "fixture-user", "session": "Session1"})

    # The fixture alone permits loopback addresses; the URI and its TLS options
    # are what this test inspects.
    monkeypatch.setattr(octoprint_events, "_DirectConnection", RecordingConnection)
    monkeypatch.setattr(octoprint_events, "_allowed_address", lambda _address: True)
    monkeypatch.setattr(transport, "_allowed_address", lambda _address: True)
    expected = OctoPrintFile("local", _PATH)
    async with httpx.AsyncClient(transport=httpx.MockTransport(login), trust_env=False) as client:
        secure = PrinterTarget("https://octo.lan/host", "192.168.11.87")
        assert await octoprint_events.wait_for_terminal(client, secure, "fixture-key", expected) is None
        assert seen["uri"] == "wss://octo.lan/host/sockjs/websocket"
        assert seen["ssl"] is transport._TLS_CONTEXT
        assert seen["ssl"].verify_mode == ssl.CERT_REQUIRED and seen["ssl"].check_hostname
        seen.clear()
        # A plain ws:// handshake must not receive a TLS context.
        plain = PrinterTarget("http://octo.lan/host", "192.168.11.87")
        assert await octoprint_events.wait_for_terminal(client, plain, "fixture-key", expected) is None
    # Plain ws:// must not use the pinned store; the client is called with ssl=None.
    assert seen["uri"] == "ws://octo.lan/host/sockjs/websocket" and seen.get("ssl") is None
    assert "OSError" in caplog.text
