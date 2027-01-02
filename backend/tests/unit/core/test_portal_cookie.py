"""The portal cookie must survive both HTTPS and its own scoped path (#641).

`__Host-` requires ``Path=/``, which is exactly what the portal cookie does not
have: it is scoped to the portal API so the browser sends it nowhere else. A
``__Host-`` name with a scoped path is rejected by browsers, which turns a
successful login into "no session" without any error to see. ``__Secure-`` keeps
the HTTPS-only guarantee and allows the path.
"""

from __future__ import annotations

from starlette.requests import Request

from backend.app.core import portal_auth


def _request(scheme: str) -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/portal/session",
            "raw_path": b"/api/v1/portal/session",
            "query_string": b"",
            "headers": [],
            "scheme": scheme,
            "server": ("portal.example.test", 443 if scheme == "https" else 80),
            "client": ("127.0.0.1", 41234),
        }
    )


def test_https_uses_a_secure_prefix_that_allows_the_scoped_path() -> None:
    name = portal_auth.portal_cookie_name(_request("https"))

    assert name.startswith("__Secure-")
    assert not name.startswith("__Host-")
    assert name == portal_auth.SECURE_PORTAL_COOKIE


def test_plain_http_keeps_the_unprefixed_name() -> None:
    assert portal_auth.portal_cookie_name(_request("http")) == portal_auth.PORTAL_COOKIE


def test_cookie_path_is_scoped_to_the_portal_api() -> None:
    path = portal_auth.portal_cookie_path()

    assert path.endswith("/portal")
    assert path != "/"
