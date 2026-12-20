"""Configuration loader for SpoolBuddy daemon.

All configuration is via environment variables. The systemd service file
or a shell wrapper sets these before launching the daemon.

Required:
    SPOOLBUDDY_BACKEND_URL  — PrintOps server URL (e.g. https://printops.example)
    SPOOLBUDDY_API_KEY      — API key created in PrintOps Settings → API Keys

Optional:
    SPOOLBUDDY_DEVICE_ID    — Unique device identifier (default: derived from MAC)
    SPOOLBUDDY_HOSTNAME     — Display name (default: system hostname)
    SPOOLBUDDY_ALLOWED_BACKEND_URLS — Space-separated backend URLs approved for remote switching
"""

import ipaddress
import os
import re
import socket
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse


def validate_backend_url(value: str) -> str:
    """Return a normalized backend URL, requiring TLS off the local host."""
    url = value.strip().rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("backend URL must be a full HTTP(S) URL without embedded credentials")

    if parsed.scheme == "http":
        hostname = parsed.hostname.rstrip(".").casefold()
        is_loopback = hostname == "localhost"
        if not is_loopback:
            try:
                is_loopback = ipaddress.ip_address(hostname).is_loopback
            except ValueError:
                is_loopback = False
        if not is_loopback:
            raise ValueError("HTTPS is required for a remote PrintOps backend")
    return url


def validate_switchable_backend_url(value: str) -> str:
    """Validate a URL that can also be stored as a shell-readable env value."""
    url = validate_backend_url(value)
    if not re.fullmatch(r"[A-Za-z0-9._~:/%\[\]-]+", url):
        raise ValueError("Remote backend URL must be a plain base URL")
    return url


@dataclass
class Config:
    backend_url: str = ""
    api_key: str = ""
    device_id: str = ""
    hostname: str = ""
    allowed_backend_urls: frozenset[str] = frozenset()

    nfc_poll_interval: float = 0.3
    scale_read_interval: float = 0.1
    scale_report_interval: float = 1.0
    heartbeat_interval: float = 10.0
    stability_threshold: float = 2.0
    stability_window: float = 1.0

    tare_offset: int = 0
    calibration_factor: float = 1.0

    @classmethod
    def load(cls) -> "Config":
        cfg = cls()

        cfg.backend_url = os.environ.get("SPOOLBUDDY_BACKEND_URL", "")
        cfg.api_key = os.environ.get("SPOOLBUDDY_API_KEY", "")
        cfg.device_id = os.environ.get("SPOOLBUDDY_DEVICE_ID", "")
        cfg.hostname = os.environ.get("SPOOLBUDDY_HOSTNAME", "")

        if not cfg.backend_url:
            raise RuntimeError("SPOOLBUDDY_BACKEND_URL is required (e.g. https://printops.example)")
        try:
            cfg.backend_url = validate_backend_url(cfg.backend_url)
            cfg.allowed_backend_urls = frozenset(
                validate_switchable_backend_url(url)
                for url in os.environ.get("SPOOLBUDDY_ALLOWED_BACKEND_URLS", "").split()
            )
        except ValueError as exc:
            raise RuntimeError(f"Invalid SpoolBuddy backend configuration: {exc}") from exc
        if not cfg.api_key:
            raise RuntimeError("SPOOLBUDDY_API_KEY is required (create one in PrintOps Settings → API Keys)")

        # Default device_id from MAC address
        if not cfg.device_id:
            cfg.device_id = _get_mac_id()

        # Default hostname from system
        if not cfg.hostname:
            cfg.hostname = socket.gethostname()

        return cfg


def _get_mac_id() -> str:
    """Generate a stable device ID from the primary network interface MAC address.

    Interfaces are sorted by name so the same interface is always picked
    regardless of filesystem iteration order (eth0 before wlan0, etc.).
    """
    try:
        ifaces = sorted(Path("/sys/class/net").iterdir(), key=lambda p: p.name)
        for iface in ifaces:
            if iface.name == "lo":
                continue
            addr_file = iface / "address"
            if addr_file.exists():
                mac = addr_file.read_text().strip().replace(":", "")
                if mac and mac != "000000000000":
                    return f"sb-{mac}"
    except Exception:
        pass
    import uuid

    return f"sb-{uuid.uuid4().hex[:12]}"
