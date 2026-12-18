"""Read-only status measurements and HTTP fixtures for the Moonraker WP2 acceptance."""

import argparse
import asyncio
import json
import math
import statistics
import time
from getpass import getpass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import httpx

API = "/api/v1"


def simulator_payload(path: str) -> dict | None:
    if path == "server/info":
        return {
            "klippy_connected": True,
            "klippy_state": "ready",
            "moonraker_version": "wp2-simulator",
            "api_version_string": "1.5.0",
            "components": ["history"],
        }
    if path == "printer/objects/query":
        return {
            "status": {
                "print_stats": {"state": "printing", "filename": "fixture/observation.gcode"},
                "virtual_sdcard": {"progress": 0.4},
                "extruder": {"temperature": 200.0},
                "heater_bed": {"temperature": 60.0},
            }
        }
    return None


def serve(bind: str, port: int, count: int, slow_sources: list[int], delay: float) -> None:
    class SimulatorHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            prefix, _, endpoint = urlsplit(self.path).path.removeprefix("/").partition("/")
            source = prefix.removeprefix("moonraker-")
            if not prefix.startswith("moonraker-") or not source.isascii() or not source.isdecimal():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            number = int(source)
            payload = simulator_payload(endpoint)
            if not 1 <= number <= count or payload is None:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            if number in slow_sources:
                time.sleep(delay)
            body = json.dumps({"result": payload}).encode()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                # The device poll closes a deliberately slow response after its timeout.
                pass

        def log_message(self, _format: str, *args: object) -> None:
            pass

    with ThreadingHTTPServer((bind, port), SimulatorHandler) as server:
        print(f"Serving {count} synthetic endpoints at /moonraker-1 through /moonraker-{count}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


async def get_json(client: httpx.AsyncClient, path: str) -> tuple[float, dict | list]:
    start = time.monotonic()
    try:
        response = await client.get(path)
    except httpx.HTTPError as error:
        raise ValueError(f"{path}: {type(error).__name__}") from None
    duration = (time.monotonic() - start) * 1000
    if response.status_code != 200:
        raise ValueError(f"{path}: HTTP {response.status_code}")
    return duration, response.json()


async def collect(
    client: httpx.AsyncClient,
    *,
    bambu_id: int,
    moonraker_id: int | None,
    expected_previews: int,
    samples: int,
    interval: float,
    combined: bool = False,
) -> dict:
    beta_on = moonraker_id is not None
    config_path = f"{API}/printer-previews/configuration"
    bambu_path = f"{API}/printers/{bambu_id}/status"
    overview_path = f"{API}/bulk/printer-overview?ids={bambu_id}"
    if (await get_json(client, config_path))[1] != {"enabled": beta_on}:
        raise ValueError("The live beta switch does not match the selected phase")

    started = time.monotonic()
    durations = []
    progress = []
    running_samples = 0
    transitions = []
    for sample in range(samples):
        if combined:
            duration, overview = await get_json(client, overview_path)
            if overview["moonraker_enabled"] != beta_on or len(overview["bambu"]) != 1:
                raise ValueError("The overview does not match the selected phase and Bambu reference")
            bambu = overview["bambu"][0]
            previews = overview["moonraker"]
            if not beta_on and previews:
                raise ValueError("The overview returned Moonraker devices while beta was off")
        elif beta_on:
            (duration, bambu), (_, previews) = await asyncio.gather(
                get_json(client, bambu_path), get_json(client, f"{API}/printer-previews/")
            )
        else:
            duration, bambu = await get_json(client, bambu_path)
        if beta_on:
            if len(previews) != expected_previews:
                raise ValueError(f"Expected {expected_previews} preview devices, received {len(previews)}")
            moonraker = next((printer for printer in previews if printer["id"] == moonraker_id), None)
            if moonraker is None:
                raise ValueError("The reference Moonraker is missing from the preview list")
            freshness = moonraker["status"]["freshness"]
            if not transitions or freshness != transitions[-1]["freshness"]:
                transitions.append({"elapsed_s": round(time.monotonic() - started, 2), "freshness": freshness})
        if bambu["id"] != bambu_id or not bambu["connected"]:
            raise ValueError("The Bambu reference status is missing or disconnected")
        durations.append(duration)
        if bambu["state"] == "RUNNING":
            running_samples += 1
            if bambu["progress"] is not None:
                progress.append(bambu["progress"])
        if sample < samples - 1:
            await asyncio.sleep(max(0, started + (sample + 1) * interval - time.monotonic()))

    if (await get_json(client, config_path))[1] != {"enabled": beta_on}:
        raise ValueError("The live beta switch changed during the phase")
    return {
        "phase": "beta-on" if beta_on else "beta-off",
        "samples": len(durations),
        "interval_s": interval,
        "duration_s": round(time.monotonic() - started, 2),
        "preview_sources": expected_previews if beta_on else 0,
        "combined_status_ms" if combined else "bambu_status_ms": {
            "median": round(statistics.median(durations), 3),
            "p95": round(sorted(durations)[math.ceil(len(durations) * 0.95) - 1], 3),
            "max": round(max(durations), 3),
        },
        "bambu_running_samples": running_samples,
        "bambu_observed_progress_values": sorted(set(progress)),
        "reference_freshness_changes": transitions,
    }


async def measure(args: argparse.Namespace) -> dict:
    url = urlsplit(args.url)
    if (
        url.scheme not in ("http", "https")
        or not url.hostname
        or url.username is not None
        or url.password is not None
        or url.query
        or url.fragment
    ):
        raise ValueError("Use the PrintOps base URL without credentials, query or fragment")
    key = getpass("PrintOps status API key: ")
    async with httpx.AsyncClient(
        base_url=args.url.rstrip("/"),
        headers={"X-API-Key": key},
        follow_redirects=False,
        trust_env=False,
        timeout=10,
    ) as client:
        return await collect(
            client,
            bambu_id=args.bambu_id,
            moonraker_id=args.moonraker_id,
            expected_previews=args.expected_previews,
            samples=args.samples,
            interval=args.interval,
            combined=args.combined,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    simulator = modes.add_parser("simulate", help="serve synthetic Moonraker read endpoints")
    simulator.add_argument("--bind", required=True, help="address on the isolated simulator host")
    simulator.add_argument("--port", type=int, default=7125)
    simulator.add_argument("--count", type=int, default=8)
    simulator.add_argument("--slow-source", type=int, action="append", default=[])
    simulator.add_argument("--delay", type=float, default=5.0)
    measurement = modes.add_parser("measure", help="record one A/B phase using the PrintOps status API")
    measurement.add_argument("--url", required=True)
    measurement.add_argument("--bambu-id", required=True, type=int)
    measurement.add_argument("--moonraker-id", type=int, help="include this reference printer during the beta-on phase")
    measurement.add_argument("--expected-previews", type=int, default=9)
    measurement.add_argument("--samples", type=int, default=120)
    measurement.add_argument("--interval", type=float, default=1.0)
    measurement.add_argument("--combined", action="store_true", help="measure the shared dashboard status API")
    args = parser.parse_args()
    if args.mode == "simulate":
        if (
            args.count < 1
            or not math.isfinite(args.delay)
            or args.delay < 0
            or any(not 1 <= source <= args.count for source in args.slow_source)
        ):
            parser.error("Use a positive count, a nonnegative delay and slow sources within the configured range")
        serve(args.bind, args.port, args.count, args.slow_source, args.delay)
    else:
        if args.samples < 1 or not math.isfinite(args.interval) or args.interval < 0 or args.expected_previews < 1:
            parser.error("Use positive sample and preview counts and a nonnegative interval")
        try:
            print(json.dumps(asyncio.run(measure(args)), indent=2))
        except (KeyError, TypeError, ValueError) as error:
            parser.exit(1, f"Measurement failed: {error}\n")


if __name__ == "__main__":
    main()
