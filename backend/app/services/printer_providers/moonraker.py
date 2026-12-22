"""Read-only Moonraker adapter using the PrintOps observation contract."""

from __future__ import annotations

import math
from dataclasses import replace

from .observation import PrinterActivity, PrinterObservation
from .transport import PrinterTarget, ProviderError, printer_http_client, read_json

_ACTIVITIES: dict[str, PrinterActivity] = {
    "standby": "idle",
    "printing": "printing",
    "paused": "paused",
    "complete": "complete",
    "cancelled": "cancelled",
    "error": "error",
}


def _object(data: dict, key: str) -> dict:
    value = data.get(key)
    return value if isinstance(value, dict) else {}


def _text(value: object, max_length: int = 100) -> str | None:
    if isinstance(value, str) and value.strip():
        return "".join(char for char in value if char.isprintable())[:max_length] or None
    return None


def _number(value: object) -> float | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


async def observe_moonraker(target: PrinterTarget, key: str | None) -> PrinterObservation:
    async with printer_http_client() as client:
        info = await read_json(client, target, "server/info", key)
        if not isinstance(info.get("klippy_connected"), bool) or not isinstance(info.get("klippy_state"), str):
            raise ProviderError("invalid_response")
        observation = PrinterObservation(
            activity="not_ready",
            api_version=_text(info.get("api_version_string")),
            provider_version=_text(info.get("moonraker_version")),
            history_available=isinstance(info.get("components"), list) and "history" in info["components"],
        )
        if not info["klippy_connected"] or info["klippy_state"] != "ready":
            return observation
        result = await read_json(
            client,
            target,
            "printer/objects/query",
            key,
            params={
                "print_stats": "state,filename",
                "virtual_sdcard": "progress",
                "extruder": "temperature",
                "heater_bed": "temperature",
            },
        )

    status = result.get("status")
    if not isinstance(status, dict):
        raise ProviderError("invalid_response")
    stats = _object(status, "print_stats")
    activity = _ACTIVITIES.get(_text(stats.get("state")) or "", "unknown")
    active = activity in ("printing", "paused")
    progress = _number(_object(status, "virtual_sdcard").get("progress")) if active else None
    return replace(
        observation,
        activity=activity,
        filename=_text(stats.get("filename"), 255) if active else None,
        progress=round(progress * 100, 1) if progress is not None and 0 <= progress <= 1 else None,
        nozzle_temperature=_number(_object(status, "extruder").get("temperature")),
        bed_temperature=_number(_object(status, "heater_bed").get("temperature")),
    )
