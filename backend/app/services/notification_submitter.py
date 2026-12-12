"""Resolve a print's stored submitter for notification templates."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.user import User


def _submitter_id(archive_data: dict | None) -> int | None:
    value = (archive_data or {}).get("created_by_id")
    return value if type(value) is int and value > 0 else None


def is_generic_webhook(provider_type: object, config: object) -> bool:
    return (
        provider_type == "webhook" and isinstance(config, dict) and config.get("payload_format", "generic") == "generic"
    )


async def print_submitter_name(db: AsyncSession, archive_data: dict | None) -> str:
    submitter_id = _submitter_id(archive_data)
    if submitter_id is None:
        return ""
    return await db.scalar(select(User.username).where(User.id == submitter_id, User.is_active.is_(True))) or ""


async def print_submitter_email(db: AsyncSession, archive_data: dict | None) -> str | None:
    submitter_id = _submitter_id(archive_data)
    if submitter_id is None:
        return None
    email = await db.scalar(select(User.email).where(User.id == submitter_id, User.is_active.is_(True)))
    return (email or "").strip() or None
