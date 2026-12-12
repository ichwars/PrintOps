"""Resolve a print's stored submitter for notification templates."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.user import User


async def print_submitter_name(db: AsyncSession, archive_data: dict | None) -> str:
    submitter_id = (archive_data or {}).get("created_by_id")
    if type(submitter_id) is not int or submitter_id <= 0:
        return ""
    return await db.scalar(select(User.username).where(User.id == submitter_id, User.is_active.is_(True))) or ""
