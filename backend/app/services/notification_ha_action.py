"""Explicitly approved Home Assistant scripts from print lifecycle events."""

import hashlib
import hmac
import json
import re
from dataclasses import dataclass, field
from typing import cast
from urllib.parse import urlsplit, urlunsplit

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.routes._url_safety import assert_safe_lan_service_url
from backend.app.models.notification import NotificationProvider
from backend.app.models.settings import Settings

HA_ACTION_EVENTS = frozenset({"print_start", "print_complete", "print_failed", "print_stopped"})
HA_ACTION_TEST_MESSAGE = "Home Assistant scripts run only for selected print events"
_SCRIPT_ENTITY = re.compile(r"script\.[a-z0-9_]{1,120}")


def is_homeassistant_action(provider: NotificationProvider) -> bool:
    return (
        cast(str, provider.provider_type) == "homeassistant"
        and getattr(provider, "homeassistant_action_enabled", False) is True
    )


async def homeassistant_action_auth_enabled(db: AsyncSession) -> bool:
    # Use the stored setting directly. A cached positive result is not enough for external side effects.
    value = await db.scalar(select(Settings.value).where(Settings.key == "auth_enabled"))
    return isinstance(value, str) and value.lower() == "true"


def homeassistant_script_entity(config: dict) -> str:
    entity = config.get("action_entity")
    if not isinstance(entity, str) or _SCRIPT_ENTITY.fullmatch(entity) is None:
        raise ValueError("Enter one Home Assistant script entity, for example script.print_signal")
    return entity


@dataclass(frozen=True)
class HomeAssistantScript:
    url: str
    token: str = field(repr=False)
    entity: str

    @property
    def approval(self) -> str:
        target = json.dumps([self.url, self.token, self.entity], separators=(",", ":"))
        return hashlib.sha256(target.encode()).hexdigest()


async def load_homeassistant_script(db: AsyncSession, config: dict) -> HomeAssistantScript:
    from backend.app.api.routes.settings import get_homeassistant_settings

    entity = homeassistant_script_entity(config)
    settings = await get_homeassistant_settings(db)
    url = settings.get("ha_url")
    token = settings.get("ha_token")
    if settings.get("ha_enabled") is not True or not url or not token:
        raise ValueError("Enable and configure the Home Assistant connection before approving a script")

    try:
        if (
            len(url) > 2048
            or any(ord(char) < 33 or ord(char) > 126 for char in url)
            or any(char in url for char in "?#\\")
        ):
            raise ValueError
        assert_safe_lan_service_url(url, label="Home Assistant URL")
        parts = urlsplit(url)
        if parts.username is not None or parts.password is not None or parts.port == 0 or parts.path not in {"", "/"}:
            raise ValueError
        base = str(httpx.URL(urlunsplit((parts.scheme, parts.netloc, "", "", "")))).rstrip("/")
        if len(token) > 4096 or any(ord(char) < 33 or ord(char) > 126 for char in token):
            raise ValueError
    except (ValueError, httpx.InvalidURL):
        raise ValueError("Use a valid HTTP(S) Home Assistant base URL and token for script actions") from None
    return HomeAssistantScript(f"{base}/api/services/script/turn_on", token, entity)


async def run_homeassistant_script(
    db: AsyncSession, provider: NotificationProvider, client: httpx.AsyncClient
) -> tuple[bool, str]:
    if not await homeassistant_action_auth_enabled(db):
        return False, "Home Assistant scripts require PrintOps authentication"
    try:
        config = json.loads(provider.config) if isinstance(provider.config, str) else provider.config
    except json.JSONDecodeError:
        config = None
    if not isinstance(config, dict):
        return False, "Invalid Home Assistant script configuration"
    try:
        script = await load_homeassistant_script(db, config)
    except ValueError as exc:
        return False, str(exc)
    approval = getattr(provider, "homeassistant_action_approval", None)
    if not isinstance(approval, str) or not hmac.compare_digest(approval, script.approval):
        return False, "An administrator must approve the current Home Assistant connection and script"

    try:
        async with client.stream(
            "POST",
            script.url,
            json={"entity_id": script.entity},
            headers={"Authorization": f"Bearer {script.token}"},
            follow_redirects=False,
            timeout=10.0,
        ) as response:
            status = response.status_code
    except (httpx.HTTPError, httpx.InvalidURL):
        return False, "Home Assistant script request failed"
    if 200 <= status < 300:
        return True, "Script started in Home Assistant"
    return False, f"HTTP {status} from the configured Home Assistant endpoint"
