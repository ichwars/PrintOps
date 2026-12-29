from __future__ import annotations

import json
import sqlite3
from hashlib import sha256

import pytest

from backend.app.services.github_backup import GitHubBackupService
from backend.app.services.local_backup import (
    restore_document_evidence_files,
    stage_document_evidence,
    verify_restored_document_artifacts,
)


def _evidence_database(path, artifacts: list[tuple[int, str, bytes]]) -> None:
    connection = sqlite3.connect(path)
    connection.execute(
        """CREATE TABLE document_artifacts (
        id INTEGER PRIMARY KEY,
        storage_path TEXT,
        content BLOB,
        sha256 TEXT NOT NULL,
        validation_status TEXT NOT NULL,
        validation_report JSON NOT NULL
        )"""
    )
    for artifact_id, storage_path, expected in artifacts:
        connection.execute(
            "INSERT INTO document_artifacts VALUES (?, ?, NULL, ?, 'valid', ?)",
            (artifact_id, storage_path, sha256(expected).hexdigest(), json.dumps({"valid": True})),
        )
    connection.commit()
    connection.close()


def test_backup_stages_artifacts_and_pinned_ruleset_manifest(tmp_path):
    data_dir = tmp_path / "data"
    artifact = data_dir / "document-artifacts" / "42" / "invoice.xml"
    artifact.parent.mkdir(parents=True)
    artifact.write_bytes(b"<Invoice/>")
    staging = tmp_path / "staging"
    staging.mkdir()

    stage_document_evidence(staging, data_dir)

    assert (staging / "document-artifacts" / "42" / "invoice.xml").read_bytes() == b"<Invoice/>"
    manifest = json.loads((staging / "document-evidence" / "ruleset-manifest.json").read_text(encoding="utf-8"))
    assert manifest["en16931"]["version"] == "1.3.16"
    assert manifest["xrechnung"] == {"version": "3.0.2", "bundle_date": "2026-01-31"}
    assert manifest["zugferd"]["version"] == "2.5"


def test_backup_manifest_covers_layout_pdf_and_validation_evidence(tmp_path):
    data_dir = tmp_path / "data"
    evidence = {
        "document-layout-assets/logo.bin": b"logo",
        "document-render-artifacts/7/document.pdf": b"pdf",
        "document-validation-reports/report.xml": b"report",
    }
    for relative, content in evidence.items():
        target = data_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    staging = tmp_path / "staging"
    staging.mkdir()

    stage_document_evidence(staging, data_dir)

    manifest = json.loads((staging / "document-evidence" / "document-layout-manifest.json").read_text(encoding="utf-8"))
    entries = {item["path"]: item for item in manifest["files"]}
    assert set(entries) == set(evidence)
    for relative, content in evidence.items():
        assert entries[relative]["sha256"] == sha256(content).hexdigest()
        assert entries[relative]["size"] == len(content)


def test_restore_reports_tampered_manifest_file_for_legacy_database(tmp_path):
    connection = sqlite3.connect(tmp_path / "printops.db")
    connection.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    connection.commit()
    connection.close()
    data_dir = tmp_path / "source"
    pdf = data_dir / "document-render-artifacts" / "9" / "evidence.pdf"
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"original")
    stage_document_evidence(tmp_path, data_dir)
    (tmp_path / "document-render-artifacts" / "9" / "evidence.pdf").write_bytes(b"tampered")

    issues = verify_restored_document_artifacts(tmp_path, tmp_path / "printops.db")

    assert issues[0]["code"] == "manifest_hash_mismatch"
    assert issues[0]["evidence_type"] == "rendered_pdf"


def test_manifest_restore_is_atomic_and_never_overwrites_different_evidence(tmp_path):
    backup = tmp_path / "backup"
    backup.mkdir()
    connection = sqlite3.connect(backup / "printops.db")
    connection.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    connection.commit()
    connection.close()
    source_data = tmp_path / "source"
    incoming = source_data / "document-render-artifacts" / "9" / "invoice.pdf"
    incoming.parent.mkdir(parents=True)
    incoming.write_bytes(b"incoming-pdf")
    stage_document_evidence(backup, source_data)

    destination = tmp_path / "destination"
    current = destination / "document-render-artifacts" / "9" / "invoice.pdf"
    current.parent.mkdir(parents=True)
    current.write_bytes(b"current-pdf")
    issues = verify_restored_document_artifacts(
        backup,
        backup / "printops.db",
        destination_root=destination,
    )

    report = restore_document_evidence_files(backup, destination, issues)

    assert current.read_bytes() == b"current-pdf"
    assert issues[0]["code"] == "restore_destination_conflict"
    assert report["status"] == "invalid"
    assert report["conflicts"] == 1
    quarantined = list((destination / "document-restore-conflicts").rglob("invoice.pdf"))
    assert len(quarantined) == 1
    assert quarantined[0].read_bytes() == b"incoming-pdf"


def test_restore_verifies_hashes_and_never_leaves_broken_artifacts_valid(tmp_path):
    good = b"<Invoice id='good'/>"
    missing = b"<Invoice id='missing'/>"
    corrupt = b"<Invoice id='original'/>"
    _evidence_database(
        tmp_path / "printops.db",
        [
            (1, "document-artifacts/1/good.xml", good),
            (2, "document-artifacts/2/missing.xml", missing),
            (3, "document-artifacts/3/corrupt.xml", corrupt),
        ],
    )
    good_path = tmp_path / "document-artifacts" / "1" / "good.xml"
    corrupt_path = tmp_path / "document-artifacts" / "3" / "corrupt.xml"
    good_path.parent.mkdir(parents=True)
    corrupt_path.parent.mkdir(parents=True)
    good_path.write_bytes(good)
    corrupt_path.write_bytes(b"tampered")

    issues = verify_restored_document_artifacts(tmp_path, tmp_path / "printops.db")

    assert [(item["artifact_id"], item["code"]) for item in issues] == [
        (2, "artifact_file_missing"),
        (3, "artifact_hash_mismatch"),
    ]
    connection = sqlite3.connect(tmp_path / "printops.db")
    rows = connection.execute(
        "SELECT id, validation_status, validation_report FROM document_artifacts ORDER BY id"
    ).fetchall()
    connection.close()
    assert rows[0][1] == "valid"
    assert rows[1][1] == rows[2][1] == "invalid"
    assert json.loads(rows[1][2])["restore_integrity"]["code"] == "artifact_file_missing"
    assert json.loads(rows[2][2])["valid"] is False


def test_restore_accepts_legacy_backup_without_document_tables(tmp_path):
    connection = sqlite3.connect(tmp_path / "printops.db")
    connection.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    connection.commit()
    connection.close()

    assert verify_restored_document_artifacts(tmp_path, tmp_path / "printops.db") == []


@pytest.mark.asyncio
async def test_private_git_backup_exports_every_commercial_evidence_table(db_session):
    files: dict = {}

    await GitHubBackupService()._collect_commercial_evidence(db_session, files)

    expected_tables = {
        "number_sequences",
        "document_configurations",
        "document_layout_configurations",
        "document_layout_assets",
        "document_layout_publications",
        "document_layout_audit_receipts",
        "layout_page_rules",
        "layout_footer_rules",
        "document_snapshots",
        "document_artifacts",
        "document_number_reservations",
        "document_audit_events",
    }
    assert expected_tables <= {value["table"] for name, value in files.items() if name.startswith("documents/tables/")}
    assert files["documents/ruleset-manifest.json"]["xrechnung"]["bundle_date"] == "2026-01-31"
    assert files["documents/evidence-manifest.json"]["artifact_storage"] == "content-addressed/binary"
    assert files[".gitattributes"] == b"documents/binary/** -text\n"


@pytest.mark.asyncio
async def test_missing_artifact_file_is_manifested_as_missing(db_session, monkeypatch, tmp_path):
    from backend.app.models.business_profile import BusinessProfile
    from backend.app.models.commercial_document import CommercialDocument, DocumentArtifact

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    profile = BusinessProfile(
        name="Git backup",
        legal_name="Git Backup GmbH",
        country_code="DE",
        default_currency="EUR",
    )
    db_session.add(profile)
    await db_session.flush()
    document = CommercialDocument(
        document_type="invoice",
        business_profile_id=profile.id,
        number="RE-404",
        technical_status="issued",
        business_status="open",
        payment_status="unpaid",
        language="de",
        currency="EUR",
    )
    db_session.add(document)
    await db_session.flush()
    missing_digest = "a" * 64
    artifact = DocumentArtifact(
        document_id=document.id,
        kind="zugferd_xml",
        content_type="application/xml",
        storage_path=f"document-artifacts/{document.id}/{missing_digest}.xml",
        sha256=missing_digest,
        validation_status="valid",
        validation_report={"valid": True},
    )
    db_session.add(artifact)
    await db_session.flush()

    files: dict = {}
    await GitHubBackupService()._collect_commercial_evidence(db_session, files)

    manifest = files["documents/evidence-manifest.json"]
    assert manifest["integrity_status"] == "invalid"
    assert manifest["missing_count"] == 1
    (entry,) = manifest["files"]
    assert entry["missing"] is True
    assert entry["integrity_status"] == "invalid"
    assert entry["evidence_type"] == "document_artifact"
    assert entry["database_id"] == artifact.id
    assert entry["database_sha256"] == missing_digest
    assert entry["path"] == f"documents/binary/artifacts/{artifact.id}-{missing_digest}.xml"


@pytest.mark.asyncio
async def test_private_git_backup_exports_document_payments(db_session):
    from datetime import date
    from decimal import Decimal

    from backend.app.models.business_profile import BusinessProfile
    from backend.app.models.commercial_document import CommercialDocument, DocumentPayment

    profile = BusinessProfile(
        name="Git backup",
        legal_name="Git Backup GmbH",
        country_code="DE",
        default_currency="EUR",
    )
    db_session.add(profile)
    await db_session.flush()
    document = CommercialDocument(
        document_type="invoice",
        business_profile_id=profile.id,
        number="RE-405",
        technical_status="issued",
        business_status="open",
        payment_status="paid",
        language="de",
        currency="EUR",
    )
    db_session.add(document)
    await db_session.flush()
    db_session.add(
        DocumentPayment(
            document_id=document.id,
            amount=Decimal("12.50"),
            currency="EUR",
            paid_at=date(2026, 2, 3),
            method="bank_transfer",
            reference="RE-405/1",
        )
    )
    await db_session.flush()

    files: dict = {}
    await GitHubBackupService()._collect_commercial_evidence(db_session, files)

    rows = files["documents/tables/document_payments.json"]["rows"]
    assert [(row["document_id"], row["amount"], row["paid_at"]) for row in rows] == [
        (document.id, "12.50", "2026-02-03")
    ]


@pytest.mark.asyncio
async def test_backup_result_and_log_report_missing_document_files(db_session, test_engine):
    from unittest.mock import AsyncMock, patch

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from backend.app.models.github_backup import GitHubBackupConfig, GitHubBackupLog

    config = GitHubBackupConfig(
        repository_url="https://github.example.test/team/backup",
        enabled=True,
        backup_settings=True,
        backup_kprofiles=False,
        backup_cloud_profiles=False,
        backup_spools=False,
        backup_archives=False,
    )
    config.access_token = "fixture-token"
    db_session.add(config)
    await db_session.commit()
    await db_session.refresh(config)

    service = GitHubBackupService()
    with (
        patch.object(
            service,
            "test_connection",
            AsyncMock(return_value={"success": True, "is_private": True}),
        ),
        patch.object(
            service,
            "_collect_backup_data",
            AsyncMock(return_value={"documents/evidence-manifest.json": {"missing_count": 2}}),
        ),
        patch.object(
            service,
            "_push_to_provider",
            AsyncMock(
                return_value={
                    "status": "success",
                    "message": "Backup completed",
                    "commit_sha": "b" * 40,
                    "files_changed": 4,
                }
            ),
        ),
        patch(
            "backend.app.services.github_backup.async_session",
            async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False),
        ),
    ):
        result = await service.run_backup(config.id, trigger="manual")

    assert result["success"] is True
    assert "2" in result["message"]
    log = await db_session.get(GitHubBackupLog, result["log_id"])
    assert log is not None
    assert log.status == "success"
    assert "2" in (log.error_message or "")
