"""Raw G-code enters the managed library through an explicit beta upload."""

import hashlib

import pytest
from sqlalchemy import select

from backend.app.api.routes import library
from backend.app.core.auth import create_access_token
from backend.app.core.printer_provider_migration import moonraker_identity_fields
from backend.app.models.library import LibraryFile, LibraryFolder
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import MoonrakerPrinter
from backend.app.models.printer_preview import PrinterPreview
from backend.app.models.settings import Settings
from backend.app.models.user import User
from backend.app.services import raw_gcode_upload
from backend.app.services.library_dispatch_archive import archive_raw_gcode_dispatch
from backend.app.services.printer_providers.monitor import MOONRAKER_BETA_KEY
from backend.app.utils.library_files import RawGcodeError, inspect_raw_gcode

UPLOAD = "/api/v1/library/files"
GCODE = b"\xef\xbb\xbf; printer_model = Fixture\r\n; printer_settings_id = Test profile\r\nG90\r\nG1 X1 Y2\r\n"


@pytest.mark.parametrize(
    "data", [b"", b"; no commands\n", b"G28\n\x00", b"G28\n\xff", b"G28\n<xml>", b";" + b"x" * 16384]
)
def test_raw_gcode_rejects_bad_structure(data):
    with pytest.raises(RawGcodeError):
        inspect_raw_gcode(data)


def test_raw_gcode_records_conflicting_hints_and_tool_selection():
    result = inspect_raw_gcode(
        GCODE + b"; nozzle_diameter = 0.4\n; nozzle_diameter = 0.6\n; filament_type = PLA;PETG\n"
        b"; filament used [g] = 4.25, 2.5\nT0\nACTIVATE_EXTRUDER EXTRUDER=extruder1\n"
    )
    assert result == {
        "declared": {
            "printer_model": "Fixture",
            "printer_profile": "Test profile",
            "filament_types": ["PLA", "PETG"],
            "filament_used_grams": [4.25, 2.5],
        },
        "conflicting_fields": ["nozzle_diameters_mm"],
        "observed_tools": ["T0", "extruder1"],
    }


@pytest.mark.asyncio
@pytest.mark.integration
async def test_beta_upload_requires_owner_and_flag_and_keeps_bytes(
    async_client, db_session, printer_factory, monkeypatch
):
    files = {"file": ("sample.gcode", GCODE, "application/octet-stream")}
    params = {"beta_raw_gcode": True}
    assert (await async_client.post(UPLOAD, files=files, params=params)).status_code == 403
    owner = User(username="raw-upload-admin", role="admin")
    switch = Settings(key=MOONRAKER_BETA_KEY, value="false")
    db_session.add_all([owner, switch, Settings(key="auth_enabled", value="true")])
    await db_session.commit()
    headers = {"Authorization": f"Bearer {create_access_token({'sub': owner.username})}"}
    assert (await async_client.post(UPLOAD, files=files, params=params)).status_code == 401
    assert (await async_client.post(UPLOAD, files=files, params=params, headers=headers)).status_code == 403
    switch.value = "true"
    await db_session.commit()
    assert (await async_client.post(UPLOAD, files=files, headers=headers)).status_code == 400

    external = LibraryFolder(name="External", is_external=True)
    db_session.add(external)
    await db_session.commit()
    blocked = await async_client.post(UPLOAD, files=files, params={**params, "folder_id": external.id}, headers=headers)
    assert blocked.status_code == 400
    assert await db_session.scalar(select(LibraryFile.id)) is None

    result = await async_client.post(UPLOAD, files=files, params=params, headers=headers)
    assert result.status_code == 200, result.text
    uploaded = result.json()
    assert uploaded["file_type"] == "gcode" and uploaded["file_size"] == len(GCODE)
    assert uploaded["metadata"]["raw_gcode"]["declared"]["printer_profile"] == "Test profile"
    row = await db_session.get(LibraryFile, uploaded["id"])
    assert row.created_by_id == owner.id and not row.is_external
    assert row.file_hash == hashlib.sha256(GCODE).hexdigest()
    assert library.to_absolute_path(row.file_path).read_bytes() == GCODE

    printer = await printer_factory()
    queue = await async_client.post(
        "/api/v1/queue/",
        headers=headers,
        json={
            "printer_id": printer.id,
            "library_file_id": row.id,
        },
    )
    assert queue.status_code == 400 and "compatible beta" in queue.json()["detail"]

    monkeypatch.setattr(raw_gcode_upload, "MAX_RAW_GCODE_BYTES", 8)
    too_large = await async_client.post(UPLOAD, files=files, params=params, headers=headers)
    assert too_large.status_code == 413
    assert (await db_session.scalars(select(LibraryFile.id))).all() == [row.id]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_raw_queue_keeps_an_immutable_device_binding(async_client, db_session, printer_factory):
    owner = User(username="raw-queue-admin", role="admin")
    db_session.add_all(
        [owner, Settings(key=MOONRAKER_BETA_KEY, value="true"), Settings(key="auth_enabled", value="true")]
    )
    printer = MoonrakerPrinter(**moonraker_identity_fields("Fixture"))
    db_session.add(printer)
    await db_session.flush()
    owner_id, printer_id = owner.id, printer.id
    db_session.add(
        PrinterPreview(
            printer_id=printer_id,
            name=printer.name,
            provider="moonraker",
            url="http://printer.lan:7125",
            address="192.168.10.90",
        )
    )
    other = await printer_factory()
    await db_session.commit()
    headers = {"Authorization": f"Bearer {create_access_token({'sub': 'raw-queue-admin'})}"}
    profile_response = await async_client.put(
        f"/api/v1/printer-previews/{printer_id}/gcode-profile",
        headers=headers,
        json={"name": "Test profile", "printer_model": "Fixture", "nozzle_mm": 0.4},
    )
    assert profile_response.status_code == 200, profile_response.text
    profile = profile_response.json()["raw_gcode_profile"]

    upload_response = await async_client.post(
        UPLOAD, headers=headers, files={"file": ("queued.gcode", GCODE)}, params={"beta_raw_gcode": True}
    )
    assert upload_response.status_code == 200, upload_response.text
    file_id = upload_response.json()["id"]
    payload = {
        "printer_id": printer_id,
        "library_file_id": file_id,
        "source_sha256": hashlib.sha256(GCODE).hexdigest(),
        "profile_sha256": profile["sha256"],
        "material": "pla",
        "plate_ready": True,
    }
    url = "/api/v1/queue/raw-gcode"
    invalid_cases = [
        ({"plate_ready": False}, 409),
        ({"source_sha256": "0" * 64}, 409),
        ({"profile_sha256": "0" * 64}, 409),
        ({"printer_id": other.id}, 404),
        ({"archive_id": 1}, 422),
        ({"use_ams": True}, 422),
    ]
    for patch, status in invalid_cases:
        response = await async_client.post(url, headers=headers, json={**payload, **patch})
        assert response.status_code == status, response.text

    missing = await async_client.post(url, headers=headers, json=payload)
    assert missing.json()["detail"]["fields"] == ["nozzle_diameters_mm", "filament_types"]
    staged = await async_client.post(url, headers=headers, json={**payload, "confirm_missing_metadata": True})
    assert staged.status_code == 201, staged.text
    item_id = staged.json()["id"]
    item = await db_session.get(PrintQueueItem, item_id)
    assert item.created_by_id == owner_id and item.manual_start and not item.manual_start_approved
    assert (item.printer_id, item.library_file_id) == (printer_id, file_id)
    assert item.raw_gcode_binding["source_sha256"] == payload["source_sha256"]
    assert item.raw_gcode_binding["profile_sha256"] == payload["profile_sha256"]
    assert item.raw_gcode_binding["attested_by_id"] == owner_id

    item_url = f"/api/v1/queue/{item_id}"
    shown = await async_client.get(item_url, headers=headers)
    assert shown.json()["raw_gcode_staged"] and shown.json()["printer_name"] == printer.name
    assert (await async_client.patch(item_url, headers=headers, json={"printer_id": other.id})).status_code == 409
    assert (await async_client.post(item_url + "/duplicate", headers=headers)).status_code == 409
    assert (await async_client.post(item_url + "/start", headers=headers)).status_code == 409
    preview_start = await async_client.post(
        f"/api/v1/printers/{printer_id}/beta-jobs/{item_id}/start",
        headers=headers,
        json={"plate_confirmed": True},
    )
    assert preview_start.status_code == 403
    assert preview_start.json()["detail"]["code"] == "provider_dispatch_unapproved"
    bulk = await async_client.patch(
        "/api/v1/queue/bulk", headers=headers, json={"item_ids": [item_id], "printer_id": other.id}
    )
    assert bulk.json()["updated_count"] == 0
    await db_session.refresh(item)
    assert item.status == "pending" and item.printer_id == printer_id

    archived = await archive_raw_gcode_dispatch(db_session, item, payload["source_sha256"])
    reprint = await async_client.post(
        url,
        headers=headers,
        json={
            **{name: value for name, value in payload.items() if name != "library_file_id"},
            "archive_id": archived.id,
            "confirm_missing_metadata": True,
        },
    )
    assert reprint.status_code == 201, reprint.text
    repeated = await db_session.get(PrintQueueItem, reprint.json()["id"])
    assert repeated.id != item_id and repeated.archive_id == archived.id
    assert repeated.library_file_id is None and repeated.raw_gcode_binding["source_sha256"] == archived.content_hash
