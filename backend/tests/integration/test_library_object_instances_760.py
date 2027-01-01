"""The Slice dialog's object editor reads one plate's build items (#760).

``GET /library/files/{id}/object-instances`` answers with the build item of
every object on the plate, its ``instance_index`` in the 3MF's ``<build>`` list
and the bounds the slicer will place it at. The editor sends that index back in
``object_rotations``, so the index must be the build item's own position.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import settings
from backend.app.models.library import LibraryFile

_CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
_PRODUCTION = "http://schemas.microsoft.com/3dmanufacturing/production/2015/06"

_CUBE = [
    (0, 0, 0),
    (2, 0, 0),
    (2, 4, 0),
    (0, 4, 0),
    (0, 0, 2),
    (2, 0, 2),
    (2, 4, 2),
    (0, 4, 2),
]

_FACES = [
    (0, 2, 1),
    (0, 3, 2),
    (4, 5, 6),
    (4, 6, 7),
    (0, 1, 5),
    (0, 5, 4),
    (1, 2, 6),
    (1, 6, 5),
    (2, 3, 7),
    (2, 7, 6),
    (3, 0, 4),
    (3, 4, 7),
]


@pytest.fixture(autouse=True)
def data_root(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "base_dir", tmp_path)
    (tmp_path / "library" / "files").mkdir(parents=True, exist_ok=True)


def _model_bytes(items: list[tuple[float, float]]) -> bytes:
    vertices = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in _CUBE)
    triangles = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in _FACES)
    build = "".join(f'<item objectid="1" transform="1 0 0 0 1 0 0 0 1 {x} {y} 0"/>' for x, y in items)
    document = (
        f'<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" xmlns="{_CORE}" '
        f'xmlns:p="{_PRODUCTION}"><resources><object id="1" type="model"><mesh>'
        f"<vertices>{vertices}</vertices><triangles>{triangles}</triangles>"
        f"</mesh></object></resources><build>{build}</build></model>"
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("3D/3dmodel.model", document)
    return out.getvalue()


async def _admin_headers(client: AsyncClient) -> dict[str, str]:
    await client.post(
        "/api/v1/auth/setup",
        json={"auth_enabled": True, "admin_username": "objectadmin", "admin_password": "AdminPass1!"},
    )
    login = await client.post("/api/v1/auth/login", json={"username": "objectadmin", "password": "AdminPass1!"})
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


async def _add_project(db_session: AsyncSession, items: list[tuple[float, float]]) -> int:
    target = Path(settings.base_dir) / "library" / "files" / "plate.3mf"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(_model_bytes(items))
    library = LibraryFile(
        filename="plate.3mf",
        file_path="library/files/plate.3mf",
        file_type="3mf",
        file_size=target.stat().st_size,
    )
    db_session.add(library)
    await db_session.commit()
    return library.id


@pytest.mark.asyncio
@pytest.mark.integration
async def test_object_instances_report_each_build_item_with_its_placed_bounds(async_client, db_session):
    headers = await _admin_headers(async_client)
    file_id = await _add_project(db_session, [(10, 20), (40, 20)])

    response = await async_client.get(f"/api/v1/library/files/{file_id}/object-instances", headers=headers)
    assert response.status_code == 200, response.text
    instances = response.json()

    # The build order is the editor's identity: item 1 stays index 1 even
    # though its coordinates are larger.
    assert [instance["instance_index"] for instance in instances] == [0, 1]
    assert [instance["plate_id"] for instance in instances] == [1, 1]
    assert [(instance["min_x"], instance["min_y"]) for instance in instances] == [(10, 20), (40, 20)]
    assert [(instance["max_x"], instance["max_y"], instance["max_z"]) for instance in instances] == [
        (12, 24, 2),
        (42, 24, 2),
    ]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_object_instances_answer_400_for_a_non_3mf_file(async_client, db_session):
    headers = await _admin_headers(async_client)
    target = Path(settings.base_dir) / "library" / "files" / "plain.stl"
    target.write_bytes(b"solid plain\nendsolid plain\n")
    library = LibraryFile(
        filename="plain.stl", file_path="library/files/plain.stl", file_type="stl", file_size=target.stat().st_size
    )
    db_session.add(library)
    await db_session.commit()

    response = await async_client.get(f"/api/v1/library/files/{library.id}/object-instances", headers=headers)
    assert response.status_code == 400, response.text
    assert "3MF" in response.json()["detail"]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_object_instances_answer_404_for_a_missing_file(async_client, db_session):
    headers = await _admin_headers(async_client)
    library = LibraryFile(filename="gone.3mf", file_path="library/files/gone.3mf", file_type="3mf", file_size=10)
    db_session.add(library)
    await db_session.commit()

    response = await async_client.get(f"/api/v1/library/files/{library.id}/object-instances", headers=headers)
    assert response.status_code == 404, response.text
