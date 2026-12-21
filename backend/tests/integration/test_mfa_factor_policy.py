"""MFA challenges accept the server's granted and currently enabled factors."""

from unittest.mock import patch

import pytest
from sqlalchemy import select

from backend.app.api.routes.settings import set_setting
from backend.app.core.mfa_challenges import create_pre_auth_token
from backend.app.models.auth_ephemeral import AuthEphemeralToken
from backend.app.models.user import User
from backend.app.models.user_otp_code import UserOTPCode
from backend.tests.integration.test_long_lived_tokens_api import _setup_admin

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def _email_challenge(async_client, db_session, methods, *, email_enabled):
    await _setup_admin(async_client)
    user = await db_session.scalar(select(User).where(User.username == "tokenadmin"))
    user.email = "mfa@example.test"
    await set_setting(db_session, f"user_{user.id}_email_2fa_enabled", str(email_enabled).lower())
    challenge_id = "fixture-factor-policy"
    token = await create_pre_auth_token(db_session, user, challenge_id=challenge_id, methods=methods)
    async_client.cookies.set("2fa_challenge", challenge_id)
    return {"pre_auth_token": token}


@pytest.mark.parametrize(("methods", "email_enabled"), [(["totp", "backup"], True), (["email"], False)])
async def test_unavailable_email_factor_is_denied_without_side_effects(
    async_client, db_session, methods, email_enabled
):
    challenge = await _email_challenge(async_client, db_session, methods, email_enabled=email_enabled)

    with patch("backend.app.api.routes.mfa.send_email") as send_email:
        send = await async_client.post("/api/v1/auth/2fa/email/send", json=challenge)
        verify = await async_client.post(
            "/api/v1/auth/2fa/verify", json={**challenge, "method": "email", "code": "000000"}
        )

    assert send.status_code == verify.status_code == 403
    assert "access_token" not in verify.json()
    send_email.assert_not_called()
    assert await db_session.scalar(select(UserOTPCode.id)) is None
    assert await db_session.scalar(
        select(AuthEphemeralToken.id).where(AuthEphemeralToken.token == challenge["pre_auth_token"])
    )


async def test_email_delivery_failure_leaves_the_authorized_challenge_available(async_client, db_session):
    challenge = await _email_challenge(async_client, db_session, ["email"], email_enabled=True)
    smtp = {"server": "mail.example.test"}

    with (
        patch("backend.app.api.routes.mfa.get_smtp_settings", return_value=smtp),
        patch("backend.app.api.routes.mfa.send_email", side_effect=[RuntimeError("mail unavailable"), None]),
    ):
        failure = await async_client.post("/api/v1/auth/2fa/email/send", json=challenge)
        retry = await async_client.post("/api/v1/auth/2fa/email/send", json=challenge)

    assert failure.status_code == 500
    assert retry.status_code == 200
    assert retry.json()["pre_auth_token"] != challenge["pre_auth_token"]
