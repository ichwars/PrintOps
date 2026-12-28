"""Validate a binary G-code container for storage without interpreting printer commands."""

import zlib
from struct import Struct

from backend.app.utils.library_files import MAX_RAW_GCODE_BYTES

_FILE_HEADER = Struct("<4sIH")
_BLOCK_HEADER = Struct("<HHI")
_UINT16 = Struct("<H")
_UINT32 = Struct("<I")
_IMAGE_HEADER = Struct("<HHH")

_FILE, _GCODE, _SLICER, _PRINTER, _PRINT, _THUMBNAIL = range(6)
_NONE, _DEFLATE, _HEATSHRINK_11, _HEATSHRINK_12 = range(4)
_NEXT_BLOCK = {
    None: (_FILE, _PRINTER),
    _FILE: (_PRINTER,),
    _PRINTER: (_THUMBNAIL, _PRINT),
    _THUMBNAIL: (_THUMBNAIL, _PRINT),
    _PRINT: (_SLICER,),
    _SLICER: (_GCODE,),
    _GCODE: (_GCODE,),
}
_MAX_BLOCK_BYTES = 16 * 1024 * 1024
_MAX_EXPANDED_BYTES = 256 * 1024 * 1024
_MAX_BLOCK_COUNT = 16_384


class BgcodeError(ValueError):
    """The file is malformed or uses a format variant unsupported by the storage path."""


def _check_deflate(data: memoryview, expected_size: int) -> None:
    if not data and expected_size == 0:
        return
    decoder = zlib.decompressobj()
    try:
        decoded = decoder.decompress(data, expected_size + 1)
    except zlib.error:
        raise BgcodeError("Invalid binary G-code Deflate data.") from None
    if len(decoded) != expected_size or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
        raise BgcodeError("Binary G-code Deflate data does not match the declared size.")


def _check_parameters(data: memoryview, kind: int, compression: int, unpacked_size: int) -> None:
    if kind == _THUMBNAIL:
        image_format, width, height = _IMAGE_HEADER.unpack(data)
        if image_format not in (0, 1, 2) or not width or not height or not unpacked_size or compression != _NONE:
            raise BgcodeError("Unsupported binary G-code thumbnail.")
    elif kind == _GCODE:
        (encoding,) = _UINT16.unpack(data)
        if encoding not in (0, 1, 2) or not unpacked_size:
            raise BgcodeError("Unsupported or empty binary G-code command block.")
    elif _UINT16.unpack(data) != (0,):
        raise BgcodeError("Unsupported binary G-code metadata encoding.")


def inspect_bgcode(content: bytes) -> dict[str, int | bool]:
    """Check v1 framing, block order, bounds, and checksums for byte-preserving storage.

    Heatshrink command blocks are opaque and require CRC32. Command encodings
    and thumbnail images are neither decoded nor a printer compatibility check.
    """
    if not _FILE_HEADER.size <= len(content) <= MAX_RAW_GCODE_BYTES:
        raise BgcodeError("Binary G-code file size is outside the supported range.")
    magic, version, checksum = _FILE_HEADER.unpack_from(content)
    if magic != b"GCDE" or version != 1 or checksum not in (0, 1):
        raise BgcodeError("Unsupported binary G-code header.")

    data = memoryview(content)
    offset = _FILE_HEADER.size
    previous = None
    block_count = expanded = 0
    checksum_size = _UINT32.size if checksum else 0
    while offset < len(data):
        block_start = offset
        block_count += 1
        if block_count > _MAX_BLOCK_COUNT or len(data) - offset < _BLOCK_HEADER.size:
            raise BgcodeError("Binary G-code has too many blocks or a truncated block header.")
        kind, compression, unpacked_size = _BLOCK_HEADER.unpack_from(data, offset)
        offset += _BLOCK_HEADER.size
        if kind not in _NEXT_BLOCK[previous]:
            raise BgcodeError("Invalid binary G-code block sequence.")
        if compression not in (_NONE, _DEFLATE) and (
            compression not in (_HEATSHRINK_11, _HEATSHRINK_12) or kind != _GCODE or not checksum
        ):
            raise BgcodeError("Unsupported binary G-code block compression.")

        stored_size = unpacked_size
        if compression != _NONE:
            if len(data) - offset < _UINT32.size:
                raise BgcodeError("Truncated binary G-code block length.")
            (stored_size,) = _UINT32.unpack_from(data, offset)
            offset += _UINT32.size
        expanded += unpacked_size
        if max(stored_size, unpacked_size) > _MAX_BLOCK_BYTES or expanded > _MAX_EXPANDED_BYTES:
            raise BgcodeError("Binary G-code exceeds the block or decompression size limit.")
        if unpacked_size and not stored_size:
            raise BgcodeError("Inconsistent binary G-code block length.")

        payload_start = offset + (_IMAGE_HEADER.size if kind == _THUMBNAIL else _UINT16.size)
        payload_end = payload_start + stored_size
        if payload_end + checksum_size > len(data):
            raise BgcodeError("Truncated binary G-code block.")
        if checksum and zlib.crc32(data[block_start:payload_end]) != _UINT32.unpack_from(data, payload_end)[0]:
            raise BgcodeError("Invalid binary G-code block checksum.")
        _check_parameters(data[offset:payload_start], kind, compression, unpacked_size)
        if compression == _DEFLATE:
            _check_deflate(data[payload_start:payload_end], unpacked_size)
        previous = kind
        offset = payload_end + checksum_size

    if previous != _GCODE:
        raise BgcodeError("Binary G-code is missing required blocks.")
    return {"version": version, "crc32": bool(checksum), "block_count": block_count}
