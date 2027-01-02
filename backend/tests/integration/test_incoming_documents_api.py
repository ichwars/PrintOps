"""Import incoming e-invoices over the API and read their preserved original."""

from __future__ import annotations

import io
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image
from sqlalchemy import func, select

from backend.app.core.auth import create_access_token
from backend.app.models.group import Group
from backend.app.models.incoming_document import IncomingDocument
from backend.app.models.user import User
from backend.app.services.ocr import tesseract_available

BASE = "/api/v1/incoming-documents"
FIXTURE = Path(__file__).parents[1] / "fixtures" / "einvoice" / "expected" / "xrechnung-ubl-invoice.xml"


def _fixture_xml() -> bytes:
    return FIXTURE.read_bytes()


async def _headers(db_session, username: str, permissions: list[str]) -> dict[str, str]:
    group = Group(name=f"{username}-incoming", permissions=permissions)
    user = User(username=username, password_hash="unused", role="user")
    user.groups.append(group)
    db_session.add_all([group, user])
    await db_session.commit()
    token = create_access_token(data={"sub": username})
    return {"Authorization": f"Bearer {token}"}


def _upload(content: bytes, name: str = "rechnung.xml"):
    return {"file": (name, content, "application/xml")}


def _png() -> bytes:
    """A real picture, so the size and format checks see what a phone sends."""
    image = Image.new("RGB", (64, 64), "white")
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    image.close()
    return stream.getvalue()


async def test_import_validates_and_keeps_the_original(async_client, db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    headers = await _headers(
        db_session,
        "incoming-importer",
        ["incoming_documents:read", "incoming_documents:import"],
    )

    response = await async_client.post(f"{BASE}", files=_upload(_fixture_xml()), headers=headers)

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["document_number"] == "RE-2026-0001"
    assert body["standard"] == "xrechnung"
    assert body["validation_status"] == "valid"
    assert body["seller_name"] == "Muster & Söhne GmbH"
    assert body["payable_amount"] == "119.00"

    again = await async_client.post(f"{BASE}", files=_upload(_fixture_xml(), "kopie.xml"), headers=headers)
    assert again.status_code == 200
    assert again.json()["id"] == body["id"]
    rows = await db_session.scalar(select(func.count()).select_from(IncomingDocument))
    assert rows == 1

    listing = await async_client.get(BASE, headers=headers)
    detail = await async_client.get(f"{BASE}/{body['id']}", headers=headers)
    original = await async_client.get(f"{BASE}/{body['id']}/original", headers=headers)

    assert listing.status_code == 200
    assert [item["id"] for item in listing.json()] == [body["id"]]
    assert detail.json()["sha256"] == sha256(_fixture_xml()).hexdigest()
    assert original.status_code == 200
    assert original.content == _fixture_xml()
    assert original.headers["etag"] == f'"{body["sha256"]}"'
    assert original.headers["cache-control"] == "no-store"


async def test_an_invalid_invoice_is_refused_with_its_reason(async_client, db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    headers = await _headers(
        db_session,
        "incoming-invalid",
        ["incoming_documents:read", "incoming_documents:import"],
    )
    broken = _fixture_xml().replace(b"<cbc:BuyerReference>04011000-12345-34</cbc:BuyerReference>", b"")

    response = await async_client.post(f"{BASE}", files=_upload(broken), headers=headers)

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "INCOMING_DOCUMENT_INVALID"
    assert detail["findings"]
    assert detail["rule_versions"]
    rows = await db_session.scalar(select(func.count()).select_from(IncomingDocument))
    assert rows == 0


async def test_an_unsupported_file_is_refused(async_client, db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    headers = await _headers(
        db_session,
        "incoming-unsupported",
        ["incoming_documents:read", "incoming_documents:import"],
    )

    response = await async_client.post(f"{BASE}", files=_upload(b"PK\x03\x04zip"), headers=headers)

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INCOMING_DOCUMENT_FORMAT_UNSUPPORTED"


async def test_reading_requires_the_read_permission(async_client, db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    headers = await _headers(db_session, "incoming-outsider", ["printers:read"])

    with patch("backend.app.core.auth.is_auth_enabled", return_value=True):
        response = await async_client.get(BASE, headers=headers)

    assert response.status_code == 403


async def test_a_unicode_filename_is_downloadable(async_client, db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    headers = await _headers(
        db_session,
        "incoming-unicode",
        ["incoming_documents:read", "incoming_documents:import"],
    )
    imported = await async_client.post(f"{BASE}", files=_upload(_fixture_xml(), "Rechnung März.xml"), headers=headers)
    assert imported.status_code == 201, imported.text
    assert imported.json()["original_filename"] == "Rechnung März.xml"

    original = await async_client.get(f"{BASE}/{imported.json()['id']}/original", headers=headers)

    assert original.status_code == 200
    disposition = original.headers["content-disposition"]
    assert "filename*=UTF-8''Rechnung%20M%C3%A4rz.xml" in disposition


async def test_the_original_of_a_scan_is_the_picture_it_was(async_client, db_session, monkeypatch, tmp_path):
    """A scan hands its photograph back as a picture, not as a renamed invoice."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    headers = await _headers(
        db_session,
        "incoming-scan-original",
        ["incoming_documents:read", "incoming_documents:import"],
    )
    picture = _png()
    digest = sha256(picture).hexdigest()
    stored = tmp_path / "data" / "incoming-documents" / f"{digest}.png"
    stored.parent.mkdir(parents=True, exist_ok=True)
    stored.write_bytes(picture)
    document = IncomingDocument(
        sha256=digest,
        source_kind="scan",
        original_filename="beleg.png",
        content_type="image/png",
        byte_size=len(picture),
        storage_path=f"incoming-documents/{digest}.png",
        standard="scan",
        syntax="image",
        profile="ocr",
        validation_status="proposed",
        validation_report={"source": "scan"},
        rule_versions={},
        payload={},
        status="proposed",
    )
    db_session.add(document)
    await db_session.commit()

    original = await async_client.get(f"{BASE}/{document.id}/original", headers=headers)

    assert original.status_code == 200
    assert original.content == picture
    assert original.headers["content-type"] == "image/png"
    assert "beleg.png" in original.headers["content-disposition"]
    assert original.headers["etag"] == f'"{digest}"'


@pytest.mark.skipif(
    tesseract_available(),
    reason="This asserts the refusal an installation without Tesseract gives",
)
async def test_a_scan_without_text_recognition_is_refused_with_its_reason(
    async_client, db_session, monkeypatch, tmp_path
):
    """No Tesseract means a named refusal, nothing stored, and no stack trace."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    headers = await _headers(
        db_session,
        "incoming-scan-unavailable",
        ["incoming_documents:read", "incoming_documents:import"],
    )

    scanned = await async_client.post(
        f"{BASE}/scan",
        files={"file": ("beleg.png", _png(), "image/png")},
        headers=headers,
    )

    assert scanned.status_code == 501, scanned.text
    assert scanned.json()["detail"]["code"] == "INCOMING_SCAN_OCR_UNAVAILABLE"
    assert "not installed" in scanned.json()["detail"]["message"]
    # A refused scan leaves nothing behind, not even a half-stored record.
    scans = await db_session.scalar(
        select(func.count()).select_from(IncomingDocument).where(IncomingDocument.source_kind == "scan")
    )
    assert scans == 0
