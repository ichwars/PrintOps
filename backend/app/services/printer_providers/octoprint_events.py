"""Bounded push observation for a single already observed OctoPrint job."""

import asyncio
import json
import logging
from urllib.parse import urlsplit

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from .octoprint import OctoPrintFile, octoprint_terminal_event
from .transport import _TLS_CONTEXT, PrinterTarget, ProviderError, _allowed_address, response_json, stream_response

_TERMINAL_EVENTS = ("PrintDone", "PrintFailed", "PrintCancelled")
_logger = logging.getLogger(__name__)


class _DirectConnection(connect):
    def process_redirect(self, exc: Exception) -> Exception:
        return exc


def _message(raw: str | bytes) -> dict:
    try:
        message = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    return message if isinstance(message, dict) else {}


async def wait_for_terminal(
    client: httpx.AsyncClient, target: PrinterTarget, key: str, expected_file: OctoPrintFile
) -> str | None:
    """Receive one matching terminal notice from the configured host, without reconnecting."""
    if not _allowed_address(target.address):
        raise ProviderError("invalid_target")
    async with stream_response(client, target, "POST", "api/login", key, timeout=4, json={"passive": True}) as response:
        payload = await response_json(response)
    user, session = payload.get("name"), payload.get("session")
    if (
        not isinstance(user, str)
        or not 1 <= len(user) <= 128
        or not user.isprintable()
        or ":" in user
        or not isinstance(session, str)
        or not 1 <= len(session) <= 128
        or not session.isascii()
        or not session.isalnum()
    ):
        raise ProviderError("access_denied")
    parsed = urlsplit(target.url)
    secure = parsed.scheme == "https"
    uri = f"{'wss' if secure else 'ws'}://{parsed.netloc}{parsed.path}/sockjs/websocket"
    # Verify the push channel against the same trusted store as the REST calls;
    # without this the socket would silently fall back to the system store. The
    # websockets client rejects an ssl argument for ws://, so it stays None there.
    tls = _TLS_CONTEXT if secure else None
    subscribe = {"subscribe": {"state": False, "plugins": False, "events": ["ClientAuthed", *_TERMINAL_EVENTS]}}
    authenticated = False
    try:
        async with _DirectConnection(
            uri,
            host=target.address,
            port=parsed.port or (443 if secure else 80),
            proxy=None,
            compression=None,
            open_timeout=4,
            close_timeout=1,
            max_size=64 * 1024,
            max_queue=4,
            ssl=tls,
        ) as socket:
            async with asyncio.timeout(90):
                await socket.send(json.dumps(subscribe))
                await socket.send(json.dumps({"auth": f"{user}:{session}"}))
                async for raw in socket:
                    message = _message(raw)
                    if "reauthRequired" in message:
                        raise ProviderError("access_denied")
                    event = message.get("event")
                    if not isinstance(event, dict):
                        continue
                    kind, body = event.get("type"), event.get("payload")
                    if not isinstance(kind, str) or not isinstance(body, dict):
                        continue
                    if kind == "ClientAuthed" and body.get("username") == user:
                        authenticated = True
                    elif authenticated:
                        result = octoprint_terminal_event(kind, body)
                        if result is not None and result[0] == expected_file:
                            return result[1]
    except (OSError, TimeoutError, WebSocketException) as error:
        # Only the failure type: the message can carry the host and the session.
        _logger.warning("OctoPrint terminal watch failed with %s", type(error).__name__)
        return None
    return None
