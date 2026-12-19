"""Verify that staging uses the pinned archive for both media tools."""

import hashlib
import zipfile

import pytest

from installers.windows import build


def test_stage_ffmpeg_uses_verified_archive_instead_of_stale_extraction(tmp_path, monkeypatch):
    downloads = tmp_path / "downloads"
    stale = downloads / "ffmpeg-extracted" / "bin"
    stale.mkdir(parents=True)
    (stale / "ffmpeg.exe").write_bytes(b"old binary")
    archive_path = downloads / f"{build.FFMPEG_BUILD}.zip"
    binaries = {"ffmpeg.exe": b"encoder", "ffprobe.exe": b"probe"}
    with zipfile.ZipFile(archive_path, "w") as archive:
        for name, contents in binaries.items():
            archive.writestr(f"{build.FFMPEG_BUILD}/bin/{name}", contents)
    monkeypatch.setattr(build, "DOWNLOADS", downloads)
    monkeypatch.setattr(build, "STAGING", tmp_path / "staging")
    monkeypatch.setattr(build, "FFMPEG_SHA256", hashlib.sha256(archive_path.read_bytes()).hexdigest())

    build.stage_ffmpeg()

    for name, contents in binaries.items():
        assert (build.STAGING / "bin" / name).read_bytes() == contents


def test_stage_ffmpeg_rejects_tampered_cached_archive(tmp_path, monkeypatch):
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    archive_path = downloads / f"{build.FFMPEG_BUILD}.zip"
    archive_path.write_bytes(b"invalid cached archive")
    monkeypatch.setattr(build, "DOWNLOADS", downloads)
    monkeypatch.setattr(build, "STAGING", tmp_path / "staging")

    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        build.stage_ffmpeg()

    assert not archive_path.exists()
    assert list((build.STAGING / "bin").iterdir()) == []
