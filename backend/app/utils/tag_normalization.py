"""Shared helpers for normalizing RFID tag and tray identifiers."""

LEGACY_TAG_UID_LENGTH = 16
MAX_TAG_UID_LENGTH = 32


def normalize_hex(value: str | None) -> str:
    if not value:
        return ""
    hex_chars = "".join(ch for ch in str(value).strip() if ch in "0123456789abcdefABCDEF")
    return hex_chars.upper()


def normalize_tag_uid(value: str | None) -> str:
    uid = normalize_hex(value)
    # Older spool rows can contain only the least-significant bytes.
    return uid[-LEGACY_TAG_UID_LENGTH:]


def normalize_tray_uuid(value: str | None) -> str:
    uuid = normalize_hex(value)
    # DB column is VARCHAR(32). Keep canonical 32-char UUID when possible.
    if len(uuid) >= 32:
        uuid = uuid[:32]
    return uuid
