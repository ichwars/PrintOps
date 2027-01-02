"""Verify that the installer stages the pinned Tesseract bundle and wires it up."""

import hashlib
import zipfile

import pytest

from installers.windows import build

SERVICE_SCRIPT = build.INSTALLER_DIR / "service" / "install-service.bat"


def _write_bundle(archive_path, languages=("deu", "eng"), executable=b"tesseract program") -> None:
    with zipfile.ZipFile(archive_path, "w") as archive:
        root = f"tesseract-{build.TESSERACT_VERSION}"
        archive.writestr(f"{root}/tesseract.exe", executable)
        for language in languages:
            archive.writestr(f"{root}/tessdata/{language}.traineddata", b"trained data")


def _stageable_bundle(tmp_path, monkeypatch, languages=("deu", "eng")):
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    archive_path = downloads / f"tesseract-{build.TESSERACT_VERSION}-windows-amd64.zip"
    _write_bundle(archive_path, languages)
    monkeypatch.setattr(build, "DOWNLOADS", downloads)
    monkeypatch.setattr(build, "STAGING", tmp_path / "staging")
    monkeypatch.setattr(build, "TESSERACT_SHA256", hashlib.sha256(archive_path.read_bytes()).hexdigest())
    return archive_path


def test_stage_tesseract_unpacks_pinned_archive_into_runtime(tmp_path, monkeypatch):
    _stageable_bundle(tmp_path, monkeypatch)
    runtime = build.STAGING / "runtime" / "tesseract"

    executable = build.stage_tesseract()

    assert executable == runtime / "tesseract.exe"
    # The archive carries one named root; the installer copies runtime/* as it is,
    # so that root must not survive the staging step.
    assert sorted(path.name for path in runtime.iterdir() if path.is_dir()) == ["licenses", "tessdata"]
    for language in build.TESSERACT_LANGUAGES:
        assert (runtime / "tessdata" / f"{language}.traineddata").is_file()
    # Apache-2.0: whoever receives the program receives its license text.
    assert (runtime / "licenses" / "Apache-2.0.txt").is_file()
    assert (runtime / "licenses" / "NOTICE.txt").is_file()


def test_stage_tesseract_rejects_tampered_cached_archive(tmp_path, monkeypatch):
    archive_path = _stageable_bundle(tmp_path, monkeypatch)
    archive_path.write_bytes(b"invalid cached archive")

    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        build.stage_tesseract()

    assert not archive_path.exists()


def test_stage_tesseract_rejects_bundle_without_german_language(tmp_path, monkeypatch):
    _stageable_bundle(tmp_path, monkeypatch, languages=("eng",))

    with pytest.raises(RuntimeError, match=r"cannot read \['deu'\]"):
        build.stage_tesseract()


def test_stage_tesseract_rejects_bundle_without_executable(tmp_path, monkeypatch):
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    archive_path = downloads / f"tesseract-{build.TESSERACT_VERSION}-windows-amd64.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr(f"tesseract-{build.TESSERACT_VERSION}/readme.txt", b"no program here")
    monkeypatch.setattr(build, "DOWNLOADS", downloads)
    monkeypatch.setattr(build, "STAGING", tmp_path / "staging")
    monkeypatch.setattr(build, "TESSERACT_SHA256", hashlib.sha256(archive_path.read_bytes()).hexdigest())

    with pytest.raises(RuntimeError, match="tesseract.exe missing"):
        build.stage_tesseract()


def test_verify_tesseract_runtime_needs_staged_program(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "STAGING", tmp_path / "staging")

    with pytest.raises(RuntimeError, match="tesseract.exe missing"):
        build.verify_tesseract_runtime()


def test_tesseract_bundle_is_pinned_to_a_versioned_release():
    assert f"deps-tesseract-{build.TESSERACT_VERSION}" in build.TESSERACT_URL
    assert build.TESSERACT_URL.endswith(f"tesseract-{build.TESSERACT_VERSION}-windows-amd64.zip")
    assert len(build.TESSERACT_SHA256) == 64
    assert build.TESSERACT_LANGUAGES == ("deu", "eng")


def test_service_script_points_the_backend_at_the_bundled_program():
    script = SERVICE_SCRIPT.read_text(encoding="utf-8")

    assert 'set "TESSERACT_DIR=%INSTALL_DIR%\\runtime\\tesseract"' in script
    assert '"PRINTOPS_TESSERACT_CMD=%TESSERACT_CMD%"' in script
    # Tesseract reads TESSDATA_PREFIX as the data directory itself.
    assert '"TESSDATA_PREFIX=%TESSERACT_TESSDATA%"' in script
    assert 'set "TESSERACT_TESSDATA=%TESSERACT_DIR%\\tessdata"' in script
    assert "%TESSERACT_DIR%;" in script
