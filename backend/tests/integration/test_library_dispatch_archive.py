"""Library dispatch keeps one valid archive for the same source and ownership."""

import asyncio
import hashlib
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.app.core.config import settings
from backend.app.core.printer_provider_migration import moonraker_identity_fields
from backend.app.models.archive import PrintArchive
from backend.app.models.library import LibraryFile
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import MoonrakerPrinter
from backend.app.models.user import User
from backend.app.services.library_dispatch_archive import archive_library_dispatch, archive_raw_gcode_dispatch
from backend.app.services.queue_source_metadata import resolve_verified_raw_gcode
from backend.app.utils.library_files import RawGcodeError, inspect_raw_gcode

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


def write_source(path, value):
    with zipfile.ZipFile(path, "w") as output:
        output.writestr("Metadata/plate_1.gcode", value)


async def create_source(db, path, *, created_by_id=None):
    row = LibraryFile(
        filename="model.3mf",
        file_path=str(path),
        file_type="3mf",
        file_size=path.stat().st_size,
        is_external=True,
        created_by_id=created_by_id,
    )
    db.add(row)
    await db.flush()
    return row


async def test_concurrent_dispatches_reuse_one_archive_even_while_it_is_printing(
    db_session, test_engine, printer_factory, tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "base_dir", tmp_path)
    monkeypatch.setattr(settings, "archive_dir", tmp_path / "archives")
    path = tmp_path / "model.3mf"
    write_source(path, "G28")
    first, second = await printer_factory(), await printer_factory()
    source = await create_source(db_session, path)
    source_id = source.id
    await db_session.commit()
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)

    async def choose(printer_id):
        async with sessions() as db:
            item = PrintQueueItem(printer_id=printer_id, library_file_id=source_id, plate_id=1)
            archive = await archive_library_dispatch(db, item, path, path.name)
            await db.commit()
            return archive.id

    ids = await asyncio.gather(choose(first.id), choose(second.id))
    assert ids[0] == ids[1]
    archive = await db_session.get(PrintArchive, ids[0])
    assert archive.source_library_file_id == source_id
    archive.status = "printing"
    await db_session.commit()
    assert await choose(second.id) == archive.id
    assert await db_session.scalar(select(func.count(PrintArchive.id))) == 1


async def test_reuse_requires_matching_bytes_and_library_source(db_session, printer_factory, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "base_dir", tmp_path)
    monkeypatch.setattr(settings, "archive_dir", tmp_path / "archives")
    path = tmp_path / "model.3mf"
    write_source(path, "G28")
    printer = await printer_factory()
    first_source = await create_source(db_session, path)
    second_source = await create_source(db_session, path)
    await db_session.commit()

    async def choose(source):
        item = PrintQueueItem(printer_id=printer.id, library_file_id=source.id, plate_id=1)
        return await archive_library_dispatch(db_session, item, path, path.name)

    first = await choose(first_source)
    second = await choose(second_source)
    assert first.id != second.id
    assert first.file_path != second.file_path
    original_path = tmp_path / Path(first.file_path)
    original_bytes = original_path.read_bytes()
    write_source(path, "G28\nM73 P100")
    changed = await choose(first_source)
    assert changed.id not in (first.id, second.id)
    assert original_path.read_bytes() == original_bytes
    changed_file = tmp_path / changed.file_path
    assert changed_file.read_bytes() == path.read_bytes()
    write_source(changed_file, "G28\nM104 S0")
    repaired = await choose(first_source)
    assert repaired.id != changed.id
    assert (tmp_path / repaired.file_path).read_bytes() == path.read_bytes()


async def test_raw_dispatch_archive_survives_source_change_and_keeps_owner(
    db_session, test_engine, printer_factory, tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "base_dir", tmp_path)
    monkeypatch.setattr(settings, "archive_dir", tmp_path / "archives")
    content = b"; printer_model = Fixture\n; filament used [g] = 4.25\nG90\nG1 X1\n"
    digest = hashlib.sha256(content).hexdigest()
    metadata = inspect_raw_gcode(content)
    source_path = tmp_path / "archives" / "library" / "files" / "raw.gcode"
    source_path.parent.mkdir(parents=True)
    source_path.write_bytes(content)
    bambu = await printer_factory()
    device = MoonrakerPrinter(**moonraker_identity_fields("WP3 archive target"))
    owner = User(username="archive-owner")
    other = User(username="archive-other")
    db_session.add_all([device, owner, other])
    await db_session.flush()
    source = LibraryFile(
        filename="fixture.gcode",
        file_path=source_path.relative_to(tmp_path).as_posix(),
        file_type="gcode",
        file_size=len(content),
        file_hash=digest,
        file_metadata={"raw_gcode": metadata},
        created_by_id=owner.id,
    )
    db_session.add(source)
    await db_session.commit()
    source_id, target_id, owner_id = source.id, device.id, owner.id
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)

    async def choose(user_id):
        async with sessions() as db:
            item = PrintQueueItem(printer_id=target_id, library_file_id=source_id, created_by_id=user_id)
            result = await archive_raw_gcode_dispatch(db, item, digest)
            return result.id

    first, duplicate = await asyncio.gather(choose(owner_id), choose(owner_id))
    assert first == duplicate
    different_owner = await choose(other.id)
    assert different_owner != first
    archive = await db_session.get(PrintArchive, first)
    assert archive.created_by_id == owner_id and archive.printer_id == target_id
    assert archive.content_hash == digest and archive.source_library_file_id == source_id
    assert archive.status == "archived" and archive.completed_at is None
    assert archive.filament_used_grams is None and archive.extra_data["raw_gcode"] == metadata
    assert (tmp_path / archive.file_path).read_bytes() == content

    wrong_printer = PrintQueueItem(printer_id=bambu.id, library_file_id=source_id, created_by_id=owner_id)
    with pytest.raises(RawGcodeError, match="non-Bambu"):
        await archive_raw_gcode_dispatch(db_session, wrong_printer, digest)
    source_path.write_bytes(b"G28\n")
    with pytest.raises(RawGcodeError, match="has changed"):
        await choose(owner_id)
    original = await resolve_verified_raw_gcode(db_session, PrintQueueItem(archive_id=first), digest)
    assert original.content == content and original.filename == source.filename
    # Existing archive verification rejects paths escaping managed storage.
    archive.file_path = "../outside.gcode"
    await db_session.commit()
    with pytest.raises(RawGcodeError, match="outside managed"):
        await resolve_verified_raw_gcode(db_session, PrintQueueItem(archive_id=first), digest)


async def test_dispatched_library_job_keeps_its_archive_undeletable(db_session, test_engine, tmp_path, monkeypatch):
    """A dispatched raw job owns its archive until the device job is closed."""
    from backend.app.services.archive import _count_related_queue_items, lock_archive_queue_for_deletion
    from backend.app.services.provider_dispatch_state import release_before_start, reserve_attempt

    monkeypatch.setattr(settings, "base_dir", tmp_path)
    monkeypatch.setattr(settings, "archive_dir", tmp_path / "archives")
    content = b"; printer_model = Fixture\n; nozzle_diameter = 0.4\nG90\n"
    digest = hashlib.sha256(content).hexdigest()
    source_path = tmp_path / "archives" / "library" / "files" / "raw.gcode"
    source_path.parent.mkdir(parents=True)
    source_path.write_bytes(content)
    device = MoonrakerPrinter(**moonraker_identity_fields("WP3 deletion guard"))
    owner = User(username="guard-owner")
    db_session.add_all([device, owner])
    await db_session.flush()
    source = LibraryFile(
        filename="fixture.gcode",
        file_path=source_path.relative_to(tmp_path).as_posix(),
        file_type="gcode",
        file_size=len(content),
        file_hash=digest,
        file_metadata={"raw_gcode": inspect_raw_gcode(content)},
        created_by_id=owner.id,
    )
    db_session.add(source)
    await db_session.flush()
    item = PrintQueueItem(
        printer_id=device.id,
        library_file_id=source.id,
        created_by_id=owner.id,
        manual_start=True,
        raw_gcode_binding={
            "printer_id": device.id,
            "source_sha256": digest,
            "profile_sha256": "b" * 64,
            "material": "PLA",
            "confirmed_metadata_fields": [],
            "plate_ready": True,
        },
    )
    archive = await archive_raw_gcode_dispatch(db_session, item, digest)
    item.archive_id = archive.id
    db_session.add(item)
    await db_session.commit()
    queue_id, archive_id, printer_id = item.id, archive.id, device.id
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    async with sessions() as db:
        claim = await reserve_attempt(db, queue_id=queue_id, printer_id=printer_id, archive_id=archive_id)
        assert claim is not None
    async with sessions() as db:
        # The dispatch leaves the queue row ``pending`` until the first live
        # observation, so a status-only guard would let the archive (and, via
        # the FK cascade, the queue row) be deleted under the running job.
        assert (await db.get(PrintQueueItem, queue_id)).status == "pending"
        assert await lock_archive_queue_for_deletion(db, PrintArchive.id == archive_id) == 1
        assert await _count_related_queue_items(db, archive_id) == (1, 1)
    async with sessions() as db:
        assert await release_before_start(db, claim.id)
    async with sessions() as db:
        assert await lock_archive_queue_for_deletion(db, PrintArchive.id == archive_id) == 0
        assert await _count_related_queue_items(db, archive_id) == (1, 0)
