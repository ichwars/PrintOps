"""Brother QL raster over raw TCP.

Media dimensions, raster framing and rotation follow Brother's raster
reference and Bambuddy #3630, #3833 and #3937 (AGPL-3.0).
"""

import asyncio
import io
import socket
import struct
from contextlib import suppress
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
from typing import Literal

from PIL import Image, ImageOps

from backend.app.core.config import settings
from backend.app.services.label_renderer import LabelData, LabelField, render_single_label_pages
from backend.app.services.pdf_render import pdf_to_pngs

DPI = 300
MAX_DIRECT_LABELS = 10
MIN_CONTINUOUS_LENGTH_MM = 20
MAX_CONTINUOUS_LENGTH_MM = 200
DEFAULT_LENGTH_MM = 40
_CONNECT_TIMEOUT = 3.0
_STATUS_TIMEOUT = 2.0
_SEND_TIMEOUT = 5.0
_PRINT_START_SECONDS = 5.0
_PRINT_CUT_SECONDS = 1.0
_PRINT_FEED_MM_PER_SECOND = 70.0
_CLOSE_TIMEOUT = 1.0

_PREAMBLE = bytes(400) + b"\x1b@"
_STATUS_REQUEST = b"\x1biS"
_STATUS_PREFIX = b"\x80\x20\x42\x34"
_LAN_RANGES = tuple(IPv4Network(value) for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
_PRINTER_LOCK = asyncio.Lock()
_PRINTER_AVAILABLE_AT = 0.0

MediaName = Literal["DK-11209", "DK-11201", "DK-22223"]


@dataclass(frozen=True)
class Media:
    model: str
    model_code: int
    width_mm: int
    length_mm: int
    raster_width: int
    raster_length: int | None
    left_margin: int

    @property
    def kind(self) -> int:
        return 0x0B if self.raster_length is not None else 0x0A

    @property
    def feed_margin(self) -> int:
        return 0 if self.raster_length is not None else 35

    def raster_size(self, length_mm: int) -> tuple[int, int]:
        if self.raster_length is not None:
            return self.raster_width, self.raster_length
        return self.raster_width, round(length_mm * DPI / 25.4) - 2 * self.feed_margin


MEDIA: dict[MediaName, Media] = {
    "DK-11209": Media("QL-600", 0x47, 62, 29, 696, 271, 12),
    "DK-11201": Media("QL-820NWB", 0x41, 29, 90, 306, 991, 6),
    "DK-22223": Media("QL-820NWB", 0x41, 50, 0, 554, None, 12),
}


@dataclass(frozen=True)
class Printer:
    address: IPv4Address
    media_name: MediaName

    @property
    def media(self) -> Media:
        return MEDIA[self.media_name]

    def ui_options(self) -> dict[str, int | str]:
        return {
            "model": self.media.model,
            "media": self.media_name,
            "width_mm": self.media.width_mm,
            "length_mm": self.media.length_mm or DEFAULT_LENGTH_MM,
            "min_length_mm": MIN_CONTINUOUS_LENGTH_MM,
            "max_length_mm": MAX_CONTINUOUS_LENGTH_MM,
            "max_labels": MAX_DIRECT_LABELS,
        }


def configured_printer() -> Printer | None:
    address = settings.printops_brother_ql_address
    media = settings.printops_brother_ql_media
    if not address or not media:
        return None
    try:
        ip = IPv4Address(address)
    except ValueError:
        return None
    if not any(ip in network for network in _LAN_RANGES):
        return None
    return Printer(ip, media)


class PrinterError(Exception):
    """Public outcome codes never include the endpoint or exception details."""

    def __init__(
        self, code: Literal["busy", "unreachable", "wrong_media", "wrong_model", "printer_error", "uncertain"]
    ):
        super().__init__(code)
        self.code = code


def _packbits(data: bytes) -> bytes:
    """Encode the TIFF PackBits runs in a single 90-byte raster line."""
    result = bytearray()
    literals = bytearray()
    index = 0
    while index < len(data):
        end = index + 1
        while end < len(data) and data[end] == data[index]:
            end += 1
        if end - index >= 3:
            if literals:
                result += bytes([len(literals) - 1]) + literals
                literals.clear()
            result += bytes([257 - (end - index), data[index]])
        else:
            literals += data[index:end]
        index = end
    if literals:
        result += bytes([len(literals) - 1]) + literals
    return bytes(result)


def _raster_page(image: Image.Image, media: Media) -> bytes:
    # Brother addresses the 720 pins right to left. A set bit prints black.
    black = image.convert("L").point([255 if level < 128 else 0 for level in range(256)])
    head = Image.new("L", (720, image.height))
    head.paste(ImageOps.mirror(black), (media.left_margin, 0))
    raster = head.convert("1", dither=Image.Dither.NONE).tobytes()

    # Kind, width, length and quality flags. Each page ends in print/feed so
    # the printer cuts it even when several labels share the TCP connection.
    page = bytearray(b"\x1biz" + bytes([0xCE, media.kind, media.width_mm, media.length_mm]))
    page += struct.pack("<I", image.height) + b"\x00\x00"
    page += b"\x1biM\x40\x1biA\x01\x1biK\x08\x1bid" + struct.pack("<H", media.feed_margin) + b"M\x02"
    for index in range(0, len(raster), 90):
        row = _packbits(raster[index : index + 90])
        page += b"g\x00" + bytes([len(row)]) + row
    return bytes(page) + b"\x1a"


def build_job(media: Media, length_mm: int, labels: list[LabelData], fields: frozenset[LabelField]) -> bytes:
    width, length = media.raster_size(length_mm)
    # Landscape artwork prints across the roll on short labels and along it
    # on long ones. Dimensions here are the printable area, excluding margins.
    landscape = (max(width, length) * 25.4 / DPI, min(width, length) * 25.4 / DPI)
    # Short cuts still need the name and QR layout. Scale its artwork to
    # the printable area without changing the printer's physical page size.
    pdf = render_single_label_pages(landscape, labels, monochrome=True, fields=fields, min_content_height_mm=24.0)
    job = bytearray(_PREAMBLE + b"\x1bia\x01")
    for png in pdf_to_pngs(pdf, DPI):
        with Image.open(io.BytesIO(png)) as image:
            raster = image.transpose(Image.Transpose.ROTATE_90) if length > width else image
            # PDFium rounds up fractional pixels, so clip to the declared raster.
            job += _raster_page(raster.crop((0, 0, width, length)), media)
    return bytes(job)


async def _read_status(reader: asyncio.StreamReader, media: Media, first_byte: bytes = b"") -> bytes:
    status = first_byte + await reader.readexactly(32 - len(first_byte))
    if status[:4] != _STATUS_PREFIX:
        raise PrinterError("printer_error")
    if status[4] != media.model_code:
        raise PrinterError("wrong_model")
    if status[8] & 0x10:
        raise PrinterError("busy")
    if status[8] or status[9] or status[18] in (0x02, 0x04):
        raise PrinterError("printer_error")
    return status


async def _check_printer(reader: asyncio.StreamReader, media: Media) -> None:
    first_byte = b""
    try:
        async with asyncio.timeout(_STATUS_TIMEOUT):
            first_byte = await reader.read(1)
            if not first_byte:
                raise PrinterError("unreachable")
            status = await _read_status(reader, media, first_byte)
            while status[18] != 0:
                if status[19] == 1:
                    raise PrinterError("busy")
                status = await _read_status(reader, media)
    except TimeoutError as exc:
        # Some raw TCP setups have no return channel. Accept only complete
        # silence; any partial reply or a missing reply after status is unsafe.
        if not first_byte:
            return
        raise PrinterError("printer_error") from exc
    if status[19] == 1:
        raise PrinterError("busy")
    # The reference uses 0x4A/0x4B in status and 0x0A/0x0B in print frames.
    # Recognize the low-byte variants observed by the upstream driver as well.
    if (status[10], status[11] & ~0x40, status[17]) != (media.width_mm, media.kind, media.length_mm):
        raise PrinterError("wrong_media")


def _confirmation_seconds(length_mm: int, count: int) -> float:
    return _PRINT_START_SECONDS + count * (length_mm / _PRINT_FEED_MM_PER_SECOND + _PRINT_CUT_SECONDS)


async def _send(printer: Printer, job: bytes, count: int, length_mm: int) -> int:
    global _PRINTER_AVAILABLE_AT

    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(str(printer.address), 9100, family=socket.AF_INET, flags=socket.AI_NUMERICHOST),
            _CONNECT_TIMEOUT,
        )
    except (TimeoutError, OSError) as exc:
        raise PrinterError("unreachable") from exc

    submitted = False
    loop = asyncio.get_running_loop()
    try:
        # Initialization clears the buffer. Send it only with the job,
        # after a non-mutating check and while this process owns the printer.
        writer.write(_STATUS_REQUEST)
        await asyncio.wait_for(writer.drain(), _SEND_TIMEOUT)
        await _check_printer(reader, printer.media)
        budget = _confirmation_seconds(length_mm, count)
        _PRINTER_AVAILABLE_AT = loop.time() + _SEND_TIMEOUT + budget
        submitted = True
        writer.write(job)
        await asyncio.wait_for(writer.drain(), _SEND_TIMEOUT)
        _PRINTER_AVAILABLE_AT = loop.time() + budget
        confirmed = 0
        try:
            async with asyncio.timeout_at(_PRINTER_AVAILABLE_AT):
                while confirmed < count:
                    report = await _read_status(reader, printer.media)
                    if report[18] == 1:
                        confirmed += 1
        except (TimeoutError, asyncio.IncompleteReadError):
            pass
        if confirmed == count:
            _PRINTER_AVAILABLE_AT = 0.0
        # The printer or bridge can send status while both ends are open.
        # A FIN after the wait lets a write-only bridge finish the transfer.
        with suppress(OSError):
            writer.write_eof()
        return confirmed
    except (TimeoutError, OSError, asyncio.IncompleteReadError) as exc:
        raise PrinterError("uncertain" if submitted else "unreachable") from exc
    finally:
        writer.close()
        try:
            await asyncio.wait_for(writer.wait_closed(), _CLOSE_TIMEOUT)
        except (TimeoutError, OSError):
            writer.transport.abort()


async def print_labels(printer: Printer, length_mm: int, labels: list[LabelData], fields: frozenset[LabelField]) -> int:
    # A reset for the next job must also wait for uncertain or unconfirmed
    # delivery to finish its time allowance.
    if _PRINTER_LOCK.locked() or asyncio.get_running_loop().time() < _PRINTER_AVAILABLE_AT:
        raise PrinterError("busy")
    async with _PRINTER_LOCK:
        job = await asyncio.to_thread(build_job, printer.media, length_mm, labels, fields)
        return await _send(printer, job, len(labels), length_mm)
