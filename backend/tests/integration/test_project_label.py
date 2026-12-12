"""Generate project labels using the existing label dimensions and project read rights."""

from contextlib import closing
from math import ceil, floor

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
    project = Project(name="Warehouse 🚀")
    db_session.add(project)
    await db_session.commit()
    response = await async_client.post(f"/api/v1/projects/{project.id}/label", json={"template": "box_40x30"})
    assert response.status_code == 422
    assert "does not support all characters" in response.json()["detail"]


@pytest.mark.parametrize("template", ["box_40x30", "avery_l7160"])
async def test_project_label_embeds_cjk_and_hangul_for_offline_printing(async_client, db_session, template):
    project = Project(name="PLA 日本語 中文 테스트")
    db_session.add(project)
    await db_session.commit()
    response = await async_client.post(f"/api/v1/projects/{project.id}/label", json={"template": template})
    assert response.status_code == 200, response.text
    assert response.content.count(b"/FontFile2") == 3
    with (
        pdfium.PdfDocument(response.content) as document,
        closing(document[0]) as page,
        closing(page.get_textpage()) as text,
        closing(page.render(scale=203 / 72)) as bitmap,
    ):
        # Wrapping may introduce a newline inside a Chinese word.
        assert "".join(text.get_text_bounded().split()) == "".join(project.name.split())
        raster = bitmap.to_pil().convert("L")
        scale = 203 / 72
        height = page.get_height()
        sample_characters = {"日", "中", "테"}
        rendered = set()
        for index in range(text.count_chars()):
            char = chr(pdfium.raw.FPDFText_GetUnicode(text, index))
            if char in sample_characters:
                left, bottom, right, top = text.get_charbox(index)
                box = (
                    floor(left * scale),
                    floor((height - top) * scale),
                    ceil(right * scale),
                    ceil((height - bottom) * scale),
                )
                assert raster.crop(box).getextrema()[0] < 64, char
                rendered.add(char)
        assert rendered == sample_characters
        assert any(obj.type == pdfium.raw.FPDF_PAGEOBJ_IMAGE for obj in page.get_objects())


async def test_short_project_label_wraps_unspaced_cjk(async_client, db_session):
    project = Project(name="项目组件材料清单确认标签")
    db_session.add(project)
    await db_session.commit()
    response = await async_client.post(f"/api/v1/projects/{project.id}/label", json={"template": "box_40x30"})
    assert response.status_code == 200, response.text
    with (
        pdfium.PdfDocument(response.content) as document,
        closing(document[0]) as page,
        closing(page.get_textpage()) as text,
    ):
        rows = text.get_text_bounded().splitlines()
        assert 2 <= len(rows) <= 3
        assert "".join(rows) == project.name


CUSTOM_PROJECT_SHEET = {
    "page": "a4",
    "label_w_mm": 62,
    "label_h_mm": 29,
    "cols": 2,
    "rows": 2,
    "top_mm": 10,
    "left_mm": 8,
    "col_gap_mm": 4,
    "row_gap_mm": 3,
}


async def test_project_copies_continue_on_a_new_sheet_after_the_requested_slot(async_client, db_session):
    project = Project(name="Assembly")
    db_session.add(project)
    await db_session.commit()
    response = await async_client.post(
        f"/api/v1/projects/{project.id}/label",
        json={"template": "custom", "layout": CUSTOM_PROJECT_SHEET, "copies": 2, "start_position": 4},
    )
    assert response.status_code == 200, response.text
    with pdfium.PdfDocument(response.content) as document:
        assert len(document) == 2
        for index, (region_left, region_top) in enumerate(((74, 42), (8, 10))):
            with closing(document[index]) as page, closing(page.get_textpage()) as text:
                width, height = page.get_size()
                assert (width, height) == pytest.approx((210 * PT_PER_MM, 297 * PT_PER_MM), abs=0.01)
                assert text.get_text_bounded().strip() == "Assembly"
                qr_objects = [obj for obj in page.get_objects() if obj.type == pdfium.raw.FPDF_PAGEOBJ_IMAGE]
                assert len(qr_objects) == 1
                left, bottom, right, top = qr_objects[0].get_bounds()
                assert region_left * PT_PER_MM <= left < right <= (region_left + 62) * PT_PER_MM
                assert height - (region_top + 29) * PT_PER_MM <= bottom < top <= height - region_top * PT_PER_MM


async def test_project_copies_preserve_size_when_each_label_has_its_own_page(async_client, db_session):
    project = Project(name="Assembly")
    db_session.add(project)
    await db_session.commit()
    response = await async_client.post(
        f"/api/v1/projects/{project.id}/label", json={"template": "box_40x30", "copies": 2}
    )
    assert response.status_code == 200, response.text
    with pdfium.PdfDocument(response.content) as document:
        assert len(document) == 2
        for page in document:
            with closing(page), closing(page.get_textpage()) as text:
                assert page.get_size() == pytest.approx((40 * PT_PER_MM, 30 * PT_PER_MM), abs=0.01)
                assert text.get_text_bounded().strip() == "Assembly"


@pytest.mark.parametrize(
    "body",
    [
        {"template": "custom"},
        {"template": "custom", "layout": {**CUSTOM_PROJECT_SHEET, "left_mm": 100}},
        {"template": "custom", "layout": CUSTOM_PROJECT_SHEET, "start_position": 5},
        {"template": "box_40x30", "layout": CUSTOM_PROJECT_SHEET},
        {"template": "box_40x30", "start_position": 2},
        {"template": "box_40x30", "copies": 0},
        {"template": "box_40x30", "copies": 501},
        {"template": "box_40x30", "copies": True},
    ],
)
async def test_project_label_rejects_invalid_sheet_and_copies(async_client, db_session, body):
    project = Project(name="Assembly")
    db_session.add(project)
    await db_session.commit()
    response = await async_client.post(f"/api/v1/projects/{project.id}/label", json=body)
    assert response.status_code == 422, response.text
