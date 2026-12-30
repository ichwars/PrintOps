"""Shared listing work and UTC-based FTP LIST timestamps."""

import asyncio
import logging
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

# Import the FTP reply type only. The caller supplies the printer transport.
from ftplib import Error as FTPError, error_perm  # nosec B402

from backend.app.services.ftp_background import clear_stall, record_stall

logger = logging.getLogger("backend.app.services.bambu_ftp")


@dataclass(frozen=True)
class FileListResult:
    files: list[dict]
    available: bool
    timed_out: bool = False
    error: Exception | None = field(default=None, repr=False, compare=False)

    @property
    def missing(self):
        return listing_missing(self.error)


def _error_chain(error):
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        yield error
        error = error.__cause__


def listing_missing(error):
    """A missing directory differs from an unread one, including wrapped errors."""
    for cause in _error_chain(error):
        if isinstance(cause, error_perm) and str(cause).startswith("550"):
            return not any(word in str(cause).lower() for word in ("denied", "permission", "access"))
    return False


def _transport_failure(error):
    """Return whether an error or its cause makes the FTP session unsafe to reuse."""
    for cause in _error_chain(error):
        if isinstance(cause, error_perm):
            return False
        if isinstance(cause, (OSError, FTPError)):
            return True
    return False


# Loop and credentials are part of the identity; never log this key.
_inflight_listings: dict[tuple, tuple[asyncio.Future, threading.Event]] = {}


async def list_files_result(client_factory, ip_address, access_code, path, timeout, socket_timeout, printer_model):
    loop = asyncio.get_running_loop()
    key = (loop, ip_address, access_code, path, socket_timeout, printer_model)
    running = _inflight_listings.get(key)
    if running is None or running[0].done():
        connected = threading.Event()

        def fetch():
            client = client_factory(ip_address, access_code, timeout=socket_timeout, printer_model=printer_model)
            try:
                if not client.connect():
                    return FileListResult([], False)
                connected.set()
                files = client.list_files(path, raise_on_error=True)
                clear_stall(ip_address)
                return FileListResult(files, True)
            except Exception as error:
                cause = error.__cause__ or error
                if isinstance(cause, TimeoutError):
                    record_stall(ip_address, "directory listing timed out")
                return FileListResult([], False, error=error)
            finally:
                if connected.is_set():
                    client.disconnect()

        future = loop.run_in_executor(None, fetch)
        running = (future, connected)
        _inflight_listings[key] = running

        def forget(done):
            current = _inflight_listings.get(key)
            if current is not None and current[0] is done:
                _inflight_listings.pop(key, None)
            if not done.cancelled():
                done.exception()

        future.add_done_callback(forget)
    future, connected = running
    try:
        result = await asyncio.wait_for(asyncio.shield(future), timeout)
    except TimeoutError as error:
        record_stall(ip_address, "directory listing deadline expired")
        logger.warning("FTP list_files timed out after %ss for %s", timeout, path)
        return FileListResult([], False, timed_out=connected.is_set(), error=error)
    return FileListResult([dict(row) for row in result.files], result.available, result.timed_out, result.error)


async def list_files_result_many(
    client_factory,
    ip_address,
    access_code,
    paths,
    timeout,
    socket_timeout,
    printer_model,
    *,
    before_path=None,
    stop_after=None,
):
    """List directories sequentially over one connection, returning ``(path, result)`` pairs.

    ``timeout`` is a per-directory budget; the aggregate deadline is
    ``timeout * len(paths)``, matching the former independent listings. FTP
    permission replies, including 550 missing-directory and permission
    responses, are directory results and do not end the walk. An OSError,
    TimeoutError, or other FTP error, including a wrapped cause, ends it
    because the session may be wedged.
    """
    paths = tuple(paths)
    if not paths:
        return []
    timeout *= len(paths)
    loop = asyncio.get_running_loop()
    connected = threading.Event()
    results = []
    results_lock = threading.Lock()

    def snapshot():
        with results_lock:
            return list(results)

    def add_result(path, result):
        with results_lock:
            results.append((path, result))

    def fetch():
        client = client_factory(ip_address, access_code, timeout=socket_timeout, printer_model=printer_model)
        try:
            try:
                if not client.connect():
                    add_result(paths[0], FileListResult([], False))
                    return snapshot()
            except Exception as error:
                cause = error.__cause__ or error
                if isinstance(cause, TimeoutError):
                    record_stall(ip_address, "directory listing timed out")
                add_result(paths[0], FileListResult([], False, error=error))
                return snapshot()
            connected.set()
            for path in paths:
                if before_path is not None:
                    before_path(path)
                try:
                    files = client.list_files(path, raise_on_error=True)
                except Exception as error:
                    cause = error.__cause__ or error
                    if isinstance(cause, TimeoutError):
                        record_stall(ip_address, "directory listing timed out")
                    result = FileListResult([], False, error=error)
                    transport_failed = _transport_failure(error)
                else:
                    clear_stall(ip_address)
                    result = FileListResult([dict(row) for row in files], True)
                    transport_failed = False
                add_result(path, result)
                if transport_failed:
                    break
                if stop_after is not None and stop_after(path, result):
                    break
            return snapshot()
        finally:
            if connected.is_set():
                client.disconnect()

    future = loop.run_in_executor(None, fetch)

    def consume_result(done):
        if not done.cancelled():
            done.exception()

    future.add_done_callback(consume_result)
    try:
        return await asyncio.wait_for(asyncio.shield(future), timeout)
    except TimeoutError as error:
        record_stall(ip_address, "directory listing deadline expired")
        logger.warning("FTP list_files timed out after %ss for %s", timeout, ", ".join(paths))
        completed = snapshot()
        if len(completed) < len(paths):
            path = paths[len(completed)]
            completed.append((path, FileListResult([], False, timed_out=connected.is_set(), error=error)))
        return completed


def _parse_list_mtime(month, day, time_or_year, *, now_utc=None):
    """Return a naive printer timestamp, choosing its year against UTC."""
    now_utc = now_utc or datetime.now(timezone.utc)
    if now_utc.tzinfo is not None:
        now_utc = now_utc.astimezone(timezone.utc).replace(tzinfo=None)
    try:
        if ":" in time_or_year:
            result = datetime.strptime(f"{month} {day} {now_utc.year} {time_or_year}", "%b %d %Y %H:%M")
            return result.replace(year=now_utc.year - 1) if result > now_utc + timedelta(days=1) else result
        return datetime.strptime(f"{month} {day} {time_or_year}", "%b %d %Y")
    except ValueError:
        return None
