"""Simulate the Windows service and HTTP states seen after setup."""

import socket
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, call

import psutil
import pytest

from installers.windows.service import dashboard_launcher as launcher

INSTALLER = Path(__file__).resolve().parents[1]
PORT = 8181


def listener(pid, *, host="127.0.0.1", family=socket.AF_INET, port=PORT):
    return SimpleNamespace(laddr=SimpleNamespace(ip=host, port=port), family=family, status=psutil.CONN_LISTEN, pid=pid)


@pytest.fixture
def windows_service(monkeypatch):
    service = Mock()
    service.pid.return_value = 41
    service.status.return_value = "running"
    get_service = Mock(return_value=service)
    connections = Mock()
    process = Mock()
    process.return_value.ppid.return_value = 41
    health = Mock(return_value=True)
    monkeypatch.setattr(launcher.psutil, "win_service_get", get_service, raising=False)
    monkeypatch.setattr(launcher.psutil, "net_connections", connections)
    monkeypatch.setattr(launcher.psutil, "Process", process)
    monkeypatch.setattr(launcher, "health_ready", health)
    return SimpleNamespace(
        service=service, get_service=get_service, connections=connections, process=process, health=health
    )


@pytest.fixture
def clock(monkeypatch):
    seconds = 0.0

    def advance(delay):
        nonlocal seconds
        seconds += delay

    mock_sleep = Mock(side_effect=advance)
    monkeypatch.setattr(launcher, "sleep", mock_sleep)
    monkeypatch.setattr(launcher, "monotonic", lambda: seconds)
    return mock_sleep


def test_delayed_service_and_http_readiness_then_open_once(monkeypatch, windows_service, clock):
    windows_service.connections.side_effect = [[], [listener(42)], [listener(42)], [listener(42)]]
    windows_service.service.status.side_effect = ["paused", "running", "running", "running"]
    windows_service.health.side_effect = [False, True]
    open_browser = Mock()
    show_warning = Mock()
    monkeypatch.setattr(launcher.os, "startfile", open_browser, raising=False)
    monkeypatch.setattr(launcher, "show_warning", show_warning)

    assert launcher.launch_dashboard(PORT, "german") == 0

    windows_service.get_service.assert_called_with("PrintOps")
    assert windows_service.health.call_args_list == [call(PORT, 1.0), call(PORT, 1.0)]
    open_browser.assert_called_once_with(f"http://localhost:{PORT}")
    show_warning.assert_not_called()
    assert clock.call_count == 2


@pytest.mark.parametrize(
    ("host", "family"),
    [("127.0.0.1", socket.AF_INET), ("192.0.2.1", socket.AF_INET), ("::1", socket.AF_INET6)],
)
def test_foreign_port_even_with_healthy_http_is_rejected(monkeypatch, windows_service, host, family):
    windows_service.connections.return_value = [listener(99, host=host, family=family)]
    windows_service.process.return_value.ppid.return_value = 7
    open_browser = Mock()
    show_warning = Mock()
    monkeypatch.setattr(launcher.os, "startfile", open_browser, raising=False)
    monkeypatch.setattr(launcher, "show_warning", show_warning)

    assert launcher.launch_dashboard(PORT, "german") == 1

    windows_service.health.assert_not_called()
    open_browser.assert_not_called()
    show_warning.assert_called_once()
    assert str(PORT) in show_warning.call_args.args[0]
    assert "belegt" in show_warning.call_args.args[0]


def test_timeout_limits_polling_and_never_opens_browser(monkeypatch, clock):
    probe = Mock(return_value=launcher.DashboardState.STARTING)
    open_browser = Mock()
    show_warning = Mock()
    monkeypatch.setattr(launcher, "probe_dashboard", probe)
    monkeypatch.setattr(launcher, "READY_TIMEOUT", 1.25)
    monkeypatch.setattr(launcher.os, "startfile", open_browser, raising=False)
    monkeypatch.setattr(launcher, "show_warning", show_warning)

    assert launcher.launch_dashboard(PORT, "english") == 1

    assert probe.call_args_list == [call(PORT, 1.0), call(PORT, 0.75), call(PORT, 0.25)]
    assert clock.call_args_list == [call(0.5), call(0.5), call(0.25)]
    open_browser.assert_not_called()
    assert "did not become ready" in show_warning.call_args.args[0]


@pytest.mark.parametrize("running_status", ["stopped", "stop_pending"])
def test_failed_service_is_detected_before_polling_http(windows_service, running_status):
    windows_service.connections.return_value = []
    windows_service.service.status.return_value = running_status
    assert launcher.probe_dashboard(PORT, 1.0) is launcher.DashboardState.SERVICE_FAILED
    windows_service.health.assert_not_called()


def test_health_success_cannot_authorize_new_foreign_port_owner(windows_service, clock):
    windows_service.connections.side_effect = [[listener(42)], [listener(99)]]
    windows_service.process.return_value.ppid.side_effect = [41, 7]
    assert launcher.probe_dashboard(PORT, 1.0) is launcher.DashboardState.PORT_CONFLICT
    windows_service.health.assert_called_once_with(PORT, 1.0)


def test_service_lookup_cannot_start_http_after_its_time_budget(monkeypatch, clock):
    def slow_lookup(_port):
        clock(0.75)
        return launcher.DashboardState.READY, {42}

    health = Mock(return_value=True)
    monkeypatch.setattr(launcher, "service_port_state", slow_lookup)
    monkeypatch.setattr(launcher, "health_ready", health)

    assert launcher.probe_dashboard(PORT, 0.75) is launcher.DashboardState.STARTING
    health.assert_not_called()


def test_tcp_table_failure_is_reportable(windows_service):
    windows_service.connections.side_effect = RuntimeError("GetExtendedTcpTable failed")
    assert launcher.probe_dashboard(PORT, 1.0) is launcher.DashboardState.SERVICE_FAILED
    windows_service.health.assert_not_called()


@pytest.mark.parametrize(
    ("status", "body", "ready"),
    [
        (200, b'{"status":"healthy"}', True),
        (200, b'{"status":"not ready"}', False),
        (200, b"<html>not an app health response</html>", False),
        (302, b'{"status":"healthy"}', False),
        (503, b'{"status":"healthy"}', False),
    ],
)
def test_only_successful_loopback_health_json_is_ready(monkeypatch, status, body, ready):
    connection = MagicMock()
    connection.__enter__.return_value = connection
    payload = f"HTTP/1.1 {status} Test\r\nConnection: close\r\n\r\n".encode() + body
    connection.recv.side_effect = [payload[:8], payload[8:], b""]
    connect = Mock(return_value=connection)
    monkeypatch.setattr(launcher.socket, "create_connection", connect)

    assert launcher.health_ready(PORT, 0.75) is ready
    connect.assert_called_once_with(("127.0.0.1", PORT), timeout=0.75)
    connection.sendall.assert_called_once()
    assert connection.sendall.call_args.args[0].startswith(b"GET /health HTTP/1.0\r\n")
    connection.__exit__.assert_called_once()


def test_http_trickles_cannot_extend_the_request_deadline(monkeypatch, clock):
    connection = MagicMock()
    connection.__enter__.return_value = connection

    def drip(_remaining_space):
        clock(0.25)
        return b"x"

    connection.recv.side_effect = drip
    monkeypatch.setattr(launcher.socket, "create_connection", Mock(return_value=connection))

    assert not launcher.health_ready(PORT, 0.75)
    assert connection.recv.call_count == 3
    assert connection.settimeout.call_args_list[-3:] == [call(0.75), call(0.5), call(0.25)]


def test_setup_invokes_launcher_only_as_the_optional_original_user_action():
    script = (INSTALLER / "printops.iss").read_text(encoding="utf-8")
    run_section = script.split("[Run]\n", 1)[1].split("\n[UninstallRun]", 1)[0].splitlines()
    [launcher_entry] = [line for line in run_section if line.startswith("Filename:") and "postinstall" in line]
    assert r'"{app}\python\pythonw.exe"' in launcher_entry
    assert r'"{app}\service\dashboard_launcher.py"' in launcher_entry
    assert "{#DefaultPort} {language}" in launcher_entry
    flags = launcher_entry.split("Flags: ", 1)[1].split(";", 1)[0].split()
    assert {"postinstall", "skipifsilent", "runasoriginaluser", "waituntilterminated"} <= set(flags)
    assert "runascurrentuser" not in flags
    assert "http://localhost" not in launcher_entry


@pytest.mark.parametrize(
    ("arguments", "selected"),
    [((), False), (("/SILENT",), True), (("/VERYSILENT",), True)],
)
def test_unselected_and_silent_setup_skip_the_postinstall_launcher(arguments, selected):
    script = (INSTALLER / "printops.iss").read_text(encoding="utf-8")
    entry = next(line for line in script.splitlines() if "dashboard_launcher.py" in line)
    flags = set(entry.split("Flags: ", 1)[1].split(";", 1)[0].split())
    start = Mock()

    # Simulate Inno Setup's postinstall selection and /SILENT switches.
    silent = bool({"/SILENT", "/VERYSILENT"}.intersection(arguments))
    if ("postinstall" not in flags or selected) and not (silent and "skipifsilent" in flags):
        start()
    start.assert_not_called()
