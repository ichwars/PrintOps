"""WP2 rehearsal against HTTP fixtures with simulated Bambu status."""

import asyncio
import time
from unittest.mock import AsyncMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from backend.app.api.routes import printers
from backend.app.core.auth import create_access_token, generate_api_key
from backend.app.core.printer_provider_migration import moonraker_identity_fields
from backend.app.models.api_key import APIKey
from backend.app.models.printer import MoonrakerPrinter
from backend.app.models.printer_preview import PrinterPreview
from backend.app.models.settings import Settings
from backend.app.models.user import User
from backend.app.services import external_camera
from backend.app.services.bambu_state import PrinterState
from backend.app.services.printer_providers import monitor, transport
from tools.moonraker_wp2 import collect, simulator_payload

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
PREVIEW_PATH = "/api/v1/printer-previews/"


async def test_wp2_measurement_with_slow_http_sources(async_client, db_session, printer_factory, monkeypatch):
    bambu = await printer_factory(model="P2S")
    b_state = PrinterState(connected=True, state="RUNNING", progress=0)

    def bambu_status(printer_id):
        assert printer_id == bambu.id
        b_state.progress += 1
        return b_state

    monkeypatch.setattr(printers.printer_manager, "get_status", bambu_status)
    # This fixture is the only allowed address in the test. The app validator
    # blocks the local interface for real device configuration.
    monkeypatch.setattr(transport, "_allowed_address", lambda address: address == "127.0.0.1")
    elapsed_offset = 0.0
    monkeypatch.setattr(monitor, "monotonic", lambda: time.monotonic() + elapsed_offset)
    slow_sources_started = set()
    slow_entered = asyncio.Event()
    release_slow = asyncio.Event()
    reference_unavailable = False
    upstream_methods = set()

    async def serve_printer(request):
        source = request.match_info["source"]
        endpoint = request.match_info["endpoint"]
        upstream_methods.add((request.method, endpoint))
        if source in ("7", "8") and endpoint == "server/info":
            slow_sources_started.add(source)
            if len(slow_sources_started) == 2:
                slow_entered.set()
            await release_slow.wait()
        if source == "9" and reference_unavailable:
            raise web.HTTPServiceUnavailable()
        payload = simulator_payload(endpoint)
        if payload is None:
            raise web.HTTPNotFound()
        return web.json_response({"result": payload})

    simulator = web.Application()
    simulator.router.add_route("*", "/moonraker-{source}/{endpoint:.*}", serve_printer)
    api_key, digest, prefix = generate_api_key()

    async with TestServer(simulator, host="127.0.0.1") as server:
        identities = [MoonrakerPrinter(**moonraker_identity_fields(f"WP2 fixture {index}")) for index in range(1, 10)]
        db_session.add_all(identities)
        await db_session.flush()
        reference_id = identities[-1].id
        for index, printer in enumerate(identities, start=1):
            db_session.add(
                PrinterPreview(
                    printer_id=printer.id,
                    provider="moonraker",
                    name=printer.name,
                    url=str(server.make_url(f"/moonraker-{index}")),
                    address="127.0.0.1",
                )
            )
        db_session.add_all(
            [
                Settings(key="auth_enabled", value="true"),
                Settings(key=monitor.MOONRAKER_BETA_KEY, value="false"),
                User(username="wp2-admin", role="admin"),
                APIKey(
                    name="WP2 measurement",
                    key_hash=digest,
                    key_prefix=prefix,
                    can_read_status=True,
                    printer_ids=[bambu.id, *(printer.id for printer in identities)],
                ),
            ]
        )
        await db_session.commit()
        async_client.headers["X-API-Key"] = api_key

        async def sample(moonraker_id):
            return await collect(
                async_client,
                bambu_id=bambu.id,
                moonraker_id=moonraker_id,
                expected_previews=9,
                samples=15,
                interval=0.025,
            )

        try:
            baseline = await sample(None)
            assert not upstream_methods
            admin_headers = {"Authorization": f"Bearer {create_access_token({'sub': 'wp2-admin'})}"}
            async_client.headers.pop("X-API-Key")
            response = await async_client.put(
                "/api/v1/settings/moonraker-beta", headers=admin_headers, json={"enabled": True}
            )
            assert response.status_code == 200
            async_client.headers["X-API-Key"] = api_key

            await async_client.get(PREVIEW_PATH)
            await asyncio.wait_for(slow_entered.wait(), timeout=3)
            loaded = await asyncio.wait_for(sample(reference_id), timeout=3)
            for phase in (baseline, loaded):
                assert phase["bambu_running_samples"] == phase["samples"] == 15
                assert len(phase["bambu_observed_progress_values"]) == 15
            assert loaded["preview_sources"] == 9
            assert loaded["reference_freshness_changes"][-1]["freshness"] == "fresh"
            assert not release_slow.is_set()
            print(f"WP2 rehearsal summary: {{'off': {baseline}, 'on': {loaded}}}")

            async def reference_status():
                result = await async_client.get(f"{PREVIEW_PATH}{reference_id}/status")
                assert result.status_code == 200
                return result.json()["status"]

            reference_unavailable = True
            elapsed_offset = 16
            assert (await reference_status())["freshness"] == "stale"
            elapsed_offset = 31
            assert (await reference_status())["freshness"] == "offline"
            release_slow.set()
            # Allow the result of the failing observation to reach the cache.
            async with asyncio.timeout(3):
                while not (await reference_status())["error"]:
                    await asyncio.sleep(0.01)
            reference_unavailable = False
            elapsed_offset = 60
            async with asyncio.timeout(3):
                while (await reference_status())["freshness"] != "fresh":
                    await asyncio.sleep(0.01)
            assert upstream_methods == {("GET", "server/info"), ("GET", "printer/objects/query")}
        finally:
            release_slow.set()
            await monitor.printer_preview_monitor.close()


async def test_moonraker_preview_id_cannot_be_used_as_an_external_camera(
    async_client, db_session, printer_factory, monkeypatch
):
    bambu = await printer_factory()
    moonraker = MoonrakerPrinter(**moonraker_identity_fields("WP2 camera fixture"))
    db_session.add(moonraker)
    await db_session.commit()

    connection = AsyncMock(return_value={"success": True})
    monkeypatch.setattr(external_camera, "test_connection", connection)
    endpoint = "/api/v1/printers/{}/camera/external/test"
    camera_source = {"url": "http://camera.lan/stream", "camera_type": "mjpeg"}
    moonraker_response = await async_client.post(endpoint.format(moonraker.id), json=camera_source)
    assert moonraker_response.status_code == 404
    assert (await async_client.get(f"/api/v1/printers/{moonraker.id}/camera/snapshot")).status_code == 404
    connection.assert_not_awaited()

    bambu_response = await async_client.post(endpoint.format(bambu.id), json=camera_source)
    assert bambu_response.status_code == 200
    connection.assert_awaited_once_with(camera_source["url"], camera_source["camera_type"])
