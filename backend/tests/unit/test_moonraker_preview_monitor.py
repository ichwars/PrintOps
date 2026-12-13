import asyncio
import ssl
from unittest.mock import AsyncMock

import httpx
import pytest

from backend.app.services.printer_providers import monitor, moonraker
from backend.app.services.printer_providers.transport import PrinterTarget, ProviderError

TARGET = PrinterTarget("http://printer.local:7125", "192.168.21.15")


async def test_observation_only_uses_reader_and_preserves_missing_fields(monkeypatch):
    responses = AsyncMock(
        side_effect=[
            {"klippy_connected": True, "klippy_state": "ready", "components": ["history"]},
            {
                "status": {
                    "print_stats": {"state": "printing", "filename": "folder/test.gcode"},
                    "virtual_sdcard": {"progress": 0.6},
                    "extruder": {"temperature": 201},
                }
            },
        ]
    )
    monkeypatch.setattr(moonraker, "read_json", responses)
    observation = await moonraker.observe_moonraker(TARGET, None)
    assert observation.activity == "printing"
    assert observation.progress == 60
    assert observation.bed_temperature is None
    assert observation.history_available
    assert [call.args[2] for call in responses.call_args_list] == ["server/info", "printer/objects/query"]


async def test_reachable_server_with_unready_klippy(monkeypatch):
    responses = AsyncMock(return_value={"klippy_connected": False, "klippy_state": "startup"})
    monkeypatch.setattr(moonraker, "read_json", responses)
    assert (await moonraker.observe_moonraker(TARGET, None)).activity == "not_ready"
    responses.assert_awaited_once()


async def test_observations_reuse_verified_tls_context_with_separate_clients(monkeypatch):
    clients = []
    options = []
    create_client = httpx.AsyncClient

    def track_client(**kwargs):
        options.append(kwargs)
        client = create_client(**kwargs)
        clients.append(client)
        return client

    monkeypatch.setattr(httpx, "AsyncClient", track_client)
    response = AsyncMock(return_value={"klippy_connected": False, "klippy_state": "startup"})
    monkeypatch.setattr(moonraker, "read_json", response)

    for _ in range(2):
        await moonraker.observe_moonraker(TARGET, None)

    assert len(clients) == 2 and clients[0] is not clients[1]
    assert all(client.is_closed for client in clients)
    context = options[0]["verify"]
    assert options == [{"verify": context, "trust_env": False, "follow_redirects": False}] * 2
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    assert context.get_ca_certs()


async def test_deduplicates_polling_and_recovers_with_fresh_observation(monkeypatch):
    result = moonraker.PrinterObservation(activity="idle")
    observer = AsyncMock(side_effect=[result, ProviderError("unreachable"), result])
    monkeypatch.setitem(monitor._OBSERVERS, "moonraker", observer)
    clock = [0.0]
    monkeypatch.setattr(monitor, "monotonic", lambda: clock[0])
    registry = monitor.PrinterPreviewMonitor()
    connection = monitor.MonitorConnection("moonraker", TARGET, None)
    try:
        assert registry.status(1, connection).freshness == "connecting"
        assert registry.status(1, connection).freshness == "connecting"
        await asyncio.sleep(0)
        observer.assert_awaited_once()
        assert registry.status(1, connection).freshness == "fresh"
        clock[0] = 15
        assert registry.status(1, connection).freshness == "stale"
        await asyncio.sleep(0)
        assert registry.status(1, connection).error == "unreachable"
        clock[0] = 31
        assert registry.status(1, connection).freshness == "offline"
        await asyncio.sleep(0)
        assert registry.status(1, connection).freshness == "fresh"
    finally:
        await registry.close()


async def test_replacing_target_cancels_pending_result(monkeypatch):
    outcomes = []

    async def observe(target, _key):
        if target == TARGET:
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                outcomes.append("cancelled")
                raise
        return moonraker.PrinterObservation(activity="printing")

    monkeypatch.setitem(monitor._OBSERVERS, "moonraker", observe)
    registry = monitor.PrinterPreviewMonitor()
    try:
        registry.status(1, monitor.MonitorConnection("moonraker", TARGET, None))
        await asyncio.sleep(0)
        new_target = PrinterTarget("http://other.local:7125", "192.168.21.16")
        connection = monitor.MonitorConnection("moonraker", new_target, None)
        assert registry.status(1, connection).freshness == "connecting"
        await asyncio.sleep(0)
        assert outcomes == ["cancelled"]
        assert registry.status(1, connection).observation.activity == "printing"
    finally:
        await registry.close()


async def test_poll_stagger_does_not_duplicate_or_delay_the_first_source(monkeypatch):
    polled_second = asyncio.Event()
    delayed_target = PrinterTarget("http://second.local:7125", "192.168.21.16")
    observations = []

    async def observe(target, _key):
        observations.append(target)
        if target == delayed_target:
            polled_second.set()
        return moonraker.PrinterObservation(activity="idle")

    monkeypatch.setitem(monitor._OBSERVERS, "moonraker", observe)
    registry = monitor.PrinterPreviewMonitor()
    try:
        registry.status(1, monitor.MonitorConnection("moonraker", TARGET, None))
        delayed = monitor.MonitorConnection("moonraker", delayed_target, None)
        registry.status(2, delayed)
        registry.status(2, delayed)
        await asyncio.sleep(0)
        assert observations == [TARGET]
        await asyncio.wait_for(polled_second.wait(), timeout=1)
        assert observations == [TARGET, delayed_target]
    finally:
        await registry.close()


async def test_production_worker_cancels_device_poll_on_disable(monkeypatch):
    from threading import Event, get_ident

    from backend.app.services.printer_providers.poll_io import PrinterPollIO

    request_thread = get_ident()
    started = Event()
    stopped = Event()

    async def observe(target, key):
        assert get_ident() != request_thread
        started.set()
        try:
            await asyncio.sleep(30)
        finally:
            stopped.set()

    monkeypatch.setitem(monitor._OBSERVERS, "moonraker", observe)
    registry = monitor.PrinterPreviewMonitor(PrinterPollIO())
    connection = monitor.MonitorConnection("moonraker", TARGET, None)
    try:
        assert registry.status(1, connection).freshness == "connecting"
        assert await asyncio.to_thread(started.wait, 2)
        assert not stopped.is_set()
    finally:
        await registry.close()
    assert stopped.is_set()
    assert not registry._entries
