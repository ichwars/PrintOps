import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from backend.app.schemas.spoolbuddy import TagScannedRequest
from backend.app.services.opentag3d import encode_opentag3d
from backend.app.services.spoolbuddy_ndef import decode_spoolbuddy_ndef
from backend.app.utils.nfc_type2 import MAX_NTAG_DATA_BYTES
from backend.tests._fixtures.spoolbuddy_ndef import (
    REAL_FILAMAN_SYSTEM_NFC_TOOLS,
    REAL_OPENSPOOL_NFC_TOOLS,
    REAL_OPENTAG3D_V2_BAMBUDDY,
)


@pytest.mark.parametrize(
    ("raw", "tag_format", "fields"),
    [
        (
            REAL_OPENSPOOL_NFC_TOOLS,
            "openspool",
            {"material": "PLA", "rgba": "FFAABBFF", "brand": "Generic", "nozzle_temp_min": 220, "nozzle_temp_max": 240},
        ),
        (
            REAL_FILAMAN_SYSTEM_NFC_TOOLS,
            "filaman_system",
            {"material": "PLA", "rgba": "1A1A1AFF", "nozzle_temp_min": 190, "nozzle_temp_max": 230},
        ),
        (
            REAL_OPENTAG3D_V2_BAMBUDDY,
            "opentag3d",
            {"material": "PETG", "subtype": "Matte", "brand": "Sunlu", "rgba": "3F4141FF", "core_weight": 250},
        ),
    ],
)
def test_decode_hardware_capture(raw, tag_format, fields):
    decoded = decode_spoolbuddy_ndef(raw)
    assert decoded is not None and decoded.tag_format == tag_format
    assert decoded.data is not None
    assert {key: decoded.data[key] for key in fields} == fields
    assert "spool_id" not in decoded.data


def test_read_legacy_opentag3d_from_printops_encoder():
    spool = SimpleNamespace(
        material="PETG-CF",
        subtype="Matte",
        brand="Maker",
        color_name="Red",
        rgba="FF0000FF",
        label_weight=650,
        nozzle_temp_min=215,
    )
    raw = b"\xe1\x10\x3e\x00" + encode_opentag3d(spool)
    decoded = decode_spoolbuddy_ndef(raw)
    assert decoded is not None and decoded.data is not None
    assert decoded.data["material"] == "PETG-"  # Stored in the 5-byte v1 material field.
    assert decoded.data["label_weight"] == 650
    assert decoded.data["nozzle_temp_min"] == 215
    assert decoded.data["nozzle_temp_max"] is None


@pytest.mark.parametrize("raw", [b"\x00\x00\xfe", b"\x03\x00\xfe", b"\x00" * MAX_NTAG_DATA_BYTES])
def test_blank_user_data(raw):
    decoded = decode_spoolbuddy_ndef(raw)
    assert decoded is not None and decoded.tag_format == "blank" and decoded.data is None


@pytest.mark.parametrize(
    "raw",
    [
        REAL_OPENSPOOL_NFC_TOOLS[:-2],
        REAL_OPENSPOOL_NFC_TOOLS[:2] + b"\x94" + REAL_OPENSPOOL_NFC_TOOLS[3:],  # No message end.
        b"\x03\xff\x00",
        b"\x00" * (MAX_NTAG_DATA_BYTES + 1),
        b"\x01\x04\x00\x00",
    ],
)
def test_malformed_areas_have_no_preview(raw):
    assert decode_spoolbuddy_ndef(raw) is None


def test_json_fields_are_normalized_and_unsupported_json_is_ignored():
    def area(doc):
        payload = json.dumps(doc).encode()
        record = bytes([0xD2, 16, len(payload)]) + b"application/json" + payload
        return bytes([3, len(record)]) + record + b"\xfe"

    raw = area(
        {
            "protocol": "openspool",
            "type": "PA6-CF Long Material",
            "brand": "Red\nCo",
            "color_hex": "#ABCDEF",
            "min_temp": 290,
            "max_temp": 270,
        }
    )
    decoded = decode_spoolbuddy_ndef(raw)
    assert decoded and decoded.data
    assert decoded.data["material"] == "PA6-CF Long Material"
    assert decoded.data["brand"] == "RedCo"
    assert decoded.data["rgba"] == "ABCDEFFF"
    assert (decoded.data["nozzle_temp_min"], decoded.data["nozzle_temp_max"]) == (270, 290)
    assert decode_spoolbuddy_ndef(area({"sm_id": "42", "b": "Linked"})) is None


@pytest.mark.parametrize("raw", ["a", "a b", "aaff\n", "zz", 42, "00" * (MAX_NTAG_DATA_BYTES + 1)])
def test_scan_schema_rejects_invalid_hex(raw):
    with pytest.raises(ValidationError):
        TagScannedRequest(device_id="fixture", tag_uid="11223344", ndef_hex=raw)
