"""A stored raw G-code profile from an older schema must not become a 500.

``PrinterPreview.raw_gcode_profile`` outlives schema changes, so dispatch,
reconciliation and staging each have to read drift as "this preview cannot
serve that job" and answer with their own stable error instead of letting
``pydantic.ValidationError`` escape.
"""

import hashlib
from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.app.core.auth import create_access_token
from backend.app.core.config import settings
from backend.app.core.printer_provider_migration import moonraker_identity_fields
from backend.app.models.library import LibraryFile
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import MoonrakerPrinter
from backend.app.models.printer_preview import PrinterPreview
from backend.app.models.provider_dispatch import DispatchPhase, ProviderDispatchAttempt
from backend.app.models.settings import Settings
from backend.app.models.user import User
from backend.app.services.printer_providers.monitor import MOONRAKER_BETA_KEY
from backend.app.services.printer_providers.transport import ProviderError
from backend.app.services.provider_dispatch_state import matches_reconciliation_profile
from backend.app.services.provider_raw_gcode_dispatch import _check_current_job
from backend.app.services.raw_gcode_compatibility import StoredRawGcodePrinterProfile
from backend.app.utils.library_files import inspect_raw_gcode

pytestmark = pytest.mark.integration

# Missing printer_model plus an unknown legacy key: unparsable with the current
# schema, exactly what a downgraded migration leaves behind.
DRIFTED_PROFILE = {"name": "Legacy profile", "nozzle_mm": 0.4, "legacy_slot": True}
GCODE = b"; printer_model = Fixture\n; printer_settings_id = Legacy profile\nG90\nG1 X1 Y2\n"


def _profile() -> StoredRawGcodePrinterProfile:
    return StoredRawGcodePrinterProfile(
        name="Legacy profile", printer_model="Fixture", nozzle_mm=0.4, binding_id=uuid4()
    )


def test_reconciliation_refuses_a_drifted_stored_profile():
    """The gate returns False so the attempt stays observable instead of crashing."""
    profile = _profile()
    preview = PrinterPreview(
        printer_id=7,
        name="Legacy profile",
        provider="moonraker",
        url="http://drifted.lan:7125",
        address="192.168.21.15",
        raw_gcode_profile=DRIFTED_PROFILE,
        approved_dispatch_profile_sha256=profile.sha256,
    )
    attempt = ProviderDispatchAttempt(
        id=uuid4().hex,
        queue_id=1,
        printer_id=7,
        archive_id=1,
        provider="moonraker",
        profile_sha256=profile.sha256,
        source_sha256="b" * 64,
        remote_path="printops-" + uuid4().hex + ".gcode",
        phase=DispatchPhase.PRINTING,
        reserved_at=datetime.now(UTC).replace(tzinfo=None),
        approval_revoked=True,
    )
    assert matches_reconciliation_profile(preview, attempt) is False


async def test_dispatch_readiness_reports_a_drifted_stored_profile(db_session):
    """The start route's guard answers printer_not_ready (409), never a 500."""
    operator = User(username="drift-operator", role="admin")
    printer = MoonrakerPrinter(**moonraker_identity_fields("Drift fixture"))
    db_session.add_all((operator, printer, Settings(key=MOONRAKER_BETA_KEY, value="true")))
    await db_session.flush()
    db_session.add(
        PrinterPreview(
            printer_id=printer.id,
            name=printer.name,
            provider="moonraker",
            url="http://drift-fixture.lan:7125",
            address="192.168.21.15",
            raw_gcode_profile=DRIFTED_PROFILE,
        )
    )
    item = PrintQueueItem(
        printer_id=printer.id,
        created_by_id=operator.id,
        manual_start=True,
        raw_gcode_binding={
            "printer_id": printer.id,
            "source_sha256": "c" * 64,
            "profile_sha256": "a" * 64,
            "material": "PLA",
            "confirmed_metadata_fields": [],
            "plate_ready": True,
        },
    )
    db_session.add(item)
    await db_session.commit()
    queue_id, printer_id, operator_id = item.id, printer.id, operator.id
    sessions = async_sessionmaker(db_session.bind, expire_on_commit=False)
    async with sessions() as db:
        with pytest.raises(ProviderError, match="printer_not_ready"):
            await _check_current_job(db, queue_id=queue_id, printer_id=printer_id, operator_id=operator_id)


async def test_staging_reports_a_drifted_stored_profile(async_client, db_session, tmp_path, monkeypatch):
    """Vormerken answers 409 profile_invalid instead of raising a validation error."""
    monkeypatch.setattr(settings, "base_dir", tmp_path)
    monkeypatch.setattr(settings, "archive_dir", tmp_path / "archives")
    digest = hashlib.sha256(GCODE).hexdigest()
    source_path = tmp_path / "archives" / "library" / "files" / "legacy.gcode"
    source_path.parent.mkdir(parents=True)
    source_path.write_bytes(GCODE)
    owner = User(username="drift-stager", role="admin")
    printer = MoonrakerPrinter(**moonraker_identity_fields("Drift staging"))
    db_session.add_all(
        [owner, printer, Settings(key=MOONRAKER_BETA_KEY, value="true"), Settings(key="auth_enabled", value="true")]
    )
    await db_session.flush()
    db_session.add(
        PrinterPreview(
            printer_id=printer.id,
            name=printer.name,
            provider="moonraker",
            url="http://drift-staging.lan:7125",
            address="192.168.21.16",
            raw_gcode_profile=DRIFTED_PROFILE,
        )
    )
    source = LibraryFile(
        filename="legacy.gcode",
        file_path=source_path.relative_to(tmp_path).as_posix(),
        file_type="gcode",
        file_size=len(GCODE),
        file_hash=digest,
        file_metadata={"raw_gcode": inspect_raw_gcode(GCODE)},
        created_by_id=owner.id,
    )
    db_session.add(source)
    await db_session.commit()
    headers = {"Authorization": f"Bearer {create_access_token({'sub': 'drift-stager'})}"}
    response = await async_client.post(
        "/api/v1/queue/raw-gcode",
        headers=headers,
        json={
            "printer_id": printer.id,
            "library_file_id": source.id,
            "source_sha256": digest,
            "profile_sha256": "a" * 64,
            "material": "PLA",
            "plate_ready": True,
        },
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "profile_invalid"


async def test_dispatch_stops_when_the_profile_drifts_while_it_is_in_flight(
    db_session, test_engine, tmp_path, monkeypatch
):
    """``dispatch_staged_raw_job`` reads the profile twice: drift on the second read is profile_changed."""
    from backend.app.services import provider_raw_gcode_dispatch as dispatch

    monkeypatch.setattr(settings, "base_dir", tmp_path)
    monkeypatch.setattr(settings, "archive_dir", tmp_path / "archives")
    digest = hashlib.sha256(GCODE).hexdigest()
    source_path = tmp_path / "archives" / "library" / "files" / "legacy.gcode"
    source_path.parent.mkdir(parents=True)
    source_path.write_bytes(GCODE)
    profile = _profile()
    operator = User(username="drift-dispatch", role="admin")
    printer = MoonrakerPrinter(**moonraker_identity_fields("Drift dispatch"))
    db_session.add_all((operator, printer, Settings(key=MOONRAKER_BETA_KEY, value="true")))
    await db_session.flush()
    db_session.add(
        PrinterPreview(
            printer_id=printer.id,
            name=printer.name,
            provider="moonraker",
            url="http://drift-dispatch.lan:7125",
            address="192.168.21.17",
            raw_gcode_profile=profile.model_dump(mode="json"),
            approved_dispatch_profile_sha256=profile.sha256,
        )
    )
    source = LibraryFile(
        filename="legacy.gcode",
        file_path=source_path.relative_to(tmp_path).as_posix(),
        file_type="gcode",
        file_size=len(GCODE),
        file_hash=digest,
        file_metadata={"raw_gcode": inspect_raw_gcode(GCODE)},
        created_by_id=operator.id,
    )
    db_session.add(source)
    await db_session.flush()
    item = PrintQueueItem(
        printer_id=printer.id,
        library_file_id=source.id,
        created_by_id=operator.id,
        manual_start=True,
        raw_gcode_binding={
            "printer_id": printer.id,
            "source_sha256": digest,
            "profile_sha256": profile.sha256,
            "material": "PLA",
            "confirmed_metadata_fields": [],
            "plate_ready": True,
        },
    )
    db_session.add(item)
    await db_session.commit()
    queue_id, printer_id, operator_id = item.id, printer.id, operator.id
    original = dispatch._check_current_job
    reads = []

    async def drift_after_the_reservation(db, *args, **kwargs):
        found, preview, binding = await original(db, *args, **kwargs)
        reads.append(1)
        if len(reads) >= 3:
            # The stored profile is rewritten after the attempt was reserved but
            # before the dispatch re-readable it: same object identity, new schema.
            preview = PrinterPreview(
                printer_id=preview.printer_id,
                name=preview.name,
                provider=preview.provider,
                url=preview.url,
                address=preview.address,
                encrypted_key=preview.encrypted_key,
                raw_gcode_profile=DRIFTED_PROFILE,
            )
        return found, preview, binding

    monkeypatch.setattr(dispatch, "_check_current_job", drift_after_the_reservation)
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: None), trust_env=False) as client:
        with pytest.raises(ProviderError, match="profile_changed"):
            await dispatch.dispatch_staged_raw_job(
                sessions,
                client,
                queue_id=queue_id,
                printer_id=printer_id,
                operator_id=operator_id,
                plate_confirmed=True,
            )
