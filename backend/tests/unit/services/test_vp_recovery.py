"""Virtual printer recovery tests using local events and fixture certificates."""

import asyncio
import errno
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from cryptography import x509

from backend.app.services.virtual_printer import manager as vp_module
from backend.app.services.virtual_printer.certificate import CertificateService


def test_new_certificate_chain_accepts_a_client_clock_behind(tmp_path):
    service = CertificateService(cert_dir=tmp_path)
    leaf_path, _ = service.generate_certificates()
    certificate = x509.load_pem_x509_certificate(leaf_path.read_bytes())
    authority = x509.load_pem_x509_certificate(service.ca_cert_path.read_bytes())
    client_time = datetime.now(timezone.utc) - timedelta(minutes=10)

    certificate.verify_directly_issued_by(authority)
    assert authority.not_valid_before_utc <= certificate.not_valid_before_utc <= client_time
    assert client_time < certificate.not_valid_after_utc <= authority.not_valid_after_utc


@pytest.mark.asyncio
async def test_real_start_detects_a_bind_failure_without_waiting_for_timeout(monkeypatch, tmp_path):
    instance = vp_module.VirtualPrinterInstance(
        vp_id=1,
        name="Fixture printer",
        mode="queue",
        model="X1C",
        access_code="12345678",
        serial_suffix="001",
        bind_ip="192.0.2.1",
        base_dir=tmp_path,
    )
    monkeypatch.setattr(instance, "_resolve_cert_and_advertise", lambda: (tmp_path, tmp_path, instance.bind_ip))

    def service(*args, fail=False, **kwargs):
        ready = asyncio.Event()

        async def start():
            if fail:
                raise OSError(errno.EADDRNOTAVAIL, "fixture address temporarily unavailable")
            ready.set()
            await asyncio.Event().wait()

        return SimpleNamespace(ready=ready, start=start, stop=AsyncMock())

    for name in ("VirtualPrinterFTPServer", "SimpleMQTTServer", "VirtualPrinterSSDPServer"):
        monkeypatch.setattr(vp_module, name, service)
    monkeypatch.setattr(vp_module, "BindServer", lambda *args, **kwargs: service(fail=True))
    try:
        assert await asyncio.wait_for(instance.start_server(), timeout=0.25) is False
        assert instance.is_running is False
    finally:
        await instance.stop_server()


@pytest.mark.asyncio
async def test_recovery_reuses_configured_instance_and_backs_off_until_address_is_available(monkeypatch):
    monkeypatch.setattr(vp_module.VirtualPrinterManager, "_ensure_base_directories", lambda self: None)
    manager = vp_module.VirtualPrinterManager()
    instance = SimpleNamespace(
        id=1, name="Fixture printer", is_proxy=False, is_running=False, stop_server=AsyncMock()
    )

    async def start():
        if instance.start_server.await_count == 1:
            raise OSError(errno.EADDRNOTAVAIL, "fixture address temporarily unavailable")
        instance.is_running = True

    instance.start_server = AsyncMock(side_effect=start)
    manager._instances[1] = instance

    await manager._recover_unhealthy(now=0.0)
    await manager._recover_unhealthy(now=1.0)
    assert instance.start_server.await_count == 1

    await manager._recover_unhealthy(now=15.0)
    assert manager.get_instance(1) is instance
    assert instance.start_server.await_count == 2
    assert instance.is_running
    await manager._recover_unhealthy(now=40.0)
    assert instance.start_server.await_count == 2
    await manager.remove_instance(1)
    await manager._recover_unhealthy(now=90.0)
    assert manager.get_instance(1) is None
    assert instance.start_server.await_count == 2


@pytest.mark.asyncio
async def test_supervisor_starts_once_and_is_cancelled_at_shutdown(monkeypatch):
    monkeypatch.setattr(vp_module.VirtualPrinterManager, "_ensure_base_directories", lambda self: None)
    manager = vp_module.VirtualPrinterManager()
    manager.start_recovery()
    worker = manager._recovery_task
    assert worker is not None
    manager.start_recovery()
    assert manager._recovery_task is worker

    await manager.stop_all()

    assert worker.cancelled()
    assert manager._recovery_task is None
