"""Issue and resolve account-bound credentials for virtual printer sessions."""

import hmac
import re
import secrets
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import SECRET_KEY, is_auth_enabled
from backend.app.core.permissions import Permission
from backend.app.core.row_visibility import RowVisibility
from backend.app.models.user import User
from backend.app.models.virtual_printer import (
    VP_MODE_ARCHIVE,
    VP_MODE_QUEUE,
    VP_MODE_REVIEW,
    VirtualPrinter,
    normalize_vp_mode,
)

_CODE_CHARS = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
_CODE_PATTERN = re.compile(f"[{_CODE_CHARS}]{{8}}")
_MODE_PERMISSIONS = {
    VP_MODE_ARCHIVE: (Permission.ARCHIVES_CREATE,),
    VP_MODE_REVIEW: (Permission.LIBRARY_UPLOAD,),
    VP_MODE_QUEUE: (Permission.LIBRARY_UPLOAD, Permission.QUEUE_CREATE),
}


@dataclass(frozen=True)
class PersonalVPIdentity:
    user_id: int
    code_digest: str = field(repr=False)


def can_use_personal_vp(user: User, printer: VirtualPrinter) -> bool:
    required = _MODE_PERMISSIONS.get(normalize_vp_mode(printer.mode) or "")
    if not user.is_active or not printer.enabled or required is None:
        return False

    access = RowVisibility(user, None, False)
    if not all(access.has_permission(permission) for permission in required):
        return False
    if printer.target_printer_id is not None:
        return access.allows_printer(printer.target_printer_id)
    return normalize_vp_mode(printer.mode) != VP_MODE_QUEUE or access.printer_ids != set()


def _digest(code: str) -> str:
    return hmac.digest(SECRET_KEY.encode(), b"printops/virtual-printer/personal-code\0" + code.encode(), "sha256").hex()


async def rotate_personal_code(db: AsyncSession, user_id: int) -> str | None:
    """Issue a one-time display value once the account has an eligible VP."""
    if not await is_auth_enabled(db):
        return None
    user = await db.get(User, user_id, populate_existing=True)
    if user is None or not user.is_active:
        return None
    printers = (await db.scalars(select(VirtualPrinter).where(VirtualPrinter.enabled.is_(True)))).all()
    if not any(can_use_personal_vp(user, printer) for printer in printers):
        return None

    for _ in range(5):
        code = "".join(secrets.choice(_CODE_CHARS) for _ in range(8))
        if any(printer.access_code == code for printer in printers):
            continue
        try:
            async with db.begin_nested():
                user.personal_vp_code_digest = _digest(code)
                await db.flush()
        except IntegrityError:
            user = await db.get(User, user_id, populate_existing=True)
            if user is None or not user.is_active:
                return None
            continue
        await db.commit()
        return code
    return None


async def verify_personal_vp_identity(db: AsyncSession, vp_id: int, identity: PersonalVPIdentity) -> User | None:
    """Recheck the account and its current code and grants before a write."""
    if not await is_auth_enabled(db):
        return None
    user = await db.get(User, identity.user_id, populate_existing=True)
    if user is None or not hmac.compare_digest(user.personal_vp_code_digest or "", identity.code_digest):
        return None
    printer = await db.get(VirtualPrinter, vp_id, populate_existing=True)
    return user if printer is not None and can_use_personal_vp(user, printer) else None


async def authenticate_personal_vp_code(db: AsyncSession, vp_id: int, code: str) -> PersonalVPIdentity | None:
    if _CODE_PATTERN.fullmatch(code) is None or not await is_auth_enabled(db):
        return None
    digest = _digest(code)
    user = await db.scalar(select(User).where(User.personal_vp_code_digest == digest, User.is_active.is_(True)))
    if user is None:
        return None
    printer = await db.get(VirtualPrinter, vp_id)
    if printer is None or not can_use_personal_vp(user, printer):
        return None
    return PersonalVPIdentity(user_id=user.id, code_digest=digest)
