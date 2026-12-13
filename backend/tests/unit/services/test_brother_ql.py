"""Decode the printer bytes independently and simulate the TCP status stream."""

import asyncio
import struct
from ipaddress import IPv4Address

import pytest

from backend.app.services import brother_ql
from backend.app.services.label_renderer import DEFAULT_LABEL_FIELDS, LabelData


def _unpack_raster(payload: bytes) -> bytes:
    result = bytearray()
    position = 0
    while position < len(payload):
        count = payload[position]
        position += 1
        if count <= 127:
            result.extend(payload[position : position + count + 1])
            position += count + 1
        else:
            assert count != 128
            result.extend(payload[position : position + 1] * (257 - count))
            position += 1
    return bytes(result)


def check_pages(job, kind, width, length, raster_width, lines_per_page, margin, count):
    preamble = bytes(400) + b"\x1b@\x1bia\x01"
    assert job.startswith(preamble)
    position = len(preamble)
    for _ in range(count):
        assert job[position : position + 7] == b"\x1biz" + bytes([0xCE, kind, width, length])
        assert struct.unpack_from("<I", job, position + 7)[0] == lines_per_page
        assert job[position + 13 : position + 32] == (
            b"\x1biM\x40\x1biA\x01\x1biK\x08\x1bid" + struct.pack("<H", margin) + b"M\x02"
        )
        position += 32
        nonblank = 0
        left = 6 if width == 29 else 12
        for _ in range(lines_per_page):
            assert job[position : position + 2] == b"g\x00"
            size = job[position + 2]
            row = _unpack_raster(job[position + 3 : position + 3 + size])
            assert len(row) == 90
            bits = int.from_bytes(row, "big")
            assert bits >> (720 - left) == 0
            assert bits & ((1 << (720 - raster_width - left)) - 1) == 0
            nonblank += bool(bits)
            position += size + 3
        assert nonblank > 0
        assert job[position] == 0x1A
        position += 1
    assert position == len(job)


@pytest.mark.parametrize(
    ("media_name", "cut", "kind", "width", "length", "raster_width", "lines_per_page", "margin"),
    [
        ("DK-11209", 29, 0x0B, 62, 29, 696, 271, 0),
        ("DK-11201", 90, 0x0B, 29, 90, 306, 991, 0),
        ("DK-22223", 20, 0x0A, 50, 0, 554, 166, 35),
        ("DK-22223", 40, 0x0A, 50, 0, 554, 402, 35),
        ("DK-22223", 85, 0x0A, 50, 0, 554, 934, 35),
    ],
)
def test_raster_dimensions_margins_and_cuts(media_name, cut, kind, width, length, raster_width, lines_per_page, margin):
    labels = [
        LabelData(82, "Crimson", "PLA", "Test Brand", deeplink_url="https://example.test/inventory?spool=82"),
        LabelData(92, "Dark Blue", "PETG", "Label Samples", deeplink_url="https://example.test/inventory?spool=92"),
    ]
    job = brother_ql.build_job(brother_ql.MEDIA[media_name], cut, labels, DEFAULT_LABEL_FIELDS)
    check_pages(job, kind, width, length, raster_width, lines_per_page, margin, 2)


@pytest.mark.parametrize("field", ["name", "qr"])
def test_short_continuous_label_renders_project_name_and_qr(field):
    # The printable area on a 20 mm cut is under 20 mm tall. Each field
    # should produce visible raster dots on its own, even at this size.
    labels = [LabelData(1, "Project A", "", deeplink_url="https://example.test/projects/1")]
    job = brother_ql.build_job(brother_ql.MEDIA["DK-22223"], 20, labels, frozenset({field}))
    check_pages(job, 0x0A, 50, 0, 554, 166, 35, 1)


@pytest.mark.parametrize("address", ["localhost", "127.0.0.1", "169.254.169.254", "192.168.10.8:9100", "224.0.0.1", ""])
def test_config_accepts_only_an_operator_configured_lan_address(monkeypatch, address):
    monkeypatch.setattr(brother_ql.settings, "printops_brother_ql_address", address)
    monkeypatch.setattr(brother_ql.settings, "printops_brother_ql_media", "DK-11209")
    assert brother_ql.configured_printer() is None


def _status(*, kind=0, width=62, media=0x4B, length=29, model=0x47, phase=0, error=0):
    value = bytearray(32)
    value[:4] = b"\x80\x20\x42\x34"
    value[4] = model
    value[9:12] = bytes([error, width, media])
    value[17:20] = bytes([length, kind, phase])
    return bytes(value)


class _PrinterStream:
    def __init__(self, initial_status, print_status):
        self.reader = asyncio.StreamReader()
        self.writes = []
        self.initial_status = initial_status
        self.print_status = print_status
        self.closed = False

    def write(self, data):
        self.writes.append(data)
        if len(self.writes) == 1 and self.initial_status:
            for index in range(0, len(self.initial_status), 8):
                asyncio.get_running_loop().call_soon(self.reader.feed_data, self.initial_status[index : index + 8])

        elif len(self.writes) == 2:
            if self.print_status:
                self.reader.feed_data(self.print_status)
            self.reader.feed_eof()

    async def drain(self):
        return None

    def write_eof(self):
        pass

    def close(self):
        self.closed = True

    async def wait_closed(self):
        return None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("initial", "reply", "count", "confirmed", "error"),
    [
        (_status(), _status(kind=1) * 2, 2, 2, None),
        (_status(), _status(kind=1), 2, 1, None),
        (b"", b"", 2, 0, None),
        (_status(width=29, length=90), b"", 2, 0, "wrong_media"),
        (_status(media=0x0B), _status(kind=1), 1, 1, None),
        (_status(model=0x41), b"", 2, 0, "wrong_model"),
        (_status(model=0x00), b"", 2, 0, "wrong_model"),
        (_status(phase=1), b"", 2, 0, "busy"),
        (_status(kind=6, phase=1), b"", 2, 0, "busy"),
        (_status(error=16), b"", 2, 0, "printer_error"),
        (b"\x80", b"", 2, 0, "printer_error"),
    ],
)
async def test_delivery_checks_media_and_reports_only_confirmed_pages(
    monkeypatch, initial, reply, count, confirmed, error
):
    stream = _PrinterStream(initial, reply)

    async def connect(host, port, **kwargs):
        assert host == "192.168.30.8" and port == 9100
        return stream.reader, stream

    monkeypatch.setattr(brother_ql.asyncio, "open_connection", connect)
    monkeypatch.setattr(brother_ql, "_STATUS_TIMEOUT", 0.05)
    monkeypatch.setattr(brother_ql, "_PRINTER_AVAILABLE_AT", 0.0)
    printer = brother_ql.Printer(IPv4Address("192.168.30.8"), "DK-11209")
    if error is None:
        assert await brother_ql._send(printer, b"raster", count, 29) == confirmed
        assert stream.writes[1:] == [b"raster"]
    else:
        with pytest.raises(brother_ql.PrinterError, match=error):
            await brother_ql._send(printer, b"raster", count, 29)
        assert len(stream.writes) == 1
    assert stream.writes[0] == b"\x1biS"
    assert stream.closed


@pytest.mark.parametrize(("last_delay", "confirmed"), [(3.0, 10), (40.0, 9)])
async def test_long_roll_has_bounded_deadline_and_retains_partial_counts(monkeypatch, last_delay, confirmed):
    loop = asyncio.get_running_loop()
    real_time = loop.time
    offset = 0.0
    intervals = iter([3.0] * 9 + [last_delay])
    printer = brother_ql.Printer(IPv4Address("192.168.30.8"), "DK-22223")
    initial = _status(width=50, length=0, media=0x4A, model=0x41)
    printed = _status(width=50, length=0, media=0x4A, model=0x41, kind=1)
    stream = _PrinterStream(initial, printed * 10)
    read_status = brother_ql._read_status

    async def connect(*args, **kwargs):
        return stream.reader, stream

    async def delayed_status(reader, media, first_byte=b""):
        nonlocal offset
        if not first_byte:
            offset += next(intervals)
            # Let the event loop dispatch its real timeout against virtual time.
            await asyncio.sleep(0)
            await asyncio.sleep(0)
        return await read_status(reader, media, first_byte)

    monkeypatch.setattr(loop, "time", lambda: real_time() + offset)
    monkeypatch.setattr(brother_ql.asyncio, "open_connection", connect)
    monkeypatch.setattr(brother_ql, "_read_status", delayed_status)
    monkeypatch.setattr(brother_ql, "_PRINTER_AVAILABLE_AT", 0.0)
    assert await brother_ql._send(printer, b"raster", 10, 200) == confirmed
    assert stream.writes == [b"\x1biS", b"raster"]


async def test_partial_confirmation_reserves_printer_until_batch_budget_expires(monkeypatch):
    stream = _PrinterStream(_status(), _status(kind=1))
    printer = brother_ql.Printer(IPv4Address("192.168.30.8"), "DK-11209")

    async def connect(*args, **kwargs):
        return stream.reader, stream

    monkeypatch.setattr(brother_ql.asyncio, "open_connection", connect)
    monkeypatch.setattr(brother_ql, "_PRINTER_AVAILABLE_AT", 0.0)
    assert await brother_ql._send(printer, b"raster", 2, 29) == 1
    with pytest.raises(brother_ql.PrinterError, match="busy"):
        await brother_ql.print_labels(printer, 29, [LabelData(1, "Project A", "")], DEFAULT_LABEL_FIELDS)
    assert stream.writes == [b"\x1biS", b"raster"]
