"""Activation rules shared by the preview and explicitly supported dispatch providers."""

from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.printer import PrinterIdentity
from backend.app.models.printer_preview import PrinterPreview
from backend.app.models.settings import Settings

PreviewProvider = Literal["moonraker", "prusalink", "octoprint"]
MOONRAKER_BETA_KEY = "moonraker_beta_enabled"
PRUSALINK_BETA_KEY = "prusalink_beta_enabled"
OCTOPRINT_BETA_KEY = "octoprint_beta_enabled"
BETA_SETTING_KEYS: dict[str, str] = {
    "moonraker": MOONRAKER_BETA_KEY,
    "prusalink": PRUSALINK_BETA_KEY,
    "octoprint": OCTOPRINT_BETA_KEY,
}


# Only overridden by the simulator tests until binary dispatch is approved.
_PRUSALINK_BGCODE_RELEASED = False


def raw_gcode_format_allowed(provider: str, file_type: object) -> bool:
    return file_type == "gcode" or (file_type == "bgcode" and provider == "prusalink" and _PRUSALINK_BGCODE_RELEASED)


async def provider_beta_enabled(db: AsyncSession, provider: str) -> bool:
    key = BETA_SETTING_KEYS.get(provider)
    return key is not None and await db.scalar(select(Settings.value).where(Settings.key == key)) == "true"


async def enabled_beta_providers(db: AsyncSession) -> set[str]:
    keys = set(
        await db.scalars(
            select(Settings.key).where(Settings.key.in_(BETA_SETTING_KEYS.values()), Settings.value == "true")
        )
    )
    return {provider for provider, key in BETA_SETTING_KEYS.items() if key in keys}


def preview_printer_query():
    return (
        select(PrinterIdentity, PrinterPreview)
        .join(PrinterPreview, PrinterPreview.printer_id == PrinterIdentity.id)
        .where(
            PrinterIdentity.provider.in_(BETA_SETTING_KEYS),
            PrinterIdentity.provider == PrinterPreview.provider,
        )
    )
