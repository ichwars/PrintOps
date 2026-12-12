from datetime import datetime, timezone

from backend.app.models.active_print_session import ActivePrintSession
from backend.app.services.bambu_mqtt import BambuMQTTClient
from backend.app.services.usage_tracker import (
    _decode_mqtt_mapping,
    _session_from_row,
    get_persisted_ams_mapping,
)


def test_captured_flat_ams_ht_mapping_does_not_change_encoded_push_mapping():
    client = BambuMQTTClient("192.0.2.1", "fixture", "fixture")
    client._handle_request_message(
        {"print": {"command": "project_file", "sequence_id": "20000", "ams_mapping": [512, 516, 4, -1]}}
    )

    assert client._usage_ams_mapping() == [128, 129, 4, -1]
    assert _decode_mqtt_mapping([512]) == [8]


async def test_old_ams_ht_mapping_is_normalized_in_both_session_read_paths(db_session, printer_factory):
    printer = await printer_factory()
    row = ActivePrintSession(
        printer_id=printer.id,
        print_name="fixture",
        started_at=datetime.now(timezone.utc),
        ams_mapping=[512, 128, -1, 254, 4, 513],
    )
    db_session.add(row)
    await db_session.commit()

    expected = [128, 128, -1, 254, 4, 513]
    assert await get_persisted_ams_mapping(db_session, printer.id) == expected
    assert _session_from_row(row).ams_mapping == expected
