"""A plate thumbnail shows the colour the plate was sliced in (#725).

The rendered preview was always Bambu green; a plate printed with a single
filament now gets that filament's colour, a multi-colour plate stays neutral.
"""

import io
import zipfile

import pytest

from backend.app.services import plate_thumbnail

_TRIANGLE_MODEL = (
    '<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
    '<object id="1" type="model"><mesh><vertices>'
    '<vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/><vertex x="0" y="10" z="0"/>'
    '<vertex x="0" y="0" z="10"/></vertices><triangles>'
    '<triangle v1="0" v2="1" v3="2"/><triangle v1="0" v2="1" v3="3"/>'
    '<triangle v1="0" v2="2" v3="3"/><triangle v1="1" v2="2" v3="3"/>'
    '</triangles></mesh></object></resources><build><item objectid="1"/></build></model>'
)


def _slice_info(filaments: list[tuple[int, str, float]]) -> str:
    rows = "".join(
        f'<filament id="{slot}" type="PLA" color="{colour}" used_m="{grams}" used_g="{grams}"/>'
        for slot, colour, grams in filaments
    )
    return f'<config><plate><metadata key="index" value="1"/>{rows}</plate></config>'


def _sliced(filaments: list[tuple[int, str, float]], *, preview: bytes | None = None) -> bytes:
    """A one-plate sliced 3MF, with a carried-over ``plate_1.png`` when asked."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("3D/3dmodel.model", _TRIANGLE_MODEL)
        zf.writestr("Metadata/plate_1.gcode", b"G1")
        zf.writestr("Metadata/slice_info.config", _slice_info(filaments))
        if preview is not None:
            zf.writestr("Metadata/plate_1.png", preview)
            zf.writestr("Metadata/plate_1_small.png", b"old-small")
    return buf.getvalue()


def _recording_render(monkeypatch) -> list[str]:
    calls: list[str] = []

    def render(_blob, *, colour=plate_thumbnail._BAMBU_GREEN):
        calls.append(colour)
        return f"large-{colour}".encode(), f"small-{colour}".encode()

    monkeypatch.setattr(plate_thumbnail, "_render_model_thumbnails", render)
    return calls


def _image(blob: bytes) -> bytes:
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        return zf.read("Metadata/plate_1.png")


class TestTheColourOfOneFilament:
    def test_a_missing_image_is_rendered_in_the_one_filaments_colour(self, monkeypatch):
        calls = _recording_render(monkeypatch)
        out = plate_thumbnail.inject_plate_thumbnails_if_missing(_sliced([(1, "#0056B8FF", 2.0)]))
        assert calls == ["#0056B8"]
        assert _image(out) == b"large-#0056B8"

    def test_a_multi_colour_plate_stays_green(self, monkeypatch):
        calls = _recording_render(monkeypatch)
        plate_thumbnail.inject_plate_thumbnails_if_missing(_sliced([(1, "#0056B8", 2.0), (2, "#FF0000", 1.0)]))
        assert calls == [plate_thumbnail._BAMBU_GREEN]

    def test_an_unused_filament_does_not_count(self, monkeypatch):
        calls = _recording_render(monkeypatch)
        plate_thumbnail.inject_plate_thumbnails_if_missing(_sliced([(1, "#0056B8", 2.0), (2, "#FF0000", 0.0)]))
        assert calls == ["#0056B8"]

    def test_without_slice_info_the_plate_stays_green(self, monkeypatch):
        calls = _recording_render(monkeypatch)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("3D/3dmodel.model", _TRIANGLE_MODEL)
            zf.writestr("Metadata/plate_1.gcode", b"G1")
        plate_thumbnail.inject_plate_thumbnails_if_missing(buf.getvalue())
        assert calls == [plate_thumbnail._BAMBU_GREEN]


class TestAPreviewCarriedOverFromTheSource:
    """A re-slice can keep the source's plate PNG; a colour change makes it stale (#725)."""

    OLD = b"old blue preview"

    def test_an_existing_image_is_redrawn_when_the_colour_changed(self, monkeypatch):
        calls = _recording_render(monkeypatch)
        source = _sliced([(1, "#0056B8", 2.0)], preview=self.OLD)
        out = plate_thumbnail.inject_plate_thumbnails_if_missing(
            _sliced([(1, "#C8102E", 2.0)], preview=self.OLD),
            source_bytes=source,
        )
        assert calls == ["#C8102E"]
        assert _image(out) == b"large-#C8102E"
        with zipfile.ZipFile(io.BytesIO(out)) as zf:
            names = zf.namelist()
            # Replaced, not appended as a second copy of the same member.
            assert names.count("Metadata/plate_1.png") == 1
            assert names.count("Metadata/plate_1_small.png") == 1
            assert zf.read("Metadata/plate_1_small.png") == b"small-#C8102E"

    def test_an_unchanged_colour_keeps_the_carried_over_image(self, monkeypatch):
        calls = _recording_render(monkeypatch)
        blob = _sliced([(1, "#0056B8", 2.0)], preview=self.OLD)
        out = plate_thumbnail.inject_plate_thumbnails_if_missing(
            blob,
            source_bytes=_sliced([(1, "#0056B8", 2.0)], preview=self.OLD),
        )
        assert calls == []
        assert out is blob

    def test_a_multi_colour_plate_stays_neutral(self, monkeypatch):
        calls = _recording_render(monkeypatch)
        multi = [(1, "#0056B8", 2.0), (2, "#FF0000", 1.0)]
        blob = _sliced(multi, preview=self.OLD)
        out = plate_thumbnail.inject_plate_thumbnails_if_missing(
            blob,
            source_bytes=_sliced([(1, "#0056B8", 2.0)], preview=self.OLD),
        )
        # No single colour to draw: the carried-over image is left alone.
        assert calls == []
        assert out is blob

    def test_without_source_bytes_an_existing_image_is_left_alone(self, monkeypatch):
        calls = _recording_render(monkeypatch)
        blob = _sliced([(1, "#C8102E", 2.0)], preview=self.OLD)
        assert plate_thumbnail.inject_plate_thumbnails_if_missing(blob) is blob
        assert calls == []

    def test_an_unreadable_source_keeps_the_carried_over_image(self, monkeypatch):
        calls = _recording_render(monkeypatch)
        blob = _sliced([(1, "#C8102E", 2.0)], preview=self.OLD)
        assert plate_thumbnail.inject_plate_thumbnails_if_missing(blob, source_bytes=b"not a zip") is blob
        assert calls == []


class TestPlateColourChanged:
    """The archive route skips the source preview copy when this says stale."""

    def test_a_changed_colour(self):
        assert (
            plate_thumbnail.plate_colour_changed(_sliced([(1, "#0056B8", 2.0)]), _sliced([(1, "#C8102E", 2.0)]), 1)
            is True
        )

    def test_the_same_colour(self):
        assert (
            plate_thumbnail.plate_colour_changed(_sliced([(1, "#0056B8", 2.0)]), _sliced([(1, "#0056B8", 2.0)]), 1)
            is False
        )

    def test_no_source(self):
        assert plate_thumbnail.plate_colour_changed(None, _sliced([(1, "#C8102E", 2.0)]), 1) is False

    def test_multi_colour_has_no_colour_to_compare(self):
        multi = [(1, "#0056B8", 2.0), (2, "#FF0000", 1.0)]
        assert plate_thumbnail.plate_colour_changed(_sliced(multi), _sliced([(1, "#C8102E", 2.0)]), 1) is False

    def test_reads_a_path(self, tmp_path):
        source = tmp_path / "source.3mf"
        source.write_bytes(_sliced([(1, "#0056B8", 2.0)]))
        assert plate_thumbnail.plate_colour_changed(source, _sliced([(1, "#C8102E", 2.0)]), 1) is True


def test_missing_plates_in_different_colours_get_one_green_render(monkeypatch):
    calls = _recording_render(monkeypatch)
    slice_info = (
        '<config><plate><metadata key="index" value="1"/>'
        '<filament id="1" color="#0056B8" used_m="1" used_g="1"/></plate>'
        '<plate><metadata key="index" value="2"/>'
        '<filament id="2" color="#FF0000" used_m="1" used_g="1"/></plate></config>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("3D/3dmodel.model", _TRIANGLE_MODEL)
        zf.writestr("Metadata/slice_info.config", slice_info)
        zf.writestr("Metadata/plate_1.gcode", b"G1")
        zf.writestr("Metadata/plate_2.gcode", b"G1")
    plate_thumbnail.inject_plate_thumbnails_if_missing(buf.getvalue())
    assert calls == [plate_thumbnail._BAMBU_GREEN]


class TestDarkFilament:
    def test_black_is_lifted_to_stay_visible(self):
        lifted = plate_thumbnail._visible_colour("#000000")
        assert lifted != "#000000"
        r, g, b = (int(lifted[i : i + 2], 16) for i in (1, 3, 5))
        assert r == g == b and r > 0x40

    def test_a_dark_colour_keeps_its_hue(self):
        r, g, b = (int(plate_thumbnail._visible_colour("#00002A")[i : i + 2], 16) for i in (1, 3, 5))
        assert b > r and b > g

    def test_a_light_colour_is_unchanged(self):
        assert plate_thumbnail._visible_colour("#00AE42") == "#00AE42"
        assert plate_thumbnail._visible_colour("#FFFFFF") == "#FFFFFF"


def _trimesh_available() -> bool:
    try:
        import trimesh  # noqa: F401

        return True
    except ImportError:
        return False


@pytest.mark.skipif(not _trimesh_available(), reason="trimesh not installed")
class TestTheRealRender:
    def test_uses_the_colour(self):
        from PIL import Image

        out = plate_thumbnail.inject_plate_thumbnails_if_missing(_sliced([(1, "#0056B8", 2.0)]))
        pixels = Image.open(io.BytesIO(_image(out))).convert("RGB").getdata()
        # Saturated pixels only: the dark background dominates the average.
        saturated = [p for p in pixels if max(p) - min(p) > 25]
        assert saturated
        r, g, b = (sum(c[i] for c in saturated) / len(saturated) for i in range(3))
        assert b > r and b > g

    def test_a_black_plate_still_shows_the_model(self):
        from PIL import Image

        out = plate_thumbnail.inject_plate_thumbnails_if_missing(_sliced([(1, "#000000", 2.0)]))
        pixels = list(Image.open(io.BytesIO(_image(out))).convert("RGB").getdata())
        background = (0x1A, 0x1A, 0x1A)
        assert sum(1 for p in pixels if max(abs(a - b) for a, b in zip(p, background, strict=True)) > 30) > 50
