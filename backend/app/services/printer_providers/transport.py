"""Bounded read-only HTTP requests to a configured local printer."""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import re
import socket
import ssl
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from urllib.parse import urlsplit

import certifi
import httpx
import psutil

from backend.app.api.routes._url_safety import (
    CLOUD_METADATA_IPS,
    assert_safe_lan_service_url,
    canonical_url_hostname,
)

_LAN_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "fc00::/7",
    )
)
_BASE_PATH = re.compile(r"(?:/[a-zA-Z0-9_-]+)*")
_HOSTNAME = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?")
_MAX_RESPONSE_BYTES = 256 * 1024
_READ_ENDPOINTS = frozenset({"server/info", "printer/objects/query", "server/history/list"})
_PRUSALINK_READ_ENDPOINTS = frozenset({"api/version", "api/v1/info", "api/v1/status", "api/v1/job", "api/v1/storage"})
_JOB_POST_ENDPOINTS = frozenset(
    {
        "server/files/upload",
        "printer/print/start",
        "printer/print/pause",
        "printer/print/resume",
        "printer/print/cancel",
    }
)
_JOB_FILE_ENDPOINT = re.compile(r"server/files/gcodes/printops-[a-f0-9]{32}\.gcode")
_OCTOPRINT_READ_ENDPOINTS = frozenset({"api/version", "api/job", "api/printer"})
_OCTOPRINT_POST_ENDPOINTS = frozenset({"api/job", "api/files/local", "api/login"})
_OCTOPRINT_FILE = re.compile(r"(?:api|downloads)/files/local/printops-[a-f0-9]{32}\.gcode")
_PRUSALINK_ATTEMPT_NAME = (
    re.compile(r"printops-[a-f0-9]{32}\.gcode"),
    re.compile(r"printops-[a-f0-9]{32}\.bgcode"),
)
_PRUSALINK_ATTEMPT_FILE = (
    re.compile(rf"api/v1/files/[A-Za-z0-9_-]{{1,63}}/{_PRUSALINK_ATTEMPT_NAME[0].pattern}"),
    re.compile(rf"api/v1/files/usb/{_PRUSALINK_ATTEMPT_NAME[1].pattern}"),
)
_PRUSALINK_USB_ALIAS = (
    re.compile(r"[A-Za-z0-9_~-]{1,8}\.[Gg][Cc][Oo]"),
    # A binary attempt uses the alias reported by the printer. Its exact link,
    # long name and bytes are checked before the alias can be bound to a job.
    re.compile(r"[A-Za-z0-9_~-]{1,8}\.[A-Za-z0-9]{1,3}"),
)
_PRUSALINK_JOB_ACTION = re.compile(r"api/v1/job/[1-9][0-9]{0,9}/(?:pause|resume)")
_PRUSALINK_JOB_CANCEL = re.compile(r"api/v1/job/[1-9][0-9]{0,9}")


# Reuse trust setup across polls while keeping each request pool target-specific.
_TLS_CONTEXT = ssl.create_default_context(cafile=certifi.where())

# Device transfers are bounded by a base budget plus a share per payload byte:
# the accepted 64 MiB ceiling (``MAX_RAW_GCODE_BYTES``) cannot cross a slow LAN
# link inside a fixed minute, and a torn timeout leaves half a file behind.
_UPLOAD_BASE_SECONDS = 60
_VERIFY_BASE_SECONDS = 45
_SLOWEST_TRANSFER_BYTES_PER_SECOND = 256 * 1024


def printer_http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(verify=_TLS_CONTEXT, trust_env=False, follow_redirects=False)


def _transfer_deadline(size: int, base_seconds: int) -> float:
    return base_seconds + max(size, 0) / _SLOWEST_TRANSFER_BYTES_PER_SECOND


def upload_timeout(size: int) -> float:
    """Deadline for pushing ``size`` bytes to a printer."""
    return _transfer_deadline(size, _UPLOAD_BASE_SECONDS)


def verify_timeout(size: int) -> float:
    """Deadline for reading ``size`` bytes back from a printer."""
    return _transfer_deadline(size, _VERIFY_BASE_SECONDS)


def _is_certificate_error(error: BaseException) -> bool:
    """Whether a transport failure is the client rejecting the peer certificate.

    httpx wraps the ``ssl`` failure raised by the connection layer, so the
    certificate error is only reachable through the exception chain.
    """
    seen: set[int] = set()
    pending: BaseException | None = error
    while pending is not None and id(pending) not in seen:
        seen.add(id(pending))
        if isinstance(pending, ssl.SSLCertVerificationError):
            return True
        if isinstance(pending, ssl.SSLError) and "CERTIFICATE_VERIFY_FAILED" in str(pending):
            return True
        pending = pending.__cause__ or pending.__context__
    return False


class ProviderError(Exception):
    """Stable error code, independent of upstream responses and request secrets."""


@dataclass(frozen=True)
class PrinterTarget:
    url: str
    address: str
    # Binary dispatch callers must opt in after checking the format release gate.
    prusalink_bgcode: bool = False

    @property
    def host(self) -> str:
        return urlsplit(self.url).hostname or ""

    def accepts_prusalink_attempt(self, filename: str) -> bool:
        return bool(_PRUSALINK_ATTEMPT_NAME[self.prusalink_bgcode].fullmatch(filename))

    def accepts_prusalink_usb_alias(self, filename: str) -> bool:
        return bool(_PRUSALINK_USB_ALIAS[self.prusalink_bgcode].fullmatch(filename))

    def request_url(self, endpoint: str, *, method: str = "GET") -> httpx.URL:
        prusalink_file = _PRUSALINK_ATTEMPT_FILE[self.prusalink_bgcode].fullmatch(endpoint)
        permitted = (
            method == "GET"
            and (
                endpoint in _READ_ENDPOINTS
                or endpoint in _PRUSALINK_READ_ENDPOINTS
                or endpoint in _OCTOPRINT_READ_ENDPOINTS
                or prusalink_file
                or (endpoint.startswith("usb/") and self.accepts_prusalink_usb_alias(endpoint[4:]))
                or _OCTOPRINT_FILE.fullmatch(endpoint)
                or _JOB_FILE_ENDPOINT.fullmatch(endpoint)
            )
        ) or (
            method == "POST"
            and (
                endpoint in _JOB_POST_ENDPOINTS
                or endpoint in _OCTOPRINT_POST_ENDPOINTS
                or (endpoint.startswith("api/v1/files/usb/") and prusalink_file)
                or (endpoint.startswith("api/") and _OCTOPRINT_FILE.fullmatch(endpoint))
            )
        )
        permitted = (
            permitted
            or (method == "PUT" and (prusalink_file or _PRUSALINK_JOB_ACTION.fullmatch(endpoint)))
            or (method == "DELETE" and _PRUSALINK_JOB_CANCEL.fullmatch(endpoint))
        )
        if not permitted:
            raise ValueError("Unsupported printer endpoint")
        return httpx.URL(f"{self.url}/{endpoint}").copy_with(host=self.address)


async def _resolve(host: str, port: int) -> set[str]:
    try:
        return {str(ipaddress.ip_address(host))}
    except ValueError:
        records = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
        return {str(record[4][0]) for record in records}


def _allowed_address(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    if "%" in value or address in CLOUD_METADATA_IPS or not any(address in net for net in _LAN_NETWORKS):
        return False
    local = {
        record.address.partition("%")[0]
        for addresses in psutil.net_if_addrs().values()
        for record in addresses
        if record.family in (socket.AF_INET, socket.AF_INET6)
    }
    return str(address) not in local


async def resolve_target(value: str) -> PrinterTarget:
    raw = value.strip().rstrip("/")
    try:
        if not raw or len(raw) > 400 or any(ord(char) <= 32 or ord(char) >= 127 for char in raw):
            raise ValueError
        assert_safe_lan_service_url(raw, label="Printer URL")
        parsed = urlsplit(raw)
        host = canonical_url_hostname(parsed.hostname)
        port = parsed.port
        if (
            parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or chr(92) in raw
            or "?" in raw
            or "#" in raw
            or port == 0
            or not _BASE_PATH.fullmatch(parsed.path)
            or (":" not in host and not _HOSTNAME.fullmatch(host))
        ):
            raise ValueError
    except ValueError:
        raise ProviderError("invalid_target") from None

    try:
        async with asyncio.timeout(3):
            addresses = await _resolve(host, port or (443 if parsed.scheme == "https" else 80))
    except (OSError, TimeoutError):
        raise ProviderError("unreachable") from None
    if not addresses or not all(_allowed_address(address) for address in addresses):
        raise ProviderError("invalid_target")
    host_literal = f"[{host}]" if ":" in host else host
    authority = f"{host_literal}:{port}" if port is not None else host_literal
    return PrinterTarget(f"{parsed.scheme}://{authority}{parsed.path}", sorted(addresses)[0])


@asynccontextmanager
async def stream_response(
    client: httpx.AsyncClient,
    target: PrinterTarget,
    method: str,
    endpoint: str,
    api_key: str | None,
    *,
    timeout: float,
    extra_headers: dict[str, str] | None = None,
    **request_options,
) -> AsyncIterator[httpx.Response]:
    if not _allowed_address(target.address):
        raise ProviderError("invalid_target")
    headers = {
        **(extra_headers or {}),
        "Host": urlsplit(target.url).netloc,
        "Accept": "application/json",
        "Accept-Encoding": "identity",
    }
    if api_key:
        headers["X-Api-Key"] = api_key
    try:
        async with (
            asyncio.timeout(timeout),
            client.stream(
                method,
                target.request_url(endpoint, method=method),
                headers=headers,
                extensions={"sni_hostname": target.host},
                follow_redirects=False,
                **request_options,
            ) as response,
        ):
            if response.status_code in (401, 403):
                raise ProviderError("access_denied")
            if response.headers.get("Content-Encoding", "identity") != "identity":
                raise ProviderError("invalid_response")
            yield response
    except (httpx.HTTPError, TimeoutError) as error:
        # A rejected certificate is a trust problem of this one device, not an
        # unreachable network. Keep verification mandatory and say why.
        if _is_certificate_error(error):
            raise ProviderError("tls_untrusted") from None
        raise ProviderError("unreachable") from None


async def response_json(response: httpx.Response, *, status_code: int = 200) -> dict:
    if response.status_code != status_code:
        raise ProviderError("invalid_response")
    body = bytearray()
    async for chunk in response.aiter_bytes(chunk_size=16_384):
        body.extend(chunk)
        if len(body) > _MAX_RESPONSE_BYTES:
            raise ProviderError("invalid_response")
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):
        raise ProviderError("invalid_response") from None
    if not isinstance(payload, dict):
        raise ProviderError("invalid_response")
    return payload


async def read_json(
    client: httpx.AsyncClient,
    target: PrinterTarget,
    endpoint: str,
    api_key: str | None,
    *,
    params: dict[str, str] | None = None,
) -> dict:
    if endpoint not in _READ_ENDPOINTS:
        raise ValueError("Unsupported read endpoint")
    async with stream_response(client, target, "GET", endpoint, api_key, timeout=4, params=params) as response:
        payload = await response_json(response)
    result = payload.get("result")
    if not isinstance(result, dict):
        raise ProviderError("invalid_response")
    return result


async def verify_file_response(response: httpx.Response, sha256: str, size: int) -> None:
    if response.status_code != 200:
        raise ProviderError("unverified_remote_file")
    digest = hashlib.sha256()
    received = 0
    async for chunk in response.aiter_bytes(chunk_size=65_536):
        received += len(chunk)
        if received > size:
            raise ProviderError("unverified_remote_file")
        digest.update(chunk)
    if received != size or digest.hexdigest() != sha256:
        raise ProviderError("unverified_remote_file")
