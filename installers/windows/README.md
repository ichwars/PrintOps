# PrintOps Windows Installer

Builds a self-contained Windows installer (`.exe`) for PrintOps: embedded
Python 3.13 distribution + pre-built frontend + NSSM-supervised Windows
service. No Python or Node installation required on the target machine.

## Architecture

- **Install target:** `C:\Program Files\PrintOps\`
- **Data target:** `C:\ProgramData\PrintOps\data\` (preserved on uninstall by default)
- **Logs target:** `C:\ProgramData\PrintOps\logs\`
- **Service:** registered via NSSM, runs as `LocalSystem`, autostart on boot
- **Service command:** `python.exe -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8000 --loop asyncio` (`--loop asyncio` avoids a uvloop TLS bug that can truncate VP FTP uploads, #1896)
- **Bundled binaries:** Python 3.13 embeddable, NSSM, ffmpeg, WeasyPrint
  69.0 with its Pango/GTK runtime, Temurin JRE 21.0.10+7, veraPDF 1.30.3 and
  Tesseract 5.5.7 with the `deu` and `eng` language data (about 6 MB packed)

Browser is the UI. The Start Menu shortcut opens `http://localhost:8000`.
If **Open PrintOps Dashboard** is selected at the end of interactive setup,
the launcher waits up to 30 seconds for the PrintOps service to answer its
local health check. It reports a port conflict, service failure or timeout
before opening the browser. Silent setup skips the launcher.

## First setup and authentication recovery

Open the dashboard to create the setup code. In an elevated PowerShell
window, read it from the service's setup code file.

```powershell
$env:PRINTOPS_SETUP_CODE_FILE = "$env:SystemRoot\System32\config\systemprofile\PrintOps\.setup-code"
Get-Content -LiteralPath $env:PRINTOPS_SETUP_CODE_FILE
```

Enter the code on the setup page. To re-enable authentication, generate a
new code from the same elevated PowerShell window using the installed
Python. Adjust the installation path if you chose a custom directory.

```powershell
Set-Location "$env:ProgramFiles\PrintOps\app"
& '..\python\python.exe' -m backend.app.core.setup_credential
Get-Content -LiteralPath $env:PRINTOPS_SETUP_CODE_FILE
```

## Why these choices

See `memory/windows-installer-decision.md` for the full reasoning. Short
version: PowerShell install scripts can't survive environmental drift
across the Windows host fleet, so we ship a self-contained bundle that
depends on nothing on the host. Inno Setup + embedded Python is the
lowest-maintenance path that delivers native-app UX. No Tauri/Electron
launcher in v1 — browser-as-UI matches every other PrintOps platform.

## Build prerequisites

The build runs on Windows (or in a Windows GitHub Actions runner). Cross-
building from Linux is possible via Wine but not officially supported.

- Windows 10/11 x64 (or `windows-latest` GitHub Actions runner)
- Python 3.11+ (for running `build.py`; the embedded Python that ships
  in the installer is downloaded fresh by the build script)
- Node.js 22 LTS + npm (for building the frontend bundle)
- [Inno Setup 6](https://jrsoftware.org/isdl.php) (for compiling
  `printops.iss` → `.exe`)
- Git for Windows including GnuPG (used to verify veraPDF's detached
  signature; the build aborts if it is missing or has the wrong fingerprint)

The build script downloads everything else automatically (embedded Python,
NSSM, ffmpeg).

## PDF runtime provenance and licenses

Commercial documents are rendered and validated without runtime downloads.
The installer build stages only pinned artifacts and verifies them before they
enter `build/staging/runtime/`:

- WeasyPrint `69.0` standalone Windows archive from the official Kozea GitHub
  release, SHA-256
  `330101ff3ea50ebde4abf805283b6d703d5f3d71c77c983db94357ec4524a3ef`.
  It contains the native Pango/GTK libraries required on Windows. WeasyPrint is
  BSD-3-Clause; the archive carries its `LICENSE` file and the licenses of its
  bundled dependencies.
- Eclipse Temurin JRE `21.0.10+7` from the official Adoptium release,
  SHA-256
  `a6ac6789e51a2c245f41430c42e72b39ec706a449812fc5e4cbfc55ceed1e5ae`.
  Temurin is distributed under GPLv2 with the Classpath Exception and retains
  the upstream legal files inside the staged JRE.
- veraPDF Greenfield `1.30.3` from `software.verapdf.org`. The archive and
  detached signature hashes are recorded in
  `backend/app/resources/pdf/runtime-manifest.json`; the build additionally
  verifies signing fingerprint
  `13DD102B4DD69354D12DE5A83184863278B17FE7`. Only the CLI payload is retained.
  veraPDF is distributed under GPL-3.0 and MPL-2.0.

To upgrade a runtime, change its version, immutable URL and expected hash in
`build.py` or the shared veraPDF manifest in the same commit. Download from the
official publisher, verify the publisher's signature where available, run the
offline smoke below, and review the packaged license files. Never replace a
hash without documenting the corresponding upstream release.

## Build steps

```cmd
:: From the repo root on a Windows machine
cd installers\windows
python build.py
:: Then open printops.iss in Inno Setup Compiler and click Build → Compile
:: (or invoke ISCC.exe directly:)
"C:\Program Files (x86)\Inno Setup 6\ISCC.exe" printops.iss
```

The lightweight CI receipt check does not assemble the installer:

```cmd
python build.py --verify-runtime-only
```

After a full build, disconnect the machine from the network and run:

```cmd
build\staging\runtime\weasyprint\dist\weasyprint.exe --version
build\staging\runtime\java\bin\java.exe -version
build\staging\runtime\verapdf\verapdf.bat --version
```

The expected versions are respectively `69.0`, `21.0.10` and `1.30.3`; no
command may attempt a network connection.

Output: `installers\windows\build\output\printops-windows-setup.exe`

## Unsigned installers

The installer is currently built and published unsigned. Windows SmartScreen
will show "Windows protected your PC" on first run. Click **More info** →
**Run anyway** to proceed. Release artifacts include `SHA256SUMS.txt` and
`WINDOWS_INSTALLER_UNSIGNED.txt` so operators can verify the download and
understand the warning before installing.

## CI build

See `.github/workflows/windows-installer.yml` for the automated build.
The workflow runs on every tag matching `v*` and uploads the installer
as a release asset. All Windows installers are clearly marked unsigned until
the project adopts a practical code-signing provider.

## Known limitations / open questions

- **VP feature on Windows:** the Virtual Printer needs to bind 322/990/8883
  (privileged ports). Service runs as LocalSystem which can bind these
  ports, but the user's Windows Firewall will prompt on first VP enable.
  Documenting this is TBD.
- **Spoolman:** explicitly NOT bundled in v1. Users who want Spoolman
  install it separately. PrintOps internal-inventory mode is the default
  on Windows.
- **Bundle size:** estimated 250–350MB installed (mostly opencv +
  ffmpeg + matplotlib). Acceptable for a v1; can investigate slimming
  later if users complain.
- **Updates:** v1 ships as a fresh install / uninstall + install cycle.
  In-place upgrade via the same installer is supported by Inno Setup but
  needs end-to-end testing before we promise it.
- **Receipt scans (#641) read locally:** the OCR path needs the `tesseract`
  program with its `deu` and `eng` language data. The installer stages
  Tesseract 5.5.7 from the `deps-tesseract-5.5.7` release; its SHA-256
  `ef8f6b7996dfded7b51407930e1b1c5ad7e573e7c9a1987e5b76a3e1ef5e403b` is pinned in
  `build.py`. That release is built by `.github/workflows/tesseract-windows.yml`
  from a pinned vcpkg baseline and the pinned `tessdata_fast` revision, and the
  workflow attests the artifact.
  `install-service.bat` points `PRINTOPS_TESSERACT_CMD` at
  `runtime\tesseract\tesseract.exe` and `TESSDATA_PREFIX` at
  `runtime\tesseract\tessdata` — Tesseract reads that variable as the data
  directory itself — so a fresh Windows install can scan receipts like
  the Docker image. The Apache-2.0 text and the notice live in
  `runtime\tesseract\licenses\` (`installers/windows/vendor/tesseract/`),
  because the bundle is linked statically and its recipients are recipients of
  Leptonica, ICU and the rest too; a bundle built by the workflow carries those
  notices itself. Rebuilding the bundle means re-running that workflow,
  taking its SHA-256 from the job summary and updating `TESSERACT_SHA256`.
