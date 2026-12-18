"""Personal virtual-printer codes stay bound to the current account and scope."""

import pytest

from backend.app.core.permissions import Permission
from backend.app.models.user import User
from backend.app.models.virtual_printer import VirtualPrinter
from backend.app.services.virtual_printer.personal_codes import (
    authenticate_personal_vp_code,
    verify_personal_vp_identity,
)
from backend.tests.integration.test_media_tokens import _admin_token, _make_user

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_personal_slicer_code_rotates_without_disclosing_shared_credentials(
    async_client,
    db_session,
    printer_factory,
):
    admin_jwt = await _admin_token(async_client, "personalvp")
    token, owner_id = await _make_user(
        async_client,
        admin_jwt,
        username="personalvp-owner",
        permissions=[Permission.LIBRARY_UPLOAD.value, Permission.QUEUE_CREATE.value],
    )
    visible = await printer_factory()
    hidden = await printer_factory()
    owner = await db_session.get(User, owner_id, populate_existing=True)
    owner.allowed_printer_ids = [visible.id]
    first = VirtualPrinter(name="Allowed fixture", enabled=True, mode="queue", target_printer_id=visible.id)
    second = VirtualPrinter(name="Hidden fixture", enabled=True, mode="queue", target_printer_id=hidden.id)
    db_session.add_all([first, second])
    await db_session.commit()
    allowed_id, hidden_id = first.id, second.id
    auth = {"Authorization": f"Bearer {token}"}
    path = "/api/v1/virtual-printers"

    assert (await async_client.post(f"{path}/personal-access-code")).status_code == 401
    first_response = await async_client.post(f"{path}/personal-access-code", headers=auth)
    assert first_response.status_code == 200 and first_response.headers["cache-control"] == "no-store"
    old_code = first_response.json()["access_code"]
    assert len(old_code) == 8

    await db_session.rollback()
    identity = await authenticate_personal_vp_code(db_session, allowed_id, old_code)
    assert identity is not None and identity.user_id == owner_id
    assert await authenticate_personal_vp_code(db_session, hidden_id, old_code) is None
    await db_session.rollback()

    details = await async_client.get(f"{path}/connect-info", headers=auth)
    assert details.status_code == 200 and details.json()["has_personal_code"] is True
    assert [row["id"] for row in details.json()["printers"]] == [allowed_id]
    assert "access_code" not in details.text and old_code not in details.text

    rotated = await async_client.post(f"{path}/personal-access-code", headers=auth)
    assert rotated.status_code == 200
    new_code = rotated.json()["access_code"]
    assert new_code != old_code
    await db_session.rollback()
    assert await verify_personal_vp_identity(db_session, allowed_id, identity) is None
    assert await authenticate_personal_vp_code(db_session, allowed_id, new_code) is not None


async def test_same_filename_keeps_separate_owners_and_slicer_options(
    async_client, db_session, test_engine, tmp_path, printer_factory, monkeypatch
):
    from zipfile import ZipFile

    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from backend.app.core.config import settings
    from backend.app.models.archive import PrintArchive
    from backend.app.models.print_queue import PrintQueueItem
    from backend.app.services.virtual_printer.manager import VirtualPrinterInstance

    monkeypatch.setattr(settings, "base_dir", tmp_path)
    monkeypatch.setattr(settings, "archive_dir", tmp_path / "archives")
    admin_jwt = await _admin_token(async_client, "personalfiles")
    target = await printer_factory()
    vp = VirtualPrinter(name="VP fixture", enabled=True, mode="queue", target_printer_id=target.id)
    db_session.add(vp)
    await db_session.commit()
    printer_id, vp_id = target.id, vp.id
    await db_session.rollback()
    manager = VirtualPrinterInstance(
        vp_id=vp_id,
        name="VP fixture",
        mode="queue",
        model="BL-P001",
        access_code="",
        serial_suffix="391800001",
        target_printer_id=printer_id,
        base_dir=tmp_path,
        session_factory=async_sessionmaker(test_engine, expire_on_commit=False),
    )
    uploads = []
    for number, leveling in [(1, True), (2, False)]:
        token, user_id = await _make_user(
            async_client,
            admin_jwt,
            username=f"fixture-vp-owner-{number}",
            permissions=[Permission.LIBRARY_UPLOAD.value, Permission.QUEUE_CREATE.value],
        )
        code = await async_client.post(
            "/api/v1/virtual-printers/personal-access-code", headers={"Authorization": f"Bearer {token}"}
        )
        assert code.status_code == 200
        await db_session.rollback()
        actor = await authenticate_personal_vp_code(db_session, vp_id, code.json()["access_code"])
        assert actor is not None
        await db_session.rollback()
        upload = manager.upload_dir / f"personal-fixture-{number}" / "same.gcode.3mf"
        upload.parent.mkdir()
        with ZipFile(upload, "w") as archive:
            archive.writestr("Metadata/plate_1.gcode", "G1 X10 E1\n")
        await manager.on_print_command("same", {"file": upload.name, "bed_leveling": leveling}, actor)
        uploads.append((actor, upload, user_id, leveling, token))

    for actor, upload, _, _, _ in uploads:
        await manager.on_file_received(upload, "192.0.2.10", actor)
        assert not upload.parent.exists()

    await db_session.rollback()
    rows = (
        await db_session.execute(
            select(PrintQueueItem, PrintArchive)
            .join(PrintArchive, PrintArchive.id == PrintQueueItem.archive_id)
            .order_by(PrintQueueItem.id)
        )
    ).all()
    assert [(item.created_by_id, archive.created_by_id, item.bed_levelling) for item, archive in rows] == [
        (user_id, user_id, leveling) for _, _, user_id, leveling, _ in uploads
    ]

    actor, upload, _, _, token = uploads[0]
    rotated = await async_client.post(
        "/api/v1/virtual-printers/personal-access-code", headers={"Authorization": f"Bearer {token}"}
    )
    assert rotated.status_code == 200
    upload.parent.mkdir()
    with ZipFile(upload, "w") as archive:
        archive.writestr("Metadata/plate_1.gcode", "G1 X10 E1\n")
    await manager.on_file_received(upload, "192.0.2.10", actor)
    assert not upload.parent.exists()
    await db_session.rollback()
    assert len((await db_session.scalars(select(PrintQueueItem.id))).all()) == 2
