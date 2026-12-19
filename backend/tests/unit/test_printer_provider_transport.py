import ssl
from contextlib import asynccontextmanager
from hashlib import sha256

import httpx
import pytest

from backend.app.services.printer_providers import moonraker_jobs, transport
from backend.app.services.printer_providers.transport import PrinterTarget, ProviderError, resolve_target
from backend.app.utils.library_files import MAX_RAW_GCODE_BYTES

_TLS_TARGET = PrinterTarget("https://printer.local:443", "192.168.21.15")


@pytest.mark.parametrize(
    "address",
    [
        "http://127.0.0.1:7125",
        "http://[::ffff:127.0.0.1]",
        "http://169.254.169.254",
        "http://100.100.100.200",
        "http://8.8.8.8",
        "http://192.168.1.5:0",
        "http://name:secret@192.168.1.5",
        "http://192.168.1.5/../config",
        "http://192.168.1.5/?key=secret",
    ],
)
async def test_invalid_target(address):
    with pytest.raises(ProviderError, match="invalid_target"):
        await resolve_target(address)


async def test_pinned_origin_keeps_host_and_tls_name_and_refuses_redirect(monkeypatch):
    from backend.app.services.printer_providers import transport

    async def resolve(_host, _port):
        return {"192.168.21.15"}

    monkeypatch.setattr(transport, "_resolve", resolve)
    resolved = await resolve_target("https://printer.local:7125/moonraker/")
    assert resolved.address == "192.168.21.15"

    def handler(request):
        assert request.url == httpx.URL("https://192.168.21.15:7125/moonraker/server/info")
        assert request.headers["Host"] == "printer.local:7125"
        assert request.headers["X-Api-Key"] == "test-key"
        assert request.extensions["sni_hostname"] == "printer.local"
        return httpx.Response(302, headers={"location": "https://other.invalid/"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ProviderError, match="invalid_response"):
            await transport.read_json(client, resolved, "server/info", "test-key")


async def test_rejects_mixed_dns_answers(monkeypatch):
    from backend.app.services.printer_providers import transport

    async def resolve(_host, _port):
        return {"192.168.21.15", "127.0.0.1"}

    monkeypatch.setattr(transport, "_resolve", resolve)
    with pytest.raises(ProviderError, match="invalid_target"):
        await resolve_target("http://printer.local:7125")


def _failing_client(cause: Exception | None) -> httpx.AsyncClient:
    def handler(request):
        if cause is None:
            raise httpx.ConnectError("connection refused", request=request)
        try:
            raise cause
        except Exception as error:
            raise httpx.ConnectError(str(error), request=request) from error

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.parametrize(
    "cause",
    [
        ssl.SSLCertVerificationError(1, "certificate verify failed: self-signed certificate"),
        ssl.SSLError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer"),
    ],
)
async def test_rejected_device_certificate_is_reported_as_tls_untrusted(cause):
    async with _failing_client(cause) as client:
        with pytest.raises(ProviderError, match="tls_untrusted"):
            await transport.read_json(client, _TLS_TARGET, "server/info", "test-key")


async def test_plain_transport_failure_stays_unreachable():
    async with _failing_client(None) as client:
        with pytest.raises(ProviderError, match="unreachable"):
            await transport.read_json(client, _TLS_TARGET, "server/info", "test-key")


def test_transfer_deadlines_cover_the_largest_accepted_payload():
    slowest_seconds = MAX_RAW_GCODE_BYTES / (256 * 1024)
    # A fixed one-minute budget cannot carry 64 MiB over a slow LAN link.
    assert transport.upload_timeout(MAX_RAW_GCODE_BYTES) > slowest_seconds
    assert transport.verify_timeout(MAX_RAW_GCODE_BYTES) > slowest_seconds
    assert transport.upload_timeout(MAX_RAW_GCODE_BYTES) > transport.upload_timeout(1024)
    assert transport.verify_timeout(MAX_RAW_GCODE_BYTES) > transport.verify_timeout(1024)
    assert transport.upload_timeout(0) >= 1 and transport.verify_timeout(0) >= 1


async def test_moonraker_upload_and_verify_use_payload_scaled_deadlines(monkeypatch):
    content = b"G90\n"
    path = "printops-" + "a" * 32 + ".gcode"
    calls = []

    @asynccontextmanager
    async def recording(_client, _target, _method, endpoint, _key, *, timeout, **_options):
        calls.append((endpoint, timeout))
        if endpoint == "server/files/upload":
            yield httpx.Response(
                201,
                json={
                    "print_started": False,
                    "print_queued": False,
                    "item": {"root": "gcodes", "path": path, "size": len(content)},
                },
            )
        else:
            yield httpx.Response(200, content=content)

    monkeypatch.setattr(moonraker_jobs, "stream_response", recording)
    async with httpx.AsyncClient() as client:
        jobs = moonraker_jobs.MoonrakerJobClient(client, _TLS_TARGET, "test-key")
        digest = sha256(content).hexdigest()
        await jobs.upload(path, content, digest)
        await jobs.verify_file(path, digest, len(content))
    assert calls == [
        ("server/files/upload", transport.upload_timeout(len(content))),
        (f"server/files/gcodes/{path}", transport.verify_timeout(len(content))),
    ]
