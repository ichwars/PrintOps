"""Database helpers for administrator membership and account changes."""

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.group import Group
from backend.app.models.user import User


async def lock_administrator_group(db: AsyncSession) -> Group | None:
    """Serialize access changes that could remove the last administrator."""
    return await db.scalar(select(Group).where(Group.name == "Administrators").with_for_update())


async def has_other_active_admin(db: AsyncSession, user_id: int) -> bool:
    return (
        await db.scalar(
            select(User.id)
            .where(
                User.id != user_id,
                User.is_active.is_(True),
                or_(User.role == "admin", User.groups.any(Group.name == "Administrators")),
            )
            .limit(1)
        )
    ) is not None
