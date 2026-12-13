import httpx
import pytest

from backend.app.services.printer_providers.transport import ProviderError, resolve_target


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
