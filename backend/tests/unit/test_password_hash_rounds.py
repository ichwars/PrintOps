"""Unit tests for #601: PBKDF2 work-factor hardening and rehash-on-login.

The production default is 600,000 rounds (OWASP); the test suite itself runs
with a cheap value (PASSWORD_HASH_ROUNDS=1000, set in backend/tests/conftest.py)
because it logs in constantly. Rehash-on-login transparently upgrades hashes
minted with weaker rounds on the next successful authentication.
"""

import pytest
from passlib.context import CryptContext
from sqlalchemy import select

from backend.app.core.auth import (
    authenticate_user,
    authenticate_user_by_email,
    dummy_hash,
    get_password_hash,
    pwd_context,
    verify_password,
)
from backend.app.core.config import Settings, settings
from backend.app.models.user import User


def _rounds_of(hashed: str) -> int:
    """Extract the encoded work factor from a modular-crypt-format hash."""
    return int(hashed.split("$")[2])


def test_production_default_uses_owasp_recommended_rounds():
    """The shipped default must be 600k, independent of the test override."""
    assert Settings.model_fields["password_hash_rounds"].default == 600_000


def test_pwd_context_honours_configured_rounds():
    """Hashes minted by the app context carry the configured work factor."""
    assert _rounds_of(get_password_hash("secret")) == settings.password_hash_rounds


def test_mfa_shares_the_password_context():
    """mfa.py must not carry its own default-rounds context (#601)."""
    from backend.app.api.routes import mfa

    assert mfa.pwd_context is pwd_context
    assert _rounds_of(mfa.pwd_context.hash("otp-code")) == settings.password_hash_rounds


def test_dummy_hash_is_cached_and_never_verifies_a_real_secret():
    first = dummy_hash()
    assert dummy_hash() is first  # module-level cache — one PBKDF2 hash per process
    assert not verify_password("any-password", first)


@pytest.mark.asyncio
async def test_rehash_on_login_upgrades_weak_hash(db_session):
    """A legacy low-round hash verifies AND is transparently re-hashed (#601)."""
    weak_ctx = CryptContext(schemes=["pbkdf2_sha256"], pbkdf2_sha256__rounds=1)
    user = User(
        username="rehash_user",
        email="rehash_user@example.com",
        password_hash=weak_ctx.hash("ValidPass1!"),
        role="user",
        is_active=True,
    )
    db_session.add(user)
    await db_session.commit()

    result = await authenticate_user(db_session, "rehash_user", "ValidPass1!")
    assert result is not None, "login with a weak-round hash must still succeed"
    assert _rounds_of(result.password_hash) >= settings.password_hash_rounds
    assert pwd_context.needs_update(result.password_hash) is False
    assert verify_password("ValidPass1!", result.password_hash)


@pytest.mark.asyncio
async def test_rehash_on_login_by_email_upgrades_weak_hash(db_session):
    """The email-based authentication path gets the same upgrade."""
    weak_ctx = CryptContext(schemes=["pbkdf2_sha256"], pbkdf2_sha256__rounds=1)
    user = User(
        username="rehash_email_user",
        email="rehash_email@example.com",
        password_hash=weak_ctx.hash("ValidPass2!"),
        role="user",
        is_active=True,
    )
    db_session.add(user)
    await db_session.commit()

    result = await authenticate_user_by_email(db_session, "rehash_email@example.com", "ValidPass2!")
    assert result is not None
    assert _rounds_of(result.password_hash) >= settings.password_hash_rounds
    assert verify_password("ValidPass2!", result.password_hash)


@pytest.mark.asyncio
async def test_current_hash_is_not_rewritten_on_login(db_session):
    """A hash at the configured rounds is left byte-identical (no churn)."""
    user = User(
        username="rehash_current_user",
        email="rehash_current@example.com",
        password_hash=get_password_hash("ValidPass3!"),
        role="user",
        is_active=True,
    )
    db_session.add(user)
    await db_session.commit()
    original_hash = user.password_hash

    result = await authenticate_user(db_session, "rehash_current_user", "ValidPass3!")
    assert result is not None
    assert result.password_hash == original_hash


@pytest.mark.asyncio
async def test_wrong_password_returns_none_and_leaves_hash_alone(db_session):
    user = User(
        username="rehash_wrong_pw",
        email="rehash_wrong_pw@example.com",
        password_hash=get_password_hash("ValidPass4!"),
        role="user",
        is_active=True,
    )
    db_session.add(user)
    await db_session.commit()
    original_hash = user.password_hash

    assert await authenticate_user(db_session, "rehash_wrong_pw", "wrong") is None
    row = (await db_session.execute(select(User).where(User.username == "rehash_wrong_pw"))).scalar_one()
    assert row.password_hash == original_hash
