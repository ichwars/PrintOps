"""Shared API validation and conflict detail for local and remote inventory identifiers."""

from fastapi import HTTPException

from backend.app.utils.tag_normalization import LEGACY_TAG_UID_LENGTH, MAX_TAG_UID_LENGTH, normalize_hex


def tag_conflict(spool_id: int, field: str) -> HTTPException:
    return HTTPException(
        409,
        detail={
            "code": "tag_already_linked",
            "field": field,
            "spool_id": spool_id,
            "message": f"Tag is already linked to spool {spool_id}",
        },
    )


def validate_tag_input(
    raw_value: str | None, normalized_value: str | None, field_name: str, exact_len: int | None = None
) -> None:
    if raw_value is None:
        return
    raw = str(raw_value).strip()
    if not raw:
        return
    if normalized_value is None:
        raise HTTPException(422, f"{field_name} must contain hexadecimal characters")
    if len(normalized_value) % 2 != 0:
        raise HTTPException(422, f"{field_name} must have an even number of hex characters")
    if exact_len is not None and len(normalized_value) != exact_len:
        raise HTTPException(422, f"{field_name} must be exactly {exact_len} hex characters")


def linked_tag_uid(raw_uid: str | None, stored_uid: str | None) -> str | None:
    uid = normalize_hex(raw_uid) or None
    validate_tag_input(raw_uid, uid, "tag_uid")
    if uid is not None and len(uid) > MAX_TAG_UID_LENGTH:
        raise HTTPException(422, f"tag_uid must be at most {MAX_TAG_UID_LENGTH} hex characters")
    existing = normalize_hex(stored_uid)
    if (
        uid is not None
        and len(uid) == LEGACY_TAG_UID_LENGTH < len(existing) <= MAX_TAG_UID_LENGTH
        and existing.endswith(uid)
    ):
        # Some readers only send the legacy suffix of the tag already on this spool.
        return existing
    return uid
