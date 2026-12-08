"""Open the dashboard after the NSSM-managed PrintOps service is ready."""

import ctypes
import json
import os
import socket
import sys
from enum import Enum, auto
from time import monotonic, sleep

import psutil

READY_TIMEOUT = 30.0
POLL_INTERVAL = 0.5
HTTP_TIMEOUT = 1.0


class DashboardState(Enum):
    STARTING = auto()
    READY = auto()
    PORT_CONFLICT = auto()
    SERVICE_FAILED = auto()
    TIMEOUT = auto()
    BROWSER_FAILED = auto()


MESSAGES = {
    "english": {
        DashboardState.PORT_CONFLICT: "Port {port} is already in use by another application. PrintOps could not open the dashboard.",
        DashboardState.SERVICE_FAILED: "The PrintOps service could not be started or verified. Check the service log.",
        DashboardState.TIMEOUT: "The PrintOps service did not become ready in time. Open the dashboard from the Start menu once the service is running.",
        DashboardState.BROWSER_FAILED: "The browser could not be opened. Open PrintOps from the Start menu.",
    },
    "german": {
        DashboardState.PORT_CONFLICT: "Port {port} ist bereits durch eine andere Anwendung belegt. PrintOps konnte das Dashboard nicht öffnen.",
        DashboardState.SERVICE_FAILED: "Der PrintOps-Dienst konnte nicht gestartet oder geprüft werden. Prüfe das Dienstprotokoll.",
        DashboardState.TIMEOUT: "Der PrintOps-Dienst wurde nicht rechtzeitig bereit. Öffne das Dashboard über das Startmenü, sobald der Dienst läuft.",
        DashboardState.BROWSER_FAILED: "Der Browser konnte nicht geöffnet werden. Öffne PrintOps über das Startmenü.",
    },
}


def health_ready(port: int, timeout: float) -> bool:
    # This loopback-only endpoint sends a short JSON body. HTTP/1.0 closes
    # the connection after the reply, allowing a bounded read without proxies
    # or redirects. Recalculate the budget even if the peer trickles bytes.
    deadline = monotonic() + timeout
    response = bytearray()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as connection:
            remaining = deadline - monotonic()
            if remaining <= 0:
                return False
            connection.settimeout(remaining)
            connection.sendall(f"GET /health HTTP/1.0\r\nHost: localhost:{port}\r\nConnection: close\r\n\r\n".encode())
            while len(response) < 4096:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    return False
                connection.settimeout(remaining)
                chunk = connection.recv(4096 - len(response))
                if not chunk:
                    break
                response.extend(chunk)
            else:
                return False
        headers, _, body = response.partition(b"\r\n\r\n")
        protocol, code, *_ = headers.split(b"\r\n", 1)[0].split(maxsplit=2)
        if protocol not in (b"HTTP/1.0", b"HTTP/1.1") or code != b"200":
            return False
        payload = json.loads(body)
        return isinstance(payload, dict) and payload.get("status") == "healthy"
    except (OSError, ValueError):
        return False


def service_port_state(port: int) -> tuple[DashboardState, set[int]]:
    try:
        connections = psutil.net_connections(kind="tcp")
    except (psutil.Error, OSError, RuntimeError):
        return DashboardState.SERVICE_FAILED, set()

    # Uvicorn binds all IPv4 interfaces. An IPv6 loopback listener can
    # also intercept the localhost URL used by the existing shortcuts.
    listeners = [
        entry
        for entry in connections
        if entry.status == psutil.CONN_LISTEN
        and entry.laddr
        and entry.laddr.port == port
        and (entry.family == socket.AF_INET or entry.laddr.ip in ("::", "::1") or entry.laddr.ip.startswith("::ffff:"))
    ]
    try:
        service = psutil.win_service_get("PrintOps")
        service_pid = service.pid()
        status = service.status()
    except psutil.NoSuchProcess:
        return (DashboardState.PORT_CONFLICT if listeners else DashboardState.SERVICE_FAILED), set()
    except (psutil.Error, OSError):
        return DashboardState.SERVICE_FAILED, set()

    owner_pids = set()
    try:
        # NSSM is the registered service. Uvicorn runs in its direct child.
        for entry in listeners:
            if not service_pid or not entry.pid or psutil.Process(entry.pid).ppid() != service_pid:
                return DashboardState.PORT_CONFLICT, set()
            owner_pids.add(entry.pid)
    except psutil.NoSuchProcess:
        return DashboardState.STARTING, set()
    except (psutil.Error, OSError):
        return DashboardState.SERVICE_FAILED, set()

    if status in ("stopped", "stop_pending"):
        return DashboardState.SERVICE_FAILED, set()
    # NSSM can report paused while delaying a restart after a failed launch.
    if status == "running" and owner_pids:
        return DashboardState.READY, owner_pids
    return DashboardState.STARTING, set()


def probe_dashboard(port: int, timeout: float) -> DashboardState:
    deadline = monotonic() + timeout
    state, owner_pids = service_port_state(port)
    if state is not DashboardState.READY:
        return state
    remaining = deadline - monotonic()
    if remaining <= 0 or not health_ready(port, remaining):
        return DashboardState.STARTING
    state, confirmed_pids = service_port_state(port)
    if state is DashboardState.READY and confirmed_pids != owner_pids:
        return DashboardState.STARTING
    return state


def wait_for_dashboard(port: int) -> DashboardState:
    deadline = monotonic() + READY_TIMEOUT
    while (remaining := deadline - monotonic()) > 0:
        state = probe_dashboard(port, min(HTTP_TIMEOUT, remaining))
        if state is not DashboardState.STARTING:
            return state if monotonic() <= deadline else DashboardState.TIMEOUT
        sleep(max(0.0, min(POLL_INTERVAL, deadline - monotonic())))
    return DashboardState.TIMEOUT


def show_warning(message: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, message, "PrintOps", 0x10030)


def launch_dashboard(port: int, language: str) -> int:
    state = wait_for_dashboard(port)
    if state is DashboardState.READY:
        try:
            os.startfile(f"http://localhost:{port}")
            return 0
        except OSError:
            state = DashboardState.BROWSER_FAILED
    show_warning(MESSAGES.get(language, MESSAGES["english"])[state].format(port=port))
    return 1


if __name__ == "__main__":
    raise SystemExit(launch_dashboard(int(sys.argv[1]), sys.argv[2]))
