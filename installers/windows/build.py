"""Build script for the PrintOps Windows installer.

Stages all artifacts under ``installers/windows/build/staging/`` for the
Inno Setup compiler to package. Run this on Windows (or in a Windows CI
runner) — it pip-installs PrintOps's deps against the embedded Python it
downloads, which requires the matching platform.

Steps:
    1. Download python.org embeddable distribution for Windows x64
    2. Configure embedded Python (allow site-packages)
    3. Bootstrap pip into the embedded distribution
    4. Install ``requirements.lock.txt`` into the embedded Python
    5. Typecheck and build the React frontend
    6. Stage backend source + frontend bundle
    7. Download NSSM
    8. Download ffmpeg static build for Windows
    9. Print "ready for ISCC" message

After this script succeeds, run::

    "C:\\Program Files (x86)\\Inno Setup 6\\ISCC.exe" printops.iss

to produce the final installer .exe under ``build/output/``.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

if __package__:
    from .brotli_runtime import stage_brotli_runtime
else:
    from brotli_runtime import stage_brotli_runtime

# Repo root: installers/windows/build.py -> ../../
REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALLER_DIR = Path(__file__).resolve().parent
BUILD_DIR = INSTALLER_DIR / "build"
STAGING = BUILD_DIR / "staging"
DOWNLOADS = BUILD_DIR / "downloads"

# Python 3.13 — matches Dockerfile (python:3.13-slim-trixie). Bump when
# the Dockerfile bumps; the Windows installer should track production.
PYTHON_VERSION = "3.13.1"
PYTHON_EMBED_URL = f"https://www.python.org/ftp/python/{PYTHON_VERSION}/python-{PYTHON_VERSION}-embed-amd64.zip"

# NSSM 2.24 is the long-time stable build (no new release since 2014).
# Vendored under installers/windows/vendor/nssm.exe rather than fetched
# at build time — nssm.cc has flaked with 503s mid-CI-run before, and
# pinning to a checked-in binary makes builds reproducible and lets us
# inspect the binary in PRs if it ever needs updating. SHA-256:
#   f689ee9af94b00e9e3f0bb072b34caaf207f32dcb4f5782fc9ca351df9a06c97
NSSM_VERSION = "2.24"

# Pin the static Windows build and verify it before staging the executables.
FFMPEG_BUILD = "ffmpeg-2026-12-17-git-56e11dfd4e-full_build"
FFMPEG_URL = f"https://github.com/GyanD/codexffmpeg/releases/download/2026-12-17-git-56e11dfd4e/{FFMPEG_BUILD}.zip"
FFMPEG_SHA256 = "1c4852425c5d41fa956638ae2b3098f8b430b65742463c59a24183495ba9b08c"

# get-pip.py for bootstrapping pip into the embedded distribution
GET_PIP_URL = "https://bootstrap.pypa.io/get-pip.py"

# C++ runtime DLLs the embeddable distribution does NOT ship. The python.org
# embeddable zip includes vcruntime140.dll but not vcruntime140_1.dll or
# msvcp140.dll. python313.dll is pure C and only needs vcruntime140.dll, so
# python.exe starts fine — but greenlet's _greenlet.pyd is C++ and needs
# vcruntime140_1.dll (table-based exception handling). On a fresh Windows box
# that never had the VC++ 2015-2022 redistributable installed, loading greenlet
# fails with "DLL load failed ... The specified module could not be found",
# SQLAlchemy's async engine can't start, init_db() raises, and the app never
# binds its port — the service shows "running" but the dashboard refuses the
# connection (issue #2474). These runtime DLLs are redistributable, so we ship
# them app-locally next to python.exe (where vcruntime140.dll already lives).
VCRUNTIME_DLLS = ("vcruntime140_1.dll", "msvcp140.dll")

# Official, immutable Windows runtimes used by the commercial-document
# pipeline.  The WeasyPrint standalone binary contains its matching native
# Pango/GTK stack; Temurin supplies the Java runtime required by veraPDF.
WEASYPRINT_RUNTIME_URL = "https://github.com/Kozea/WeasyPrint/releases/download/v70.0/weasyprint-windows-onedir.zip"
WEASYPRINT_RUNTIME_SHA256 = "ab1151f210b4e6bb7aa7a79e91a67e8ddb760094c107bfda55241b6aaefe7d53"
TEMURIN_JRE_URL = (
    "https://github.com/adoptium/temurin21-binaries/releases/download/"
    "jdk-21.0.10%2B7/OpenJDK21U-jre_x64_windows_hotspot_21.0.10_7.zip"
)
TEMURIN_JRE_SHA256 = "a6ac6789e51a2c245f41430c42e72b39ec706a449812fc5e4cbfc55ceed1e5ae"

# Receipt scans (#641) read photographs locally. The bundle is built by
# .github/workflows/tesseract-windows.yml from a pinned vcpkg baseline and the
# pinned tessdata_fast revision, then published to this release; its digest is
# checked before anything is staged.
TESSERACT_VERSION = "5.5.7"
TESSERACT_URL = (
    "https://github.com/ichwars/PrintOps/releases/download/"
    f"deps-tesseract-{TESSERACT_VERSION}/tesseract-{TESSERACT_VERSION}-windows-amd64.zip"
)
TESSERACT_SHA256 = "a134c76d4c61c5a2160d93c6d31e3c599b43dca3a88d904f9bd13960b7932aa5"
TESSERACT_LANGUAGES = ("deu", "eng")


def log(msg: str) -> None:
    print(f"[build] {msg}", flush=True)


def download(url: str, dest: Path) -> Path:
    """Download ``url`` to ``dest`` if not already present."""
    if dest.exists():
        log(f"already downloaded: {dest.name}")
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    log(f"downloading {url}")
    with urllib.request.urlopen(url) as resp, open(dest, "wb") as f:  # noqa: S310 — pinned URLs
        shutil.copyfileobj(resp, f)
    return dest


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def download_verified(url: str, dest: Path, expected_sha256: str) -> Path:
    """Download an immutable build dependency and enforce its receipt."""
    path = download(url, dest)
    actual = _sha256(path)
    if actual.lower() != expected_sha256.lower():
        path.unlink(missing_ok=True)
        raise RuntimeError(f"SHA-256 mismatch for {dest.name}: expected {expected_sha256}, got {actual}")
    return path


def unzip(zip_path: Path, dest: Path) -> None:
    log(f"unzipping {zip_path.name} -> {dest}")
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(dest)


def stage_embedded_python() -> Path:
    """Download and configure the embedded Python distribution."""
    target = STAGING / "python"
    if target.exists():
        shutil.rmtree(target)

    zip_path = download(
        PYTHON_EMBED_URL,
        DOWNLOADS / f"python-{PYTHON_VERSION}-embed-amd64.zip",
    )
    unzip(zip_path, target)

    # Edit pythonXY._pth to allow site-packages. The embedded distribution
    # ships with `import site` commented out — uncomment it so pip-installed
    # packages in Lib\site-packages are importable.
    pth_files = list(target.glob("python3*._pth"))
    if not pth_files:
        raise RuntimeError(f"no python3*._pth file found in {target}")
    pth = pth_files[0]
    content = pth.read_text()
    content = content.replace("#import site", "import site")
    # Also add Lib\site-packages explicitly. The embedded distribution
    # doesn't include this path by default even with `import site` enabled.
    if "Lib\\site-packages" not in content and "Lib/site-packages" not in content:
        content = content.rstrip() + "\nLib\\site-packages\n"
    pth.write_text(content)

    # Bootstrap pip
    get_pip = download(GET_PIP_URL, DOWNLOADS / "get-pip.py")
    log("bootstrapping pip into embedded Python")
    subprocess.run(
        [str(target / "python.exe"), str(get_pip), "--no-warn-script-location"],
        check=True,
    )

    # Install setuptools + wheel. The embedded distribution ships without
    # them, and get-pip.py installs only pip — but pip needs
    # ``setuptools.build_meta`` (PEP 517 backend) to build any source-only
    # package. PrintOps's requirements.txt hits this with pyftpdlib 2.2.0
    # which is sdist-only on PyPI; other source-only packages would fail
    # the same way without this step.
    log("installing setuptools + wheel for PEP 517 builds")
    subprocess.run(
        [
            str(target / "python.exe"),
            "-m",
            "pip",
            "install",
            "--no-warn-script-location",
            "setuptools>=84.1.0",
            "wheel",
        ],
        check=True,
    )

    return target


def stage_vcruntime(python_dir: Path) -> None:
    """Ship the C++ runtime DLLs the embeddable distribution omits.

    Placed next to python.exe so the extension-module loader (which searches the
    interpreter's own directory) finds them without a redistributable install on
    the target machine. Prefers vendored copies under installers/windows/vendor/
    for reproducibility; falls back to the build runner's System32, where the
    redistributable runtime lives. Fails loudly if neither source has them, so a
    misconfigured build machine is caught here instead of by end users.
    """
    vendor = INSTALLER_DIR / "vendor"
    system32 = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32"
    for dll in VCRUNTIME_DLLS:
        dst = python_dir / dll
        if dst.exists():
            log(f"{dll} already present in embedded Python")
            continue
        src = vendor / dll if (vendor / dll).exists() else system32 / dll
        if not src.exists():
            raise RuntimeError(
                f"required C++ runtime DLL not found: looked in {vendor} and {system32} "
                f"for {dll}. Install the Microsoft Visual C++ 2015-2022 Redistributable "
                f"(x64) on the build machine, or vendor {dll} under installers/windows/vendor/."
            )
        log(f"staging {dll} from {src}")
        shutil.copy(src, dst)


def install_requirements(python_dir: Path) -> None:
    """Install PrintOps's locked runtime requirements into the embedded Python."""
    py = python_dir / "python.exe"
    requirements = REPO_ROOT / "requirements.lock.txt"
    log(f"installing requirements.lock.txt into {python_dir}")
    subprocess.run(
        [
            str(py),
            "-m",
            "pip",
            "install",
            "--no-warn-script-location",
            "--only-binary",
            "greenlet",
            "--require-hashes",
            "-r",
            str(requirements),
        ],
        check=True,
    )


def build_frontend() -> Path:
    """Install dependencies, validate types, and return the frontend bundle path.

    Vite is configured with ``outDir: '../static'`` (see
    ``frontend/vite.config.ts``), so the bundle lands at ``<repo>/static/``
    — NOT ``frontend/dist/``. The path matches the runtime expectation in
    ``backend/app/core/config.py`` (``static_dir = _app_dir / "static"``).
    """
    frontend = REPO_ROOT / "frontend"
    dist = REPO_ROOT / "static"
    log("running npm ci in frontend/")
    npm = shutil.which("npm")
    if not npm:
        raise RuntimeError("npm not found on PATH — install Node.js 22 LTS")
    subprocess.run([npm, "ci"], cwd=frontend, check=True, shell=False)
    log("running npm run typecheck in frontend/")
    subprocess.run([npm, "run", "typecheck"], cwd=frontend, check=True, shell=False)
    log("running npm run build in frontend/")
    subprocess.run([npm, "run", "build"], cwd=frontend, check=True, shell=False)
    if not dist.exists():
        raise RuntimeError(f"expected frontend build output at {dist}")
    return dist


def stage_backend(frontend_dist: Path) -> None:
    """Copy backend source + frontend bundle into the staging tree.

    The runtime layout under STAGING/app/ mirrors a PrintOps checkout:
    ``backend/`` (source), ``static/`` (frontend bundle served by FastAPI).
    """
    app = STAGING / "app"
    if app.exists():
        shutil.rmtree(app)
    app.mkdir(parents=True)

    # Backend source — copy the package tree, skip caches/tests/migrations
    log("staging backend source")
    shutil.copytree(
        REPO_ROOT / "backend",
        app / "backend",
        ignore=shutil.ignore_patterns(
            "__pycache__",
            "*.pyc",
            "tests",
            ".pytest_cache",
        ),
    )
    # The deterministic, privacy-safe preview catalog is a runtime resource even
    # though its canonical fixture lives below backend/tests for contract tests.
    preview_fixture_source = REPO_ROOT / "backend" / "tests" / "fixtures"
    preview_fixture_target = app / "backend" / "tests" / "fixtures"
    preview_fixture_target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO_ROOT / "backend" / "tests" / "__init__.py", preview_fixture_target.parent)
    shutil.copytree(preview_fixture_source, preview_fixture_target)

    # Frontend bundle — FastAPI's StaticFiles mounts from app/static.
    # Strip macOS metadata files (.DS_Store, ._.*) that the dev box leaks
    # in; they'd just bloat the installer and never be served anyway.
    log("staging frontend bundle")
    shutil.copytree(
        frontend_dist,
        app / "static",
        ignore=shutil.ignore_patterns(".DS_Store", "._*"),
    )

    # gcode_viewer/ is a vendored 3D-preview iframe served via explicit
    # routes in main.py (looked up via static_dir.parent / "gcode_viewer").
    # In the staged layout STAGING/app/static/'s sibling is STAGING/app/,
    # so place the directory next to static/ to match runtime resolution.
    gcode_viewer_src = REPO_ROOT / "gcode_viewer"
    if gcode_viewer_src.exists():
        log("staging gcode_viewer/")
        shutil.copytree(
            gcode_viewer_src,
            app / "gcode_viewer",
            ignore=shutil.ignore_patterns(".DS_Store", "._*"),
        )


def stage_nssm() -> None:
    target = STAGING / "bin"
    target.mkdir(parents=True, exist_ok=True)
    # Vendored binary — no network fetch at build time
    src = INSTALLER_DIR / "vendor" / "nssm.exe"
    if not src.exists():
        raise RuntimeError(f"vendored NSSM binary missing at {src} — was it committed?")
    log(f"staging nssm.exe from {src}")
    shutil.copy(src, target / "nssm.exe")


def stage_ffmpeg() -> None:
    target = STAGING / "bin"
    target.mkdir(parents=True, exist_ok=True)
    zip_path = download_verified(FFMPEG_URL, DOWNLOADS / f"{FFMPEG_BUILD}.zip", FFMPEG_SHA256)
    executables = ("ffmpeg.exe", "ffprobe.exe")
    with zipfile.ZipFile(zip_path) as archive:
        members = [archive.getinfo(f"{FFMPEG_BUILD}/bin/{name}") for name in executables]
        for name, member in zip(executables, members, strict=True):
            log(f"staging {name} from {zip_path.name}")
            with archive.open(member) as source, (target / name).open("wb") as destination:
                shutil.copyfileobj(source, destination)


def verify_ffmpeg_runtime() -> None:
    """Smoke-test encoding, probing and frame conversion on the build host."""
    log("verifying bundled media tools")
    binaries = STAGING / "bin"
    ffmpeg = [str(binaries / "ffmpeg.exe"), "-v", "error", "-y"]
    ffprobe = str(binaries / "ffprobe.exe")
    with tempfile.TemporaryDirectory(prefix="printops-media-") as temp_dir:
        video = str(Path(temp_dir) / "test.mp4")
        frame = Path(temp_dir) / "test.jpg"
        subprocess.run(
            [
                *ffmpeg,
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=128x72:rate=10",
                "-f",
                "lavfi",
                "-i",
                "sine",
                "-t",
                "1",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                video,
            ],
            check=True,
            timeout=30,
        )
        streams = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0", video],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout.splitlines()
        if set(streams) != {"h264", "aac"}:
            raise RuntimeError(f"Expected H.264 and AAC from the bundled media tools, got {streams}")
        subprocess.run(
            [*ffmpeg, "-i", video, "-vf", "scale=64:36", "-frames:v", "1", "-c:v", "mjpeg", "-update", "1", str(frame)],
            check=True,
            timeout=30,
        )
        if not frame.is_file() or frame.stat().st_size == 0:
            raise RuntimeError("The bundled media encoder did not produce the scaled JPEG frame")
    log("bundled media tools verified")


def stage_document_runtimes(python_dir: Path, *, verify_only: bool = False) -> None:
    """Stage pinned WeasyPrint/Pango, Java and signed veraPDF runtimes."""
    runtime = STAGING / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)

    weasy_zip = download_verified(
        WEASYPRINT_RUNTIME_URL,
        DOWNLOADS / "weasyprint-70.0-windows-onedir.zip",
        WEASYPRINT_RUNTIME_SHA256,
    )
    jre_zip = download_verified(
        TEMURIN_JRE_URL,
        DOWNLOADS / "temurin-jre-21.0.10+7-windows-x64.zip",
        TEMURIN_JRE_SHA256,
    )
    if verify_only:
        stage_brotli_runtime(
            runtime / "weasyprint" / "dist" / "_internal", DOWNLOADS, download_verified, verify_only=True
        )
        log("verified WeasyPrint/Pango and Temurin JRE archives")
        return

    weasy_target = runtime / "weasyprint"
    if weasy_target.exists():
        shutil.rmtree(weasy_target)
    unzip(weasy_zip, weasy_target)
    # v70's onedir distribution includes the native DLLs in _internal.
    # Preserve our installed CLI path; move the complete runtime, not just EXE.
    (weasy_target / "onedir" / "weasyprint").rename(weasy_target / "dist")
    (weasy_target / "onedir").rmdir()
    weasy_exe = weasy_target / "dist" / "weasyprint.exe"
    if not weasy_exe.exists():
        raise RuntimeError(f"official WeasyPrint executable missing at {weasy_exe}")
    stage_brotli_runtime(weasy_target / "dist" / "_internal", DOWNLOADS, download_verified)

    jre_extract = DOWNLOADS / "temurin-jre-extracted"
    if jre_extract.exists():
        shutil.rmtree(jre_extract)
    unzip(jre_zip, jre_extract)
    roots = [path for path in jre_extract.iterdir() if path.is_dir()]
    if len(roots) != 1:
        raise RuntimeError(f"expected one Temurin JRE root, found {len(roots)}")
    jre_target = runtime / "java"
    if jre_target.exists():
        shutil.rmtree(jre_target)
    shutil.copytree(roots[0], jre_target)
    java = jre_target / "bin" / "java.exe"
    if not java.exists():
        raise RuntimeError(f"Temurin java.exe missing at {java}")

    vendor = REPO_ROOT / "scripts" / "vendor_pdf_runtime.py"
    environment = os.environ.copy()
    environment["PATH"] = f"{java.parent}{os.pathsep}{environment.get('PATH', '')}"
    log("verifying and staging signed veraPDF CLI")
    subprocess.run(
        [
            str(python_dir / "python.exe"),
            str(vendor),
            "--destination",
            str(runtime / "verapdf"),
            "--cache-dir",
            str(DOWNLOADS / "verapdf"),
        ],
        check=True,
        env=environment,
    )


def stage_tesseract() -> Path:
    """Stage the pinned Tesseract bundle that reads photographed receipts."""
    archive = download_verified(
        TESSERACT_URL,
        DOWNLOADS / f"tesseract-{TESSERACT_VERSION}-windows-amd64.zip",
        TESSERACT_SHA256,
    )
    target = STAGING / "runtime" / "tesseract"
    if target.exists():
        shutil.rmtree(target)
    unzip(archive, target)
    # The archive carries one named root; the installer copies runtime/* as it is.
    roots = [path for path in target.iterdir() if path.is_dir()]
    if len(roots) != 1:
        raise RuntimeError(f"expected one Tesseract bundle root, found {len(roots)}")
    root = roots[0]
    for entry in root.iterdir():
        entry.rename(target / entry.name)
    root.rmdir()
    executable = target / "tesseract.exe"
    if not executable.exists():
        raise RuntimeError(f"bundled tesseract.exe missing at {executable}")
    missing = [
        language for language in TESSERACT_LANGUAGES if not (target / "tessdata" / f"{language}.traineddata").exists()
    ]
    if missing:
        raise RuntimeError(f"bundled Tesseract cannot read {missing}")
    # Apache-2.0 asks for the license to reach whoever receives the program.
    # A bundle built after #900 carries them itself; the published one predates
    # that, so the vendor copies are staged either way.
    licences = target / "licenses"
    licences.mkdir(parents=True, exist_ok=True)
    for source in sorted((INSTALLER_DIR / "vendor" / "tesseract").glob("*")):
        shutil.copy2(source, licences / source.name)
    return executable


def verify_tesseract_runtime() -> None:
    """Smoke-test the bundled recognizer on the build host.

    The whole point of shipping it is that ``services/ocr.py`` finds a working
    program, so this asks for its version and its languages the same way the
    intake does — a bundle that only unpacked would fail here.
    """
    runtime = STAGING / "runtime" / "tesseract"
    executable = runtime / "tesseract.exe"
    if not executable.exists():
        raise RuntimeError(f"bundled tesseract.exe missing at {executable}")
    environment = os.environ.copy()
    # Tesseract reads TESSDATA_PREFIX as the data directory itself, so pointing
    # it at runtime\tesseract would leave it looking one level too high.
    environment["TESSDATA_PREFIX"] = str(runtime / "tessdata")
    version = subprocess.run(
        [str(executable), "--version"],
        capture_output=True,
        text=True,
        timeout=120,
        env=environment,
        check=False,
    )
    if version.returncode != 0 or "tesseract" not in version.stdout.lower():
        raise RuntimeError(f"the bundled Tesseract does not start: {version.stderr.strip()[:200]}")
    languages = subprocess.run(
        [str(executable), "--list-langs"],
        capture_output=True,
        text=True,
        timeout=120,
        env=environment,
        check=False,
    )
    reported = (languages.stdout + languages.stderr).replace("\\", " ").replace("/", " ").replace(".traineddata", " ")
    available = set(reported.split())
    missing = [language for language in TESSERACT_LANGUAGES if language not in available]
    if missing:
        raise RuntimeError(f"the bundled Tesseract cannot read {missing}; it reported {sorted(available)}")
    log(f"bundled Tesseract {TESSERACT_VERSION} verified with {'+'.join(TESSERACT_LANGUAGES)}")


def stage_service_scripts() -> None:
    """Stage the service scripts and the dashboard launcher."""
    service_src = INSTALLER_DIR / "service"
    service_dst = STAGING / "service"
    if service_dst.exists():
        shutil.rmtree(service_dst)
    shutil.copytree(service_src, service_dst, ignore=shutil.ignore_patterns("__pycache__"))


def _read_app_version() -> str:
    """Read _DEFAULT_APP_VERSION from backend/app/core/config.py (the local
    source used by every other PrintOps surface — FastAPI OpenAPI title,
    /system info, support bundles, spoolbuddy update check).
    """
    config_py = REPO_ROOT / "backend" / "app" / "core" / "config.py"
    if not config_py.exists():
        return "0.0.0+dev"
    for raw in config_py.read_text().splitlines():
        stripped = raw.strip()
        if stripped.startswith("_DEFAULT_APP_VERSION"):
            # _DEFAULT_APP_VERSION = "0.2.5b1"  ->  0.2.5b1
            return stripped.split("=", 1)[1].strip().strip('"').strip("'")
    return "0.0.0+dev"


def _resolve_installer_version() -> str:
    """Decide what version string the installer carries.

    Release builds receive the verified tag from the workflow on main.
    Tagged build previews can use the runner ref. Other builds use the app version.

    Strips the leading ``v`` from tags so the installer filename is
    ``printops-0.2.5b1-daily.20260610-windows-x64-setup.exe``, not
    ``printops-v0.2.5b1-...``.
    """
    tag = os.environ.get("PRINTOPS_RELEASE_TAG", "")
    ref = os.environ.get("GITHUB_REF", "")
    if not tag and ref.startswith("refs/tags/"):
        tag = ref.removeprefix("refs/tags/")
    return tag.removeprefix("v") or _read_app_version()


def write_version_file() -> None:
    """Write the installer version as both a plain VERSION file and an
    Inno Setup include file so the .iss script can pick it up at compile
    time without a fragile file-read hack.
    """
    version = _resolve_installer_version()
    (STAGING / "VERSION").write_text(version)
    staged_app = STAGING / "app"
    if staged_app.exists():
        (staged_app / "VERSION").write_text(version)

    # Inno Setup include — printops.iss does `#include "build\staging\version.iss"`
    iss_version = STAGING / "version.iss"
    iss_version.write_text(f'#define MyAppVersion "{version}"\n')
    log(f"staged VERSION = {version}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--skip-frontend",
        action="store_true",
        help="Skip frontend build (use existing frontend/dist/)",
    )
    parser.add_argument(
        "--verify-runtime-only",
        action="store_true",
        help="Download and hash-check Windows PDF runtimes, then exit",
    )
    parser.add_argument(
        "--skip-pip",
        action="store_true",
        help="Skip pip install (use existing staged Python)",
    )
    parser.add_argument(
        "--allow-non-windows",
        action="store_true",
        help=(
            "Override the Windows-only guard. Only useful if you have a "
            "working wine + windows-python toolchain. Not exercised by CI."
        ),
    )
    args = parser.parse_args()

    if sys.platform != "win32" and not args.allow_non_windows:
        log("ERROR: this build script must run on Windows.")
        log("")
        log("It downloads a Windows embeddable Python distribution and")
        log("pip-installs PrintOps's requirements.lock.txt against it — both")
        log("require executing python.exe, which only runs on Windows.")
        log("")
        log("Supported build paths:")
        log("  1. GitHub Actions: trigger '.github/workflows/windows-")
        log("     installer.yml' (Actions tab -> Windows Installer ->")
        log("     Run workflow). Downloads the .exe as a workflow artifact.")
        log("  2. Windows VM / box: clone, install Python 3.13 + Node 22 +")
        log("     Inno Setup 6, run this script.")
        log("")
        log("Unsupported escape hatch (cross-build under Wine): rerun with")
        log("--allow-non-windows. Requires wine + a Windows Python in $PATH")
        log("via wine python.exe — fragile and not exercised by CI.")
        return 1

    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    STAGING.mkdir(parents=True, exist_ok=True)

    if args.verify_runtime_only:
        stage_document_runtimes(STAGING / "python", verify_only=True)
        return 0

    python_dir = stage_embedded_python()
    stage_vcruntime(python_dir)
    if not args.skip_pip:
        install_requirements(python_dir)
    stage_document_runtimes(python_dir)

    if args.skip_frontend:
        frontend_dist = REPO_ROOT / "frontend" / "dist"
        if not frontend_dist.exists():
            raise RuntimeError("--skip-frontend given but frontend/dist/ doesn't exist")
    else:
        frontend_dist = build_frontend()

    stage_backend(frontend_dist)
    stage_nssm()
    stage_ffmpeg()
    if sys.platform == "win32":
        verify_ffmpeg_runtime()
    stage_tesseract()
    if sys.platform == "win32":
        verify_tesseract_runtime()
    stage_service_scripts()
    write_version_file()

    log("")
    log("=" * 60)
    log("Staging complete.")
    log(f"Staged tree: {STAGING}")
    log("")
    log("Next: compile the Inno Setup script:")
    log('  "C:\\Program Files (x86)\\Inno Setup 6\\ISCC.exe" printops.iss')
    log("")
    log(f"Installer will be written to: {BUILD_DIR / 'output'}")
    log("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
