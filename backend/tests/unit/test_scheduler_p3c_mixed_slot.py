"""Dispatch a synthetic cube's Bambu Studio 02.09.02.65 P3C slice metadata."""

import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import Printer
from backend.app.services.bambu_mqtt import BambuMQTTClient
from backend.app.services.bambu_state import PrinterState
from backend.app.services.filament_requirements import extract_filament_requirements
from backend.app.services.queue_mixed_filament import pad_p3c_mixed_ams_mapping
from backend.tests.unit.test_scheduler_cancel_race import _dispatch, queue_factory  # noqa: F401

# Metadata/slice_info.config from the Studio-generated 10 mm cube at 40:60.
# The full export's SHA-256 was f28f937eb0c7799f78c262e68e148489edd1397bca39c2747094d64f835b0949.
FIXTURE = Path(__file__).parents[1] / "_fixtures" / "p3c_mixed_slot_slice_info.xml"


def _write_archive(path, case):
    slice_info = FIXTURE.read_bytes()
    if case not in {"native", "corrupt", "missing", "missing_ams"}:
        root = ET.fromstring(slice_info)
        plate = root.find("plate")
        slot_count = plate.find("metadata[@key='filament_maps']")
        mix = plate.find("mixed_filament")
        if case in {"other_plate", "duplicate_plate"}:
            another_plate = ET.fromstring(ET.tostring(plate))
            if case == "other_plate":
                another_plate.find("metadata[@key='index']").set("value", "2")
                another_plate.remove(another_plate.find("mixed_filament"))
            root.append(another_plate)
        elif case == "missing_count":
            plate.remove(slot_count)
        elif case == "physical_gap":
            slot_count.set("value", "1 1 1 1")
            mix.set("id", "4")
        elif case == "overlap":
            mix.set("id", "2")
        elif case == "unknown_component":
            mix.set("components", "1,3")
        elif case == "second_virtual":
            slot_count.set("value", "1 1 1 1")
            ET.SubElement(plate, "mixed_filament", id="4", type="PLA", components="1,2")
        else:
            raise AssertionError(case)
        slice_info = ET.tostring(root)

    with ZipFile(path, "w") as archive:
        # Keep the native slice metadata and minimal stand-ins for plate files.
        archive.writestr("Metadata/plate_1.gcode", "; scheduler fixture\n")
        if case == "other_plate":
            archive.writestr("Metadata/plate_2.gcode", "; scheduler fixture\n")
        if case != "missing":
            archive.writestr("Metadata/slice_info.config", b"<config" if case == "corrupt" else slice_info)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case,plate_id,model,use_ams,mapping,expected",
    [
        ("native", None, "P3C", True, [8, 3], [8, 3, -1]),
        ("native", 1, "N11", True, [8, 3], [8, 3, -1]),
        ("other_plate", 1, "P3C", True, [8, 3], [8, 3, -1]),
        ("other_plate", 2, "P3C", True, [8, 3], [8, 3]),
        ("missing_ams", 1, "P3C", True, [8, 3], [8, 3]),
        ("native", 1, "H3C", True, [8, 3], [8, 3]),
        ("native", 1, "P3C", False, [8, 3], [8, 3]),
        ("native", 1, "P3C", True, [8, 3, -1], [8, 3, -1]),
        ("native", 1, "P3C", True, [8, 3, 5], [8, 3, 5]),
        ("native", 1, "P3C", True, [255, 254], [255, 254]),
        ("native", 1, "P3C", True, [8], [8]),
        ("native", 1, "P3C", True, None, None),
        ("native", 1, "P3C", True, [], []),
        ("missing_count", 1, "P3C", True, [8, 3], [8, 3]),
        ("physical_gap", 1, "P3C", True, [8, 3], [8, 3]),
        ("overlap", 1, "P3C", True, [8, 3], [8, 3]),
        ("unknown_component", 1, "P3C", True, [8, 3], [8, 3]),
        ("duplicate_plate", 1, "P3C", True, [8, 3], [8, 3]),
        ("missing", 1, "P3C", True, [8, 3], [8, 3]),
        ("corrupt", 1, "P3C", True, [8, 3], [8, 3]),
        ("second_virtual", 1, "P3C", True, [8, 3, -1], [8, 3, -1, -1]),
    ],
)
async def test_mixed_slot_changes_only_the_wire_mapping(
    queue_factory, case, plate_id, model, use_ams, mapping, expected
):
    ctx = await queue_factory()
    _write_archive(ctx.archive_path, case)
    if case == "native":
        required = extract_filament_requirements(ctx.archive_path, plate_id=1)
        assert [(part["slot_id"], part["type"], part["used_grams"]) for part in required] == [
            (1, "PLA", 2.4),
            (2, "PLA", 3.4),
        ]

    stored = json.dumps(mapping)
    async with ctx.session_maker() as db:
        item = await db.get(PrintQueueItem, ctx.queue_item_id)
        item.ams_mapping, item.plate_id, item.use_ams = stored, plate_id, use_ams
        printer = await db.get(Printer, ctx.printer_id)
        printer.model = model
        await db.commit()

    mqtt = BambuMQTTClient("127.0.0.1", "SYNTHETIC-P3C", "test", model=model)
    mqtt._client = MagicMock()
    mqtt.state.connected = True
    if case != "missing_ams":
        mqtt.state.raw_data["ams"] = [
            {"id": "0", "tray": [{"id": "3", "tray_type": "PLA"}]},
            {"id": "2", "tray": [{"id": "0", "tray_type": "PLA"}]},
        ]
    ctx.start_print.side_effect = lambda _printer_id, filename, **opts: mqtt.start_print(filename, **opts)
    await _dispatch(ctx, printer_status=mqtt.state)
    ctx.start_print.assert_called_once()
    assert ctx.start_print.call_args.kwargs["ams_mapping"] == expected
    mqtt._client.publish.assert_called_once()
    command = json.loads(mqtt._client.publish.call_args.args[1])["print"]
    if expected is None:
        assert "ams_mapping" not in command
        assert "ams_mapping2" not in command
    else:
        assert command["ams_mapping"] == [-1 if entry in {254, 255} else entry for entry in expected]
        assert len(command["ams_mapping2"]) == len(expected)
        for index, entry in enumerate(expected):
            if entry == -1:
                assert command["ams_mapping2"][index] == {"ams_id": 255, "slot_id": 255}
            elif entry not in {254, 255}:
                assert command["ams_mapping2"][index] == {"ams_id": entry // 4, "slot_id": entry % 4}
    assert command["param"] == f"Metadata/plate_{plate_id or 1}.gcode"

    async with ctx.session_maker() as db:
        assert (await db.get(PrintQueueItem, ctx.queue_item_id)).ams_mapping == stored


@pytest.mark.parametrize(
    "status",
    [
        None,
        PrinterState(connected=True),
        PrinterState(connected=True, raw_data={"ams": []}),
        PrinterState(connected=True, raw_data={"ams": {"ams": [{"id": "0"}]}}),
        PrinterState(connected=True, raw_data={"ams": [{}]}),
        PrinterState(connected=True, raw_data={"ams": [{"id": "0"}, None]}),
        PrinterState(connected=True, raw_data={"ams": [{"id": "255"}]}),
        PrinterState(connected=False, raw_data={"ams": [{"id": "0"}]}),
    ],
)
def test_missing_or_ambiguous_ams_report_keeps_wire_mapping(tmp_path, status):
    path = tmp_path / "p3c.3mf"
    _write_archive(path, "native")
    mapping = [8, 3]
    assert pad_p3c_mixed_ams_mapping(mapping, path, 1, "P3C", True, status) is mapping


def _write_rack_archive(path, case="native"):
    from itertools import cycle, islice

    physical_colors = ["#FFFFFF", "#0090DA", "#E24585", "#FCE300", "#000000"]
    mix_components = list(islice(cycle(("2,3", "3,4", "4,2", "1,5", "2,5")), 26))
    root = ET.Element("config")
    plate = ET.SubElement(root, "plate")
    ET.SubElement(plate, "metadata", key="index", value="1")
    ET.SubElement(plate, "metadata", key="filament_maps", value=" ".join(["1"] * 31))
    for slot, color in enumerate(physical_colors, start=1):
        ET.SubElement(plate, "filament", id=str(slot), type="PLA", color=color, used_g="2.1")
    for slot in (6, 9, 31):
        ET.SubElement(plate, "mixed_filament", id=str(slot), type="PLA", components=mix_components[slot - 6])

    project = {
        "filament_colour": [*physical_colors, *(["#6F517D"] * 26)],
        "filament_is_mixed": ["0"] * 5 + ["1"] * 26,
        "filament_mixed_components": [""] * 5 + mix_components,
    }
    if case == "physical_suffix":
        project["filament_is_mixed"][26] = "0"
    if case == "mismatched_recipe":
        project["filament_mixed_components"][5] = "1,2"

    with ZipFile(path, "w") as archive:
        archive.writestr("Metadata/plate_1.gcode", "; scheduler fixture\n")
        archive.writestr("Metadata/slice_info.config", ET.tostring(root))
        if case != "missing_config":
            config = json.dumps(project)
            if case == "duplicate_config":
                config = '{"filament_is_mixed": [],' + config[1:]
            archive.writestr("Metadata/project_settings.config", config)


def _report_rack(mqtt, *, bad_report=None, extra_units=False):
    # #3737 reports AMS 3P unit 33, plus AMS 2 Pro unit 0 and AMS-HT unit
    # 128 with mask 4011. Material observations only confirm five rack trays.
    filled = range(4 if bad_report == "empty" else 5)
    unit = {
        "id": "33",
        "info": "140001007" if bad_report != "type" else "140001006",
        "tray": [
            {"id": str(slot), "state": 283 if slot in filled else 27, "tray_type": "PLA" if slot in filled else ""}
            for slot in range(7)
        ],
    }
    if bad_report == "partial":
        unit["tray"].pop()
    if bad_report == "missing_type":
        unit.pop("info")
    report = {"ams": [unit]}
    if extra_units:
        report["ams"].extend(
            [
                {"id": "0", "info": "10001003", "tray": [{"id": "0", "tray_type": "PETG"}]},
                {"id": "128", "info": "10001004", "tray": [{"id": "0", "tray_type": "ASA"}]},
            ]
        )
        report["ams_exist_bits"] = "4011"
        report["tray_exist_bits"] = "fe000010001"
    if bad_report == "mask":
        report["tray_exist_bits"] = f"{sum(1 << (37 + slot) for slot in range(4)):x}"
    if bad_report == "missing_rack_presence":
        report["ams_exist_bits"] = "11"
    if bad_report == "duplicate":
        report["ams"].append({"id": "033", "info": "140001007"})
    if bad_report == "unknown_unit":
        report["ams"].append({"id": "9"})
    if bad_report == "other_rack":
        report["ams"].append({"id": "32", "info": "140001006"})
    if bad_report == "wrong_ht_type":
        report["ams"].append({"id": "129", "info": "10001003"})
    mqtt._process_message({"print": {"command": "push_status", "ams": report}})


@pytest.mark.asyncio
@pytest.mark.parametrize("extra_units", [False, True])
async def test_mixed_ams_3p_dispatch_matches_the_native_p3c_mapping_shape(queue_factory, extra_units):
    ctx = await queue_factory()
    _write_rack_archive(ctx.archive_path)
    mapping = [37, 38, 39, 40, 41]
    stored = json.dumps(mapping)
    async with ctx.session_maker() as db:
        item = await db.get(PrintQueueItem, ctx.queue_item_id)
        item.ams_mapping, item.plate_id, item.use_ams = stored, 1, True
        printer = await db.get(Printer, ctx.printer_id)
        printer.model = "N11"
        await db.commit()

    mqtt = BambuMQTTClient("127.0.0.1", "SYNTHETIC-P3C", "test", model="N11")
    mqtt._client = MagicMock()
    mqtt.state.connected = True
    _report_rack(mqtt, extra_units=extra_units)
    ctx.start_print.side_effect = lambda _printer_id, filename, **opts: mqtt.start_print(filename, **opts)
    await _dispatch(ctx, printer_status=mqtt.state)

    command = json.loads(mqtt._client.publish.call_args.args[1])["print"]
    assert command["use_ams"]
    assert command["ams_mapping"] == [*mapping, *([-1] * 26)]
    assert command["ams_mapping2"] == [
        *({"ams_id": 33, "slot_id": slot} for slot in range(5)),
        *([{"ams_id": 255, "slot_id": 255}] * 26),
    ]
    assert "nozzle_mapping" not in command
    assert command["param"] == "Metadata/plate_1.gcode"
    required = extract_filament_requirements(ctx.archive_path, plate_id=1)
    assert [part["slot_id"] for part in required] == [1, 2, 3, 4, 5]
    async with ctx.session_maker() as db:
        assert (await db.get(PrintQueueItem, ctx.queue_item_id)).ams_mapping == stored


@pytest.mark.parametrize(
    "case,model,bad_report,mapping",
    [
        ("missing_config", "P3C", None, [37, 38, 39, 40, 41]),
        ("duplicate_config", "P3C", None, [37, 38, 39, 40, 41]),
        ("physical_suffix", "P3C", None, [37, 38, 39, 40, 41]),
        ("mismatched_recipe", "P3C", None, [37, 38, 39, 40, 41]),
        ("native", "H3C", None, [37, 38, 39, 40, 41]),
        ("native", "P3C", "stale", [37, 38, 39, 40, 41]),
        ("native", "P3C", "partial", [37, 38, 39, 40, 41]),
        ("native", "P3C", "empty", [37, 38, 39, 40, 41]),
        ("native", "P3C", "mask", [37, 38, 39, 40, 41]),
        ("native", "P3C", "type", [37, 38, 39, 40, 41]),
        ("native", "P3C", "missing_type", [37, 38, 39, 40, 41]),
        ("native", "P3C", "missing_rack_presence", [37, 38, 39, 40, 41]),
        ("native", "P3C", "duplicate", [37, 38, 39, 40, 41]),
        ("native", "P3C", "unknown_unit", [37, 38, 39, 40, 41]),
        ("native", "P3C", "other_rack", [37, 38, 39, 40, 41]),
        ("native", "P3C", "wrong_ht_type", [37, 38, 39, 40, 41]),
        ("native", "P3C", None, [37, 38, 39, 40, 0]),
        ("native", "P3C", None, [37, 38, 39, 40, 128]),
        ("native", "P3C", None, [37, 38, 39, 40, 44]),
        ("native", "P3C", None, [37, 38, 39, 40, 249]),
        ("native", "P3C", None, [37, 38, 39, 40, 40]),
        ("native", "P3C", None, [37, 38, 39, 40, 41, 43]),
    ],
)
def test_mixed_ams_3p_keeps_existing_mapping_without_matching_evidence(tmp_path, case, model, bad_report, mapping):
    path = tmp_path / "p3c.3mf"
    _write_rack_archive(path, case)
    mqtt = BambuMQTTClient("127.0.0.1", "SYNTHETIC-P3C", "test", model=model)
    mqtt.state.connected = True
    _report_rack(mqtt, bad_report=bad_report, extra_units=True)
    if bad_report == "stale":
        mqtt.state.connection_generation += 1
    assert pad_p3c_mixed_ams_mapping(mapping, path, 1, model, True, mqtt.state) is mapping


def _push_ams_delta(mqtt, frame):
    mqtt._process_message({"print": {"command": "push_status", "ams": frame}})


def test_other_ams_deltas_do_not_refresh_3p_evidence(tmp_path):
    path = tmp_path / "p3c.3mf"
    _write_rack_archive(path)
    mapping = [37, 38, 39, 40, 41]
    mqtt = BambuMQTTClient("127.0.0.1", "SYNTHETIC-P3C", "test", model="N11")
    mqtt.state.connected = True
    _report_rack(mqtt, extra_units=True)
    evidence = mqtt.state.material_feed_evidence
    full = evidence.ams3p
    delta = {"ams": [{"id": "0", "humidity": "3"}], "ams_exist_bits": "4011"}
    _push_ams_delta(mqtt, delta)
    assert evidence.ams3p is full
    assert pad_p3c_mixed_ams_mapping(mapping, path, 1, "N11", True, mqtt.state) == [*mapping, *([-1] * 26)]

    evidence.ams3p = replace(full, at=full.at - 61)
    _push_ams_delta(mqtt, delta)
    assert pad_p3c_mixed_ams_mapping(mapping, path, 1, "N11", True, mqtt.state) is mapping

    _report_rack(mqtt, extra_units=True)
    mqtt.state.connection_generation += 1
    _push_ams_delta(mqtt, delta)
    assert pad_p3c_mixed_ams_mapping(mapping, path, 1, "N11", True, mqtt.state) is mapping


def test_a_tray_mask_can_only_narrow_the_previous_3p_report(tmp_path):
    path = tmp_path / "p3c.3mf"
    _write_rack_archive(path)
    mapping = [37, 38, 39, 40, 41]
    mqtt = BambuMQTTClient("127.0.0.1", "SYNTHETIC-P3C", "test", model="N11")
    mqtt.state.connected = True
    _report_rack(mqtt, extra_units=True)
    evidence = mqtt.state.material_feed_evidence
    full = evidence.ams3p
    generation = mqtt.state.connection_generation

    _push_ams_delta(mqtt, {"ams": [{"id": "128", "temp": "22.0"}], "tray_exist_bits": "1e000010001"})
    assert evidence.ams3p.at == full.at
    assert evidence.ams3p.get(generation, 33, 3) == "PLA"
    assert evidence.ams3p.get(generation, 33, 4) is None
    assert pad_p3c_mixed_ams_mapping(mapping, path, 1, "N11", True, mqtt.state) is mapping

    _push_ams_delta(mqtt, {"tray_exist_bits": "fe000010001"})
    assert evidence.ams3p.get(generation, 33, 4) is None
    assert evidence.ams3p.at == full.at

    _report_rack(mqtt, extra_units=True)
    assert evidence.ams3p.get(generation, 33, 4) == "PLA"


@pytest.mark.parametrize(
    "delta",
    [
        {"ams_exist_bits": "11"},
        {"ams_exist_bits": "6011"},
        {"ams_exist_bits": "invalid"},
        {"tray_exist_bits": "-1"},
        {"tray_exist_bits": "invalid"},
        {"ams": []},
        {"ams": [{"id": "33", "info": "140001007", "tray": [{"id": "4", "tray_type": ""}]}]},
        {"ams": [{"id": "128"}, {"id": 128}]},
        {"ams": [{"id": "12"}]},
    ],
)
def test_ambiguous_or_contradictory_deltas_invalidate_3p_evidence(delta):
    mqtt = BambuMQTTClient("127.0.0.1", "SYNTHETIC-P3C", "test", model="N11")
    _report_rack(mqtt, extra_units=True)
    evidence = mqtt.state.material_feed_evidence
    generation = mqtt.state.connection_generation
    assert evidence.ams3p.get(generation, 33, 0) == "PLA"

    evidence.observe_ams(delta, generation)
    assert evidence.ams3p.get(generation, 33, 0) is None
    evidence.observe_ams({"ams_exist_bits": "4011", "tray_exist_bits": "fe000010001"}, generation)
    assert evidence.ams3p.get(generation, 33, 0) is None
