"""Import incoming e-invoices over the API and read their preserved original."""

from __future__ import annotations

import io
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from sqlalchemy import func, select

from backend.app.core.auth import create_access_token
from backend.app.models.group import Group
from backend.app.models.incoming_document import IncomingDocument
from backend.app.models.user import User
from backend.app.services.ocr import ScannedField, ScanProposal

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


def _proposal() -> ScanProposal:
    """What recognition would have read, without running Tesseract here."""

    def field(key: str, value: str | None, confidence: float) -> ScannedField:
        return ScannedField(
            key=key,
            value=value,
            raw=value,
            confidence=confidence,
            evidence=() if value is None else (f"{key}: {value}",),
        )

    return ScanProposal(
        supplier=field("supplier", "muster & söhne gmbh", 0.72),
        date=field("date", "2026-06-05", 0.99),
        amount=field("amount", "1234.56", 0.98),
        invoice_number=field("invoice_number", "RE-2026-0001", 0.95),
        language="deu+eng",
        text_excerpt=("Muster & Söhne GmbH",),
    )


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


async def test_a_scan_keeps_its_picture_and_hands_it_back_as_a_picture(async_client, db_session, monkeypatch, tmp_path):
    """The original of a scan is the photograph, not a renamed invoice XML."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    headers = await _headers(
        db_session,
        "incoming-scan-original",
        ["incoming_documents:read", "incoming_documents:import"],
    )
    picture = _png()

    with patch("backend.app.services.incoming_scan.read_proposal", lambda _content: _proposal()):
        scanned = await async_client.post(
            f"{BASE}/scan",
            files={"file": ("beleg.png", picture, "image/png")},
            headers=headers,
        )
    assert scanned.status_code == 201, scanned.text
    body = scanned.json()
    assert body["created"] is True
    assert body["document"]["status"] == "proposed"
    assert body["document"]["source_kind"] == "scan"
    # Nothing is recorded before a human confirms it.
    assert body["document"]["seller_name"] is None
    assert body["document"]["grand_total"] is None
    assert body["proposal"]["confirmed_at"] is None

    original = await async_client.get(f"{BASE}/{body['document']['id']}/original", headers=headers)

    assert original.status_code == 200
    assert original.content == picture
    assert original.headers["content-type"] == "image/png"
    assert "beleg.png" in original.headers["content-disposition"]

    same_again = await async_client.post(
        f"{BASE}/scan",
        files={"file": ("beleg-kopie.png", picture, "image/png")},
        headers=headers,
    )
    assert same_again.status_code == 200, same_again.text
    assert same_again.json()["created"] is False
    assert same_again.json()["document"]["id"] == body["document"]["id"]
