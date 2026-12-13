"""Decode the NTAG Type 2 data area for an unmatched SpoolBuddy scan.

The OpenSpool, FilaMan System and OpenTag3D formats are the ones verified on
hardware in Bambuddy #3720 (Paul Traina, aaceca5bd).
"""

from dataclasses import dataclass

from backend.app.schemas.spool import normalize_effect_type
from backend.app.services.openspool import decode_openspool
from backend.app.services.opentag3d import OPENTAG3D_MIME_TYPE, decode_opentag3d
from backend.app.services.tag_values import TagDecodeError, json_object
from backend.app.utils.nfc_type2 import NdefParseError, read_type2_ndef


@dataclass(frozen=True)
class DecodedTag:
    tag_format: str
    data: dict | None = None


def decode_spoolbuddy_ndef(data: bytes) -> DecodedTag | None:
    try:
        records = read_type2_ndef(data)
    except NdefParseError:
        return None
    if records is None:
        return DecodedTag("blank")
    for mime, payload in records:
        try:
            if mime == OPENTAG3D_MIME_TYPE:
                tag_format, fields = "opentag3d", decode_opentag3d(payload)
            elif mime == b"application/json":
                tag_format, fields = decode_openspool(json_object(payload))
            else:
                continue
        except TagDecodeError:
            continue
        low, high = fields.get("nozzle_temp_min"), fields.get("nozzle_temp_max")
        if low is not None and high is not None and low > high:
            fields["nozzle_temp_min"], fields["nozzle_temp_max"] = high, low
        try:
            fields["effect_type"] = normalize_effect_type(fields.get("subtype"))
        except ValueError:
            pass
        return DecodedTag(tag_format, fields)
    return None
