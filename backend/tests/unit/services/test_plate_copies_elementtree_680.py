"""A plate written by an ElementTree round trip is still a plate (#680).

Two paths rewrite ``Metadata/model_settings.config`` with ElementTree: the
support-interface expansion and the merge of several plates into one file. Both
write ``<metadata ... value="1" />`` with a space before the closing slash, where
Bambu Studio writes ``value="1"/>``. Reading only the second form made a plate
that had been through either look empty, so a copies slice on such a file failed
with "Nothing to copy".
"""

from __future__ import annotations

import io
import re
import zipfile

import pytest

from backend.app.services.plate_copies import PlateCopiesError, repeat_plate
from backend.tests._fixtures.project_3mf import make_project_3mf

MODEL = "3D/3dmodel.model"
SETTINGS = "Metadata/model_settings.config"


def _files(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {name: z.read(name) for name in z.namelist()}


def _rezip(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in files.items():
            z.writestr(name, content)
    return out.getvalue()


def _element_tree_form(data: bytes) -> bytes:
    """The same file with every self-closing tag spaced the way ElementTree writes it."""
    files = _files(data)
    settings = files[SETTINGS].decode()
    files[SETTINGS] = re.sub(r'(")/>', r"\1 />", settings).encode()
    return _rezip(files)


def _instances(data: bytes) -> dict[str, list[tuple[int, int]]]:
    settings = _files(data)[SETTINGS].decode()
    out: dict[str, list[tuple[int, int]]] = {}
    for plate in re.findall(r"<plate>.*?</plate>", settings, re.S):
        pid = re.search(r'key="plater_id" value="(\d+)"', plate).group(1)
        out[pid] = [
            (int(obj), int(index))
            for obj, index in re.findall(
                r'key="object_id" value="(\d+)"\s*/>\s*<metadata key="instance_id" value="(\d+)"', plate
            )
        ]
    return out


def _two_plates() -> bytes:
    return make_project_3mf(
        [
            {"id": 2, "name": "Body.stl", "items": [(120, 120)]},
            {"id": 4, "name": "Eye.stl", "items": [(400, 100), (420, 100)]},
            {"id": 6, "name": "Hat.stl", "items": [(440, 100)]},
        ],
        [[(2, 0)], [(4, 0), (4, 1), (6, 0)]],
    )


def test_a_spaced_instance_tag_still_names_its_plate():
    source = _element_tree_form(_two_plates())
    assert 'value="1" />' in _files(source)[SETTINGS].decode()

    result = repeat_plate(source, 2, 2)

    # Plate 2 held three items and now holds six: one more of each.
    assert _instances(result)["2"] == [(4, 0), (4, 1), (6, 0), (4, 2), (4, 3), (6, 1)]
    # Plate 1 is untouched.
    assert _instances(result)["1"] == [(2, 0)]


def test_a_spaced_tag_does_not_hide_an_empty_plate():
    source = _element_tree_form(make_project_3mf([{"id": 2, "name": "Body.stl", "items": [(10, 10)]}], [[]]))

    with pytest.raises(PlateCopiesError, match="plate 1 is empty"):
        repeat_plate(source, 1, 2)
