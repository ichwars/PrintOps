"""Verify the candidate binary USB protocol against a local HTTP simulator."""

from dataclasses import replace
from hashlib import sha256

import httpx
import pytest

from backend.app.models.provider_dispatch import DispatchPhase, ProviderDispatchAttempt
from backend.app.services.printer_providers.prusalink import PrusaLinkClient
from backend.app.services.printer_providers.transport import PrinterTarget, ProviderError
from backend.app.services.provider_print_reconciliation import _prusalink_evidence
from backend.tests._fixtures.bgcode import make_bgcode

_TARGET = PrinterTarget("http://prusa.simulator.lan", "192.168.11.87", prusalink_bgcode=True)
_NAME = "printops-" + "0" * 32 + ".bgcode"
_FILE = f"/api/v1/files/usb/{_NAME}"
_BINARY = make_bgcode()
_DIGEST = sha256(_BINARY).hexdigest()


class PrusaLinkSimulator:
    def __init__(self):
        self.uploaded = b""
        self.uploads = 0
        self.starts = 0
        self.downloads = []
        self.alias = "PRINTO~1.BGC"
        self.writable = True
        self.available = True
        self.storage_type = "USB"
        self.display_name = _NAME
        self.download_ref = None
        self.download_override = None
        self.lost_ack = False
        self.state = "IDLE"
        self.job = None

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.respond), trust_env=False)

    async def respond(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == _TARGET.address
        assert request.headers["Host"] == _TARGET.host
        assert request.headers["X-Api-Key"] == "fixture-key"
        match request.method, request.url.path:
            case "GET", "/api/v1/storage":
                return httpx.Response(
                    200,
                    json={
                        "storage_list": [
                            {
                                "path": "/usb",
                                "type": self.storage_type,
                                "available": self.available,
                                "read_only": not self.writable,
                            }
                        ]
                    },
                )
            case "PUT", path if path == _FILE:
                assert request.headers["Content-Type"] == "application/octet-stream"
                assert request.headers["Print-After-Upload"] == "?0"
                assert request.headers["Overwrite"] == "?0"
                self.uploaded = await request.aread()
                self.uploads += 1
                return httpx.Response(201)
            case "GET", path if path == _FILE:
                return httpx.Response(
                    200,
                    json={
                        "display_name": self.display_name,
                        "name": self.alias,
                        "type": "PRINT_FILE",
                        "ro": False,
                        "size": len(self.uploaded),
                        "refs": {"download": self.download_ref or f"/usb/{self.alias}"},
                    },
                )
            case "GET", path if path == f"/usb/{self.alias}":
                data = self.uploaded if self.download_override is None else self.download_override
                self.downloads.append(data)
                return httpx.Response(200, content=data)
            case "GET", "/api/v1/status":
                return httpx.Response(200, json={"printer": {"state": self.state}, "job": {"id": 17}})
            case "POST", path if path == _FILE:
                assert not request.content
                self.starts += 1
                if self.lost_ack:
                    raise httpx.ReadTimeout("simulated lost start acknowledgement", request=request)
                return httpx.Response(204)
            case "GET", "/api/v1/job":
                return httpx.Response(200, json=self.job) if self.job is not None else httpx.Response(204)
            case _:
                pytest.fail(f"Unexpected simulator request {request.method} {request.url.path}")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("end_state", "terminal_phase", "lost_ack", "alias"),
    [
        ("FINISHED", DispatchPhase.COMPLETED, False, "PRINTO~1.BGC"),
        ("STOPPED", DispatchPhase.CANCELLED, True, "PRINTO~2.BIN"),
    ],
)
async def test_simulated_bgcode_usb_transfer_and_exact_job_evidence(end_state, terminal_phase, lost_ack, alias):
    simulator = PrusaLinkSimulator()
    simulator.alias = alias
    simulator.lost_ack = lost_ack
    attempt = ProviderDispatchAttempt(remote_path=_NAME)

    async def open_window(verified_alias: str) -> bool:
        assert simulator.starts == 0
        assert simulator.downloads == [_BINARY, _BINARY]
        attempt.remote_file_alias = verified_alias
        return True

    async with simulator.client() as http:
        client = PrusaLinkClient(http, _TARGET, api_key="fixture-key")
        await client.upload("/usb", _NAME, _BINARY)
        assert simulator.uploaded == _BINARY
        assert simulator.state == "IDLE" and simulator.starts == 0
        assert await client.verify_usb_file(_NAME, _DIGEST, len(_BINARY)) == alias
        if lost_ack:
            with pytest.raises(ProviderError, match="unreachable"):
                await client.start_usb(_NAME, _DIGEST, len(_BINARY), open_window=open_window)
        else:
            await client.start_usb(_NAME, _DIGEST, len(_BINARY), open_window=open_window)
    assert attempt.remote_file_alias == alias and simulator.starts == 1

    expected_file = {"display_name": _NAME, "name": alias, "path": "/usb"}
    async with simulator.client() as http:
        client = PrusaLinkClient(http, _TARGET, api_key="fixture-key")
        # A terminal reply without a previously observed active job is insufficient.
        simulator.state = end_state
        simulator.job = {"id": 17, "state": end_state, "file": expected_file}
        assert await _prusalink_evidence(client, attempt) == (None, None)

        simulator.state = "PRINTING"
        simulator.job = {"id": 18, "state": "PRINTING", "file": expected_file}
        assert await _prusalink_evidence(client, attempt) == (None, None)
        simulator.job = {"id": 17, "state": "PRINTING", "file": expected_file}
        phase, live = await _prusalink_evidence(client, attempt)
        assert phase == DispatchPhase.PRINTING and live is not None
        attempt.external_job_id = live.job_id
        attempt.observed_started_at = live.started_at

        simulator.state = end_state
        simulator.job = None
        assert await _prusalink_evidence(client, attempt) == (None, None)
        for reply in (
            {"id": 17, "file": {**expected_file, "path": "/usb/other"}},
            {"id": 17, "file": {**expected_file, "name": "PRINTO~3.BGC"}},
            {"id": 17, "file": {**expected_file, "display_name": _NAME.replace("0", "1")}},
            {"id": 18, "file": expected_file},
        ):
            simulator.job = {**reply, "state": end_state}
            assert await _prusalink_evidence(client, attempt) == (None, None)
        simulator.job = {"id": 17, "state": end_state, "file": expected_file}
        phase, history = await _prusalink_evidence(client, attempt)
        assert phase is None and history is not None
        assert history.job_id == "17" and history.phase == terminal_phase
    assert simulator.uploads == simulator.starts == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value", "code", "downloaded"),
    [
        ("available", False, "storage_unavailable", False),
        ("writable", False, "storage_unavailable", False),
        ("storage_type", "LOCAL", "storage_unavailable", False),
        ("download_ref", "http://other.lan/usb/PRINTO~1.BGC", "unverified_remote_file", False),
        ("alias", "../BAD.BGC", "unverified_remote_file", False),
        ("display_name", _NAME.replace("0", "1"), "unverified_remote_file", False),
        ("download_override", b"X" + _BINARY[1:], "unverified_remote_file", True),
        ("download_override", _BINARY[:-1], "unverified_remote_file", True),
    ],
)
async def test_bgcode_start_requires_the_verified_root_usb_file(field, value, code, downloaded):
    simulator = PrusaLinkSimulator()

    async def open_window(_alias: str) -> bool:
        pytest.fail("A failed USB verification reached the start window")

    async with simulator.client() as http:
        client = PrusaLinkClient(http, _TARGET, api_key="fixture-key")
        await client.upload("/usb", _NAME, _BINARY)
        setattr(simulator, field, value)
        with pytest.raises(ProviderError, match=code):
            await client.start_usb(_NAME, _DIGEST, len(_BINARY), open_window=open_window)
    assert bool(simulator.downloads) == downloaded
    assert simulator.uploads == 1 and simulator.starts == 0


@pytest.mark.asyncio
async def test_bgcode_requires_explicit_protocol_target_and_valid_bytes():
    def reject_request(_request):
        pytest.fail("A rejected binary upload reached the simulator")

    async with httpx.AsyncClient(transport=httpx.MockTransport(reject_request), trust_env=False) as http:
        text_client = PrusaLinkClient(http, replace(_TARGET, prusalink_bgcode=False), api_key="fixture-key")
        with pytest.raises(ProviderError, match="invalid_attempt_path"):
            await text_client.upload("/usb", _NAME, _BINARY)
        binary_client = PrusaLinkClient(http, _TARGET, api_key="fixture-key")
        with pytest.raises(ProviderError, match="invalid_attempt_path"):
            await binary_client.upload("/local", _NAME, _BINARY)
        with pytest.raises(ProviderError, match="unverified_source"):
            await binary_client.upload("/usb", _NAME, _BINARY[:-1])

    for endpoint, method in (
        (f"api/v1/files/local/{_NAME}", "PUT"),
        (f"api/v1/files/usb/folder/{_NAME}", "GET"),
        (f"api/v1/files/usb/{_NAME}", "DELETE"),
        ("usb/../BAD.BGC", "GET"),
        ("usb/PRINTO~1.BGC", "POST"),
    ):
        with pytest.raises(ValueError, match="Unsupported printer endpoint"):
            _TARGET.request_url(endpoint, method=method)
