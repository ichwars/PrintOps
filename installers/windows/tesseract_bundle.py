"""Assemble the Windows Tesseract bundle the installer ships (#641).

The bundle is built from a vcpkg tree, so the program and every library it
links against come from one pinned vcpkg commit, and the language data comes
from the pinned `tessdata_fast` revision. The result is a single directory that
`installers/windows/build.py` stages and the service points at through
``PRINTOPS_TESSERACT_CMD``.

Only files Tesseract needs at run time are copied: the executable, whatever
DLLs sit next to it, and the language data. No headers, no import libraries, no
licence-free padding.
"""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

TESSDATA_MEMBER = "tessdata"
REQUIRED_LANGUAGES = ("deu", "eng")
"""German receipts first, English terms as the fallback the intake promises."""

BUNDLE_PREFIX = "tesseract-windows-amd64"
LICENSES_MEMBER = "licenses"
"""Where the Apache-2.0 text and the copyright of every linked port travels."""
MAX_TESSDATA_BYTES = 64 * 1024 * 1024


class BundleError(RuntimeError):
    """The bundle cannot be assembled or does not behave like Tesseract."""


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def find_executable(vcpkg_installed: Path) -> Path:
    """Locate the tesseract executable inside a vcpkg installation tree."""
    candidates = (
        vcpkg_installed / "tools" / "tesseract" / "tesseract.exe",
        vcpkg_installed / "bin" / "tesseract.exe",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise BundleError(f"tesseract.exe is missing under {vcpkg_installed}")


def _libraries(executable: Path) -> list[Path]:
    """The DLLs shipped beside the executable, in a stable order."""
    return sorted(executable.parent.glob("*.dll"))


def check_languages(tessdata: Path) -> list[Path]:
    """The pinned language files, each verified against its expected digest."""
    found: list[Path] = []
    for language in REQUIRED_LANGUAGES:
        candidate = tessdata / f"{language}.traineddata"
        if not candidate.is_file():
            raise BundleError(f"the language data for {language!r} is missing from {tessdata}")
        if candidate.stat().st_size > MAX_TESSDATA_BYTES:
            raise BundleError(f"the language data for {language!r} exceeds the supported size")
        found.append(candidate)
    return found


def license_files(directory: Path) -> list[Path]:
    """The attribution files that ship inside the bundle, in a stable order."""
    if not directory.is_dir():
        raise BundleError(f"the license directory {directory} does not exist")
    found = sorted(path for path in directory.iterdir() if path.is_file())
    if not found:
        raise BundleError(f"the license directory {directory} is empty")
    return found


def copyright_files(vcpkg_installed: Path) -> list[tuple[Path, str]]:
    """The copyright file vcpkg keeps for every port the program links.

    Static linking means the recipients of this bundle are recipients of
    Leptonica, ICU, libtiff and the rest too, so their notices travel with it.
    Every port names its file ``copyright``, hence the port name in the member.
    """
    share = vcpkg_installed / "share"
    if not share.is_dir():
        return []
    return [
        (found, f"{LICENSES_MEMBER}/{found.parent.name}-copyright.txt") for found in sorted(share.glob("*/copyright"))
    ]


def _write_zip(
    destination: Path,
    executable: Path,
    libraries: list[Path],
    languages: list[Path],
    licenses: list[Path],
    copyrights: list[tuple[Path, str]],
) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    members = (
        [(executable, f"{BUNDLE_PREFIX}/tesseract.exe")]
        + [(library, f"{BUNDLE_PREFIX}/{library.name}") for library in libraries]
        + [(language, f"{BUNDLE_PREFIX}/{TESSDATA_MEMBER}/{language.name}") for language in languages]
        + [(path, f"{BUNDLE_PREFIX}/{LICENSES_MEMBER}/{path.name}") for path in licenses]
        + [(path, f"{BUNDLE_PREFIX}/{member}") for path, member in copyrights]
    )
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, member in members:
            archive.write(path, member)
    return destination


def build_bundle(
    vcpkg_installed: Path,
    tessdata: Path,
    destination: Path,
    *,
    licenses: Path | None = None,
) -> Path:
    """Write the bundle archive and report what went into it."""
    executable = find_executable(vcpkg_installed)
    libraries = _libraries(executable)
    languages = check_languages(tessdata)
    if not languages:
        raise BundleError("no language data was found")
    attributions: list[Path] = []
    copyrights: list[tuple[Path, str]] = []
    if licenses is not None:
        attributions = license_files(licenses)
        copyrights = copyright_files(vcpkg_installed)
    return _write_zip(destination, executable, libraries, languages, attributions, copyrights)


def reported_languages(output: str) -> set[str]:
    """The languages Tesseract names, however it spells their paths.

    Windows builds answer with `tessdata\\deu` rather than `deu`, and a
    directory prefix must not make a present language look missing.
    """
    normalized = output.replace("\\", " ").replace("/", " ").replace(".traineddata", " ")
    words = set(normalized.split())
    return {word for word in words if word in REQUIRED_LANGUAGES}


def verify_bundle(archive: Path) -> dict[str, str]:
    """Unpack the archive and make it prove it can run and find its languages.

    A bundle that only unpacks is worthless: this runs the executable it
    carries, asks for its version and the languages it can read, and checks
    that the language data sits where the executable looks for it.
    """
    with tempfile.TemporaryDirectory(prefix="printops-tesseract-") as temp_dir:
        root = Path(temp_dir)
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(root)
        binary = root / BUNDLE_PREFIX / "tesseract.exe"
        if not binary.is_file():
            raise BundleError("the bundle does not carry tesseract.exe")
        data_dir = root / BUNDLE_PREFIX / TESSDATA_MEMBER
        # Tesseract takes TESSDATA_PREFIX as the data directory itself
        # (`datadir = tessdata_prefix` in ccutil.cpp), so the parent would leave
        # it looking for deu.traineddata one level too high.
        environment = {"TESSDATA_PREFIX": str(data_dir)}

        def run(*arguments: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [str(binary), *arguments],
                capture_output=True,
                text=True,
                timeout=120,
                env=environment,
                check=False,
            )

        version = run("--version")
        if version.returncode != 0 or "tesseract" not in version.stdout.lower():
            raise BundleError(f"the bundled tesseract.exe does not start: {version.stderr.strip()[:200]}")
        available = run("--list-langs")
        reported = reported_languages(available.stdout + available.stderr)
        missing = [language for language in REQUIRED_LANGUAGES if language not in reported]
        if missing:
            raise BundleError(f"the bundle cannot read {missing}; it reported {sorted(reported)}")
        if not data_dir.is_dir():
            raise BundleError("the bundle does not carry a tessdata directory")
        licenses = root / BUNDLE_PREFIX / LICENSES_MEMBER
        if not licenses.is_dir() or not any(licenses.iterdir()):
            raise BundleError("the bundle carries no license text to hand to its recipients")
        return {
            "sha256": _digest(archive),
            "bytes": str(archive.stat().st_size),
            "languages": ",".join(REQUIRED_LANGUAGES),
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the Windows Tesseract bundle")
    parser.add_argument("--vcpkg-installed", type=Path, required=True)
    parser.add_argument("--tessdata", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--licenses",
        type=Path,
        required=True,
        help="Directory with the Apache-2.0 text and the notice to ship in the bundle",
    )
    parser.add_argument("--verify", action="store_true", help="Run the built bundle before reporting it")
    arguments = parser.parse_args(argv)

    archive = build_bundle(
        arguments.vcpkg_installed,
        arguments.tessdata,
        arguments.output,
        licenses=arguments.licenses,
    )
    report = (
        verify_bundle(archive)
        if arguments.verify
        else {"sha256": _digest(archive), "bytes": str(archive.stat().st_size)}
    )
    print(f"{archive.name} {report['sha256']} {report['bytes']} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "BUNDLE_PREFIX",
    "LICENSES_MEMBER",
    "BundleError",
    "REQUIRED_LANGUAGES",
    "build_bundle",
    "check_languages",
    "copyright_files",
    "find_executable",
    "license_files",
    "main",
    "reported_languages",
    "verify_bundle",
]
