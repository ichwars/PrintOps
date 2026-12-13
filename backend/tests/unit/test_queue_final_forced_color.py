"""Check late forced-colour evidence before the queue publishes project_file."""

import json
import time
from dataclasses import replace
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest
from sqlalchemy import select, update

from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import Printer
from backend.tests.unit.test_preheat_external_print_race import external_print  # noqa: F401

_COLORS = ("FF0000", "00FF00", "0000FF")


def _report_ams(client, rgbs):
    trays = [
        {"id": str(slot), "tray_type": "PLA", "tray_color": rgb + "FF" if rgb else ""} for slot, rgb in enumerate(rgbs)
    ]
    client._handle_ams_data({"tray_exist_bits": "7", "ams": [{"id": "0", "tray": trays}]})


@pytest.mark.parametrize(
    ("change", "color", "skip", "forced", "expected_hold"),
    [
        ("upload", "FFFFFF", False, True, True),
        ("commit", "FFFFFF", False, True, True),
        (None, "FF0000", False, True, False),
        ("upload", "FE0000", False, True, False),
        ("upload", "", False, True, False),
        ("stale", "FFFFFF", False, True, False),
        ("upload", "FFFFFF", True, True, False),
        ("upload", "FFFFFF", False, False, False),
    ],
)
async def test_a1_forced_colors_rechecked_at_publish(
    external_print, monkeypatch, tmp_path, change, color, skip, forced, expected_hold
):
    case = external_print
    case.client.model = "A1"
    fixture_path = tmp_path / "queue.3mf"
    slot_xml = "".join(
        f'<filament id="{i}" used_g="5" type="PLA" color="#{rgb}"/>' for i, rgb in enumerate(_COLORS, start=1)
    )
    with ZipFile(fixture_path, "w") as archive:
        archive.writestr(
            "Metadata/slice_info.config",
            f'<config><plate><metadata key="index" value="1"/>{slot_xml}</plate></config>',
        )
        archive.writestr("Metadata/plate_1.gcode", "G90\n")
    async with case.factory() as db:
        await db.execute(update(Printer).where(Printer.id == case.printer_id).values(model="A1"))
        item = await db.get(PrintQueueItem, case.item_id)
        item.ams_mapping = "[0, 1, 2]"
        item.filament_overrides = json.dumps(
            [
                {"slot_id": i, "type": "PLA", "color": f"#{rgb}", "force_color_match": forced}
                for i, rgb in enumerate(_COLORS, start=1)
            ]
        )
        item.use_ams = True
        item.skip_filament_check = skip
        item.preheat_override = "off"
        await db.commit()
    _report_ams(case.client, _COLORS)

    delete_upload = AsyncMock()
    monkeypatch.setattr("backend.app.services.print_scheduler.delete_file_async", delete_upload)
    monkeypatch.setattr("backend.app.services.print_scheduler.ws_manager.send_queue_item_failed", AsyncMock())
    original_upload = case.scheduler._upload_print_file

    def change_color():
        _report_ams(case.client, (color, *_COLORS[1:]))
        if change == "stale":
            feeds = case.client.state.material_feed_evidence
            feeds.ams = replace(feeds.ams, at=time.monotonic() - 61)

    async def upload(*args):
        if change in {"upload", "stale"}:
            change_color()
        return await original_upload(*args)

    case.scheduler._upload_print_file = upload
    async with case.factory() as db:
        if change == "commit":
            original_commit = db.commit

            async def commit():
                await original_commit()
                async with case.factory() as reader:
                    status = await reader.scalar(select(PrintQueueItem.status).where(PrintQueueItem.id == case.item_id))
                if status == "printing":
                    change_color()

            monkeypatch.setattr(db, "commit", commit)
        item = await db.get(PrintQueueItem, case.item_id)
        assert await case.scheduler._stored_mapping_conflict(db, case.printer_id, item, [0, 1, 2]) is None
        await case.scheduler._dispatch_with_claim(db, item)

    original_upload.assert_awaited_once()
    projects = [p["print"] for p in case.published if p.get("print", {}).get("command") == "project_file"]
    async with case.factory() as db:
        result = await db.get(PrintQueueItem, case.item_id)
        assert result.dispatching_at is None
        if expected_hold:
            assert not projects
            assert (
                result.status,
                result.manual_start,
                result.started_at,
                result.waiting_reason,
                result.color_substitutions,
            ) == ("pending", True, None, "Needs PLA #FF0000", None)
            delete_upload.assert_awaited_once()
        else:
            assert result.status == "printing" and result.started_at is not None
            assert len(projects) == 1 and projects[0]["ams_mapping"][:3] == [0, 1, 2]
            delete_upload.assert_not_awaited()
