"""Generate project labels using the existing label dimensions and project read rights."""

from contextlib import closing

import pypdfium2 as pdfium
import pytest

from backend.app.core.auth import create_access_token
from backend.app.core.permissions import Permission
from backend.app.models.group import Group
from backend.app.models.project import Project
from backend.app.models.user import User
from backend.tests.integration.test_media_tokens import _admin_token

pytestmark = pytest.mark.integration
PT_PER_MM = 72 / 25.4


@pytest.mark.parametrize(
    ("template", "width", "height"),
    [
        ("box_40x30", 40, 30),
        ("box_62x29", 62, 29),
        ("ams_holder_74x33", 74, 33),
        ("ams_holder_75x55", 75, 55),
        ("avery_5160", 215.9, 279.4),
        ("avery_l7160", 210, 297),
    ],
)
async def test_project_label_pdf_observes_existing_geometry(async_client, db_session, template, width, height):
    project = Project(name="Brücke für René", notes="Private note from this project's record")
    db_session.add(project)
    await db_session.commit()

    response = await async_client.post(f"/api/v1/projects/{project.id}/label", json={"template": template})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store"
    with pdfium.PdfDocument(response.content) as document:
        assert len(document) == 1
        with closing(document[0]) as page, closing(page.get_textpage()) as text:
            assert page.get_size() == pytest.approx((width * PT_PER_MM, height * PT_PER_MM), abs=0.01)
            body = text.get_text_bounded()
            assert " ".join(body.split()) == "Brücke für René"
            assert any(obj.type == pdfium.raw.FPDF_PAGEOBJ_IMAGE for obj in page.get_objects())


async def test_small_label_wraps_project_name_without_dropping_words(async_client, db_session):
    project = Project(name="Workshop North Shed Parts")
    db_session.add(project)
    await db_session.commit()
    response = await async_client.post(f"/api/v1/projects/{project.id}/label", json={"template": "box_40x30"})
    assert response.status_code == 200
    with (
        pdfium.PdfDocument(response.content) as document,
        closing(document[0]) as page,
        closing(page.get_textpage()) as text,
    ):
        names = text.get_text_bounded().splitlines()
    assert 2 <= len(names) <= 3
    assert " ".join(names) == project.name


async def test_project_label_uses_project_read_permission(async_client, db_session):
    await _admin_token(async_client, "project_label")
    project = Project(name="Test project")
    reader = User(
        username="project_label_reader",
        groups=[Group(name="Project label reader", permissions=[Permission.PROJECTS_READ.value])],
    )
    inventory_reader = User(
        username="inventory_label_reader",
        groups=[Group(name="Inventory label reader", permissions=[Permission.INVENTORY_READ.value])],
    )
    db_session.add_all([project, reader, inventory_reader])
    await db_session.commit()
    route = f"/api/v1/projects/{project.id}/label"
    data = {"template": "box_40x30"}

    assert (await async_client.post(route, json=data)).status_code == 401
    token = create_access_token({"sub": inventory_reader.username})
    assert (await async_client.post(route, json=data, headers={"Authorization": f"Bearer {token}"})).status_code == 403
    token = create_access_token({"sub": reader.username})
    headers = {"Authorization": f"Bearer {token}"}
    assert (await async_client.post(route, json=data, headers=headers)).status_code == 200
    missing = f"/api/v1/projects/{project.id + 99}/label"
    assert (await async_client.post(missing, json=data, headers=headers)).status_code == 404
    assert (await async_client.post(route, json={"template": "unknown"}, headers=headers)).status_code == 422


@pytest.mark.parametrize("name", ["Łódź źródło", "Αθήνα Σεούλ", "София проект"])
async def test_project_label_embeds_non_winansi_letters(async_client, db_session, name):
    project = Project(name=name)
    db_session.add(project)
    await db_session.commit()
    response = await async_client.post(f"/api/v1/projects/{project.id}/label", json={"template": "box_40x30"})
    assert response.status_code == 200
    assert b"/FontFile2" in response.content
    with (
        pdfium.PdfDocument(response.content) as document,
        closing(document[0]) as page,
        closing(page.get_textpage()) as text,
    ):
        assert " ".join(text.get_text_bounded().split()) == name


async def test_unsupported_project_label_script_returns_error_before_rendering(async_client, db_session):
    project = Project(name="日本語 테스트")
    db_session.add(project)
    await db_session.commit()
    response = await async_client.post(f"/api/v1/projects/{project.id}/label", json={"template": "box_40x30"})
    assert response.status_code == 422
    assert "does not support all characters" in response.json()["detail"]
