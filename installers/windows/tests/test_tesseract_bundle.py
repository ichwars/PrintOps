"""The Windows Tesseract bundle (#641) is assembled from pinned inputs only."""

from __future__ import annotations

import zipfile

import pytest

from installers.windows import tesseract_bundle


def _tree(root, *, with_executable: bool = True, languages: tuple[str, ...] = ("deu", "eng")):
    installed = root / "vcpkg_installed"
    tools = installed / "tools" / "tesseract"
    tools.mkdir(parents=True)
    if with_executable:
        (tools / "tesseract.exe").write_bytes(b"executable fixture")
        (tools / "leptonica-1.84.1.dll").write_bytes(b"library fixture")
    tessdata = root / "tessdata"
    tessdata.mkdir()
    for language in languages:
        (tessdata / f"{language}.traineddata").write_bytes(f"{language} data".encode())
    return installed, tessdata


def test_a_bundle_carries_the_executable_its_libraries_and_both_languages(tmp_path):
    installed, tessdata = _tree(tmp_path)
    archive = tesseract_bundle.build_bundle(installed, tessdata, tmp_path / "out" / "bundle.zip")

    with zipfile.ZipFile(archive) as bundle:
        members = set(bundle.namelist())

    prefix = tesseract_bundle.BUNDLE_PREFIX
    assert f"{prefix}/tesseract.exe" in members
    assert f"{prefix}/leptonica-1.84.1.dll" in members
    assert f"{prefix}/tessdata/deu.traineddata" in members
    assert f"{prefix}/tessdata/eng.traineddata" in members


@pytest.mark.parametrize("language", ["deu", "eng"])
def test_a_bundle_without_a_language_is_refused(tmp_path, language):
    kept = tuple(item for item in ("deu", "eng") if item != language)
    _, tessdata = _tree(tmp_path, languages=kept)

    with pytest.raises(tesseract_bundle.BundleError, match=f"the language data for {language!r} is missing"):
        tesseract_bundle.check_languages(tessdata)


def test_a_tree_without_the_executable_is_refused(tmp_path):
    installed, tessdata = _tree(tmp_path, with_executable=False)

    with pytest.raises(tesseract_bundle.BundleError, match="tesseract.exe is missing"):
        tesseract_bundle.build_bundle(installed, tessdata, tmp_path / "bundle.zip")


def test_the_executable_is_also_found_in_a_plain_bin_directory(tmp_path):
    executable = tmp_path / "bin" / "tesseract.exe"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"executable fixture")

    assert tesseract_bundle.find_executable(tmp_path) == executable


def test_a_windows_style_language_line_still_counts_as_both_languages():
    # Tesseract on Windows answers with a path, not a bare language name.
    output = r"""List of available languages in "C:\bundle/" (2):
tessdata\deu
tessdata\eng
"""

    assert tesseract_bundle.reported_languages(output) == {"deu", "eng"}


def test_an_absent_language_is_not_invented():
    assert tesseract_bundle.reported_languages(r"tessdata\deu" "\n") == {"deu"}


def test_a_bundle_carries_its_license_text_and_the_notices_of_linked_ports(tmp_path):
    installed, tessdata = _tree(tmp_path)
    notices = installed / "share" / "leptonica"
    notices.mkdir(parents=True)
    (notices / "copyright").write_bytes(b"leptonica notices")
    licenses = tmp_path / "licenses"
    licenses.mkdir()
    (licenses / "Apache-2.0.txt").write_bytes(b"apache text")
    (licenses / "NOTICE.txt").write_bytes(b"notice")

    archive = tesseract_bundle.build_bundle(installed, tessdata, tmp_path / "bundle.zip", licenses=licenses)

    with zipfile.ZipFile(archive) as bundle:
        members = set(bundle.namelist())

    prefix = tesseract_bundle.BUNDLE_PREFIX
    assert f"{prefix}/licenses/Apache-2.0.txt" in members
    assert f"{prefix}/licenses/NOTICE.txt" in members
    # Every vcpkg port calls its notice "copyright"; the port name keeps them apart.
    assert f"{prefix}/licenses/leptonica-copyright.txt" in members


def test_an_empty_license_directory_is_refused(tmp_path):
    licenses = tmp_path / "licenses"
    licenses.mkdir()

    with pytest.raises(tesseract_bundle.BundleError, match="is empty"):
        tesseract_bundle.license_files(licenses)
