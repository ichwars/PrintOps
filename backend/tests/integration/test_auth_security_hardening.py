"""Integration tests for auth hardening fixes (#601, #613, #615, #616).

Grouped in one module because they all exercise the /api/v1/auth login and
refresh endpoints; each class corresponds to one audit issue.
"""

import pytest
from httpx import AsyncClient
from passlib.context import CryptContext
from sqlalchemy import select

from backend.app.core.auth import verify_password
from backend.app.models.user import User

AUTH_SETUP_URL = "/api/v1/auth/setup"
LOGIN_URL = "/api/v1/auth/login"


def _rounds_of(hashed: str) -> int:
    return int(hashed.split("$")[2])


class TestRehashOnLoginApi:
    """#601: a weak-round password hash is upgraded transparently on login."""

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_low_round_hash_upgraded_on_successful_login(self, async_client: AsyncClient, db_session):
        # Enable auth with an admin account (conftest injects the setup code header)
        setup = await async_client.post(
            AUTH_SETUP_URL,
            json={"auth_enabled": True, "admin_username": "rehash_admin", "admin_password": "Rehash_pw1"},
        )
        assert setup.status_code == 200

        # Simulate a legacy credential row: same password, 1 PBKDF2 round.
        weak_ctx = CryptContext(schemes=["pbkdf2_sha256"], pbkdf2_sha256__rounds=1)
        result = await db_session.execute(select(User).where(User.username == "rehash_admin"))
        user = result.scalar_one()
        user.password_hash = weak_ctx.hash("Rehash_pw1")
        await db_session.commit()
        assert _rounds_of(user.password_hash) == 1

        # Login still succeeds …
        resp = await async_client.post(LOGIN_URL, json={"username": "rehash_admin", "password": "Rehash_pw1"})
        assert resp.status_code == 200
        assert resp.json().get("access_token") or resp.json().get("pre_auth_token")

        # … and the stored hash was transparently upgraded to the configured rounds.
        db_session.expire_all()
        row = (await db_session.execute(select(User).where(User.username == "rehash_admin"))).scalar_one()
        from backend.app.core.config import settings

        assert _rounds_of(row.password_hash) >= settings.password_hash_rounds
        assert verify_password("Rehash_pw1", row.password_hash)


class TestLoginTimingOracle:
    """#614: unknown usernames must get a generic 401 like wrong passwords."""

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_unknown_user_login_returns_401(self, async_client: AsyncClient):
        await async_client.post(
            AUTH_SETUP_URL,
            json={"auth_enabled": True, "admin_username": "timing_admin", "admin_password": "Timing_pw1"},
        )

        resp = await async_client.post(LOGIN_URL, json={"username": "definitely_missing_user_614", "password": "wrong"})
        assert resp.status_code == 401
        body = resp.json()
        assert body["detail"] == "Incorrect username or password"
        assert "access_token" not in body


class TestLoginLockoutDosMitigation:
    """#613: the pre-auth failure bucket keys on username AND client IP."""

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_attacker_bucket_does_not_lock_out_user_from_other_ip(self, async_client: AsyncClient):
        from unittest.mock import patch as _patch

        from backend.app.api.routes.mfa import MAX_LOGIN_ATTEMPTS

        await async_client.post(
            AUTH_SETUP_URL,
            json={"auth_enabled": True, "admin_username": "dos_admin", "admin_password": "Dos_pw1"},
        )

        # An attacker floods the (victim, attacker-IP) bucket past the limit.
        codes: list[int] = []
        with _patch("backend.app.api.routes.auth._get_client_ip", return_value="10.77.0.9"):
            for _ in range(MAX_LOGIN_ATTEMPTS + 2):
                r = await async_client.post(LOGIN_URL, json={"username": "dos_admin", "password": "wrong"})
                codes.append(r.status_code)
        assert codes[-1] == 429, f"Attacker source must eventually be limited: {codes}"

        # The legitimate user from their own IP is NOT locked out (the fix).
        resp = await async_client.post(LOGIN_URL, json={"username": "dos_admin", "password": "Dos_pw1"})
        assert resp.status_code == 200, f"Victim locked out by third party: {resp.status_code}"
