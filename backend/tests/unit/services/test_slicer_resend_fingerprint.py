"""Fingerprint the slicer's executable content independently of ZIP metadata."""

from zipfile import ZipFile

from backend.app.services.slicer_resend import gcode_fingerprint


def test_repacked_gcode_keeps_identity(tmp_path):
    original = tmp_path / "part.gcode.3mf"
    resend = tmp_path / "renamed.gcode.3mf"
    with ZipFile(original, "w") as archive:
        archive.writestr("Metadata/plate_1.gcode", "G1 X10 E1\n")
        archive.writestr("Metadata/plate_2.gcode", "G1 X7 E2\n")
        archive.writestr("Metadata/slice_info.config", "first export")
    with ZipFile(resend, "w") as archive:
        archive.writestr("Metadata/plate_2.gcode", "G1 X7 E2\n")
        archive.writestr("Metadata/slice_info.config", "later export")
        archive.writestr("Metadata/plate_1.gcode", "G1 X10 E1\n")

    assert original.read_bytes() != resend.read_bytes()
    fingerprint = gcode_fingerprint(original)
    assert fingerprint is not None
    assert gcode_fingerprint(resend) == fingerprint


def test_different_gcode_and_no_gcode_are_separate(tmp_path):
    path = tmp_path / "part.gcode.3mf"
    with ZipFile(path, "w") as archive:
        archive.writestr("Metadata/plate_1.gcode", "G1 X10 E1\n")
    first = gcode_fingerprint(path)
    with ZipFile(path, "w") as archive:
        archive.writestr("Metadata/plate_1.gcode", "G1 X10 E2\n")
    second = gcode_fingerprint(path)
    with ZipFile(path, "w") as archive:
        archive.writestr("Metadata/slice_info.config", "no slicing data")

    assert first and second and first != second
    assert gcode_fingerprint(path) is None
