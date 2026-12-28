"""Small synthetic binary G-code containers for parser and integration tests."""

import zlib
from struct import pack


def bgcode_block(
    kind: int,
    payload: bytes,
    *,
    parameters: bytes = b"\0\0",
    compression: int = 0,
    unpacked_size: int | None = None,
    checksum: bool = True,
) -> bytes:
    header = pack("<HHI", kind, compression, len(payload) if unpacked_size is None else unpacked_size)
    if compression:
        header += pack("<I", len(payload))
    block = header + parameters + payload
    return block + pack("<I", zlib.crc32(block)) if checksum else block


def make_bgcode(commands: bytes = b"G90\n", *, checksum: bool = True, command_block: bytes | None = None) -> bytes:
    header = pack("<4sIH", b"GCDE", 1, checksum)
    metadata = b"".join(
        bgcode_block(kind, content, checksum=checksum)
        for kind, content in (
            (3, b"printer_model = Sample\nnozzle_diameter = 0.4\n"),
            (4, b"filament_type = PLA\n"),
            (2, b"printer_settings_id = Test\n"),
        )
    )
    return (
        header + metadata + (bgcode_block(1, commands, checksum=checksum) if command_block is None else command_block)
    )
