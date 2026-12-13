"""Read bounded NDEF messages from the NTAG Type 2 user data area."""

from collections.abc import Iterator

MAX_NTAG_DATA_BYTES = 888  # User data of an NTAG216, starting at page 4.


class NdefParseError(ValueError):
    """The NTAG does not contain a well-formed supported NDEF message."""


def _find_message(data: bytes) -> bytes:
    # Older SpoolBuddy tags can carry a copy of the page 3 capability container.
    offset = 4 if data[:2] == b"\xe1\x10" and data[4:5] == b"\x03" else 0
    saw_other_tlv = False
    while offset < len(data):
        kind = data[offset]
        offset += 1
        if kind == 0x00:
            continue
        if kind == 0xFE:
            break
        if offset == len(data):
            raise NdefParseError("Incomplete NFC TLV length")
        size = data[offset]
        offset += 1
        if size == 0xFF:
            if offset + 2 > len(data):
                raise NdefParseError("Incomplete extended NFC TLV length")
            size = int.from_bytes(data[offset : offset + 2])
            offset += 2
        end = offset + size
        if end > len(data):
            raise NdefParseError("Incomplete NFC TLV value")
        if kind == 0x03:
            return data[offset:end]
        saw_other_tlv = True
        offset = end
    if saw_other_tlv:
        raise NdefParseError("NFC data area has no NDEF message")
    return b""


def _records(message: bytes) -> Iterator[tuple[bytes, bytes]]:
    """Yield the MIME and payload for supported record name formats."""
    offset = 0
    while offset < len(message):
        if offset + 3 > len(message):
            raise NdefParseError("Incomplete NDEF record header")
        header, type_size = message[offset : offset + 2]
        if bool(header & 0x80) != (offset == 0) or header & 0x20:
            raise NdefParseError("Invalid or chunked NDEF record")
        offset += 2
        length_size = 1 if header & 0x10 else 4
        has_id = bool(header & 0x08)
        if offset + length_size + has_id > len(message):
            raise NdefParseError("Incomplete NDEF record length")
        payload_size = int.from_bytes(message[offset : offset + length_size])
        offset += length_size
        id_size = message[offset] if has_id else 0
        offset += has_id
        payload_start = offset + type_size + id_size
        end = payload_start + payload_size
        if end > len(message) or bool(header & 0x40) != (end == len(message)):
            raise NdefParseError("Invalid NDEF record end")
        # NFC Tools on iOS writes its custom JSON record as an external type.
        if header & 0x07 in (0x02, 0x04):
            mime = message[offset : offset + type_size].split(b";", 1)[0].strip().lower()
            yield mime, message[payload_start:end]
        offset = end


def read_type2_ndef(data: bytes) -> list[tuple[bytes, bytes]] | None:
    """Return ordered MIME records, or None for a blank user data area."""
    if len(data) > MAX_NTAG_DATA_BYTES:
        raise NdefParseError("NFC data area is too large")
    message = _find_message(data)
    return list(_records(message)) if message else None
