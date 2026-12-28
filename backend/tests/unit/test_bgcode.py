import zlib
from struct import pack

import pytest

from backend.app.utils import bgcode
from backend.app.utils.bgcode import BgcodeError, inspect_bgcode
from backend.tests._fixtures.bgcode import bgcode_block, make_bgcode


@pytest.mark.parametrize("checksum", [True, False])
def test_bgcode_validates_a_complete_container(checksum):
    assert inspect_bgcode(make_bgcode(checksum=checksum)) == {
        "version": 1,
        "crc32": checksum,
        "block_count": 4,
    }


def test_bgcode_deflate_requires_a_complete_stream_of_the_declared_size():
    commands = b"G90\n" * 30
    compressed = zlib.compress(commands)
    valid = bgcode_block(1, compressed, compression=1, unpacked_size=len(commands))
    assert inspect_bgcode(make_bgcode(command_block=valid))["block_count"] == 4
    for data, size in (
        (compressed, len(commands) - 1),
        (compressed, len(commands) + 1),
        (compressed[:-1], len(commands)),
        (compressed + compressed, len(commands)),
    ):
        block = bgcode_block(1, data, compression=1, unpacked_size=size)
        with pytest.raises(BgcodeError, match="Deflate"):
            inspect_bgcode(make_bgcode(command_block=block))


@pytest.mark.parametrize(
    "content",
    [
        b"G90\nG1 X1\n",
        b"GCDE" + pack("<IH", 2, 1),
        make_bgcode()[:-1],
        make_bgcode()[:-1] + bytes([make_bgcode()[-1] ^ 1]),
        make_bgcode() + b"\0",
        make_bgcode(command_block=b""),
        make_bgcode(commands=b""),
        make_bgcode(command_block=bgcode_block(4, b"duplicate print metadata")),
        make_bgcode(command_block=bgcode_block(1, b"G90\n", parameters=pack("<H", 9))),
        make_bgcode(command_block=pack("<HHI", 1, 1, 2)),
    ],
)
def test_bgcode_rejects_malformed_or_unsupported_containers(content):
    with pytest.raises(BgcodeError):
        inspect_bgcode(content)


def test_bgcode_enforces_block_and_total_expansion_limits(monkeypatch):
    with pytest.raises(BgcodeError, match="size limit"):
        inspect_bgcode(make_bgcode(command_block=pack("<HHII", 1, 1, 16 * 1024 * 1024 + 1, 1)))

    commands = b"G90\n" * 40
    block = bgcode_block(1, zlib.compress(commands), compression=1, unpacked_size=len(commands))
    assert inspect_bgcode(make_bgcode(command_block=block * 2))["block_count"] == 5
    monkeypatch.setattr(bgcode, "_MAX_EXPANDED_BYTES", len(commands) * 2 - 1)
    with pytest.raises(BgcodeError, match="size limit"):
        inspect_bgcode(make_bgcode(command_block=block * 2))


@pytest.mark.parametrize("compression", [2, 3])
def test_bgcode_requires_crc32_for_opaque_compressed_commands(compression):
    # Four literal bytes in a Heatshrink stream, padded to the next byte.
    literals = "".join(f"1{byte:08b}" for byte in b"G90\n")
    encoded = int(literals + "0000", 2).to_bytes(5, "big")
    block = bgcode_block(1, encoded, compression=compression, unpacked_size=4)
    assert inspect_bgcode(make_bgcode(command_block=block))["block_count"] == 4
    block_without_crc = bgcode_block(1, encoded, compression=compression, unpacked_size=4, checksum=False)
    with pytest.raises(BgcodeError, match="compression"):
        inspect_bgcode(make_bgcode(checksum=False, command_block=block_without_crc))
