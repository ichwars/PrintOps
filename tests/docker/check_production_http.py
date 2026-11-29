"""Exercise the built PrintOps container via its published HTTP port."""

from __future__ import annotations

import argparse
import json
import re
from http.client import HTTPConnection


def get(connection: HTTPConnection, path: str, content_types: set[str]) -> bytes:
    connection.request("GET", path)
    with connection.getresponse() as response:
        if response.status != 200:
            raise RuntimeError(f"GET {path} returned HTTP {response.status}")
        media_type = response.headers.get_content_type()
        if media_type not in content_types:
            raise RuntimeError(f"GET {path} returned unexpected content type {media_type}")
        return response.read()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default=8001, type=int)
    args = parser.parse_args()
    connection = HTTPConnection("127.0.0.1", args.port, timeout=10)
    try:
        health = json.loads(get(connection, "/health", {"application/json"}))
        if health.get("status") != "healthy":
            raise RuntimeError("PrintOps health response is unhealthy")
        settings = json.loads(get(connection, "/api/v1/settings", {"application/json"}))
        if not isinstance(settings.get("language"), str):
            raise RuntimeError("Settings API did not return application settings")
        index = get(connection, "/", {"text/html"}).decode()
        asset = re.search(r'<script\b[^>]*\bsrc="(/assets/[\w.-]+\.js)"', index)
        if asset is None or "<title>PrintOps</title>" not in index:
            raise RuntimeError("PrintOps HTML is missing its built JavaScript entry point")
        if not get(connection, asset.group(1), {"application/javascript", "text/javascript"}):
            raise RuntimeError("PrintOps JavaScript entry point is empty")
    finally:
        connection.close()
    print("PrintOps production HTTP, settings, HTML and JavaScript checks passed.")


if __name__ == "__main__":
    main()
