@echo off
REM Register PrintOps as a Windows service via NSSM.
REM
REM Called from Inno Setup's [Run] section. Arguments:
REM   %1 = install dir (e.g. C:\Program Files\PrintOps)
REM   %2 = data dir   (e.g. C:\ProgramData\PrintOps)
REM   %3 = port       (e.g. 8000)
REM
REM If the service already exists (re-install / upgrade), remove and
REM re-create it so config changes from this build apply.

setlocal

set "INSTALL_DIR=%~1"
set "DATA_ROOT=%~2"
set "PORT=%~3"

set "NSSM=%INSTALL_DIR%\bin\nssm.exe"
set "PYTHON=%INSTALL_DIR%\python\python.exe"
set "APP_DIR=%INSTALL_DIR%\app"
set "BIN_DIR=%INSTALL_DIR%\bin"
set "JAVA_DIR=%INSTALL_DIR%\runtime\java\bin"
set "VERAPDF_CLI=%INSTALL_DIR%\runtime\verapdf\verapdf.bat"
set "WEASYPRINT_CLI=%INSTALL_DIR%\runtime\weasyprint\dist\weasyprint.exe"
set "WEASYPRINT_DIR=%INSTALL_DIR%\runtime\weasyprint\dist"
set "WEASYPRINT_INTERNAL_DIR=%WEASYPRINT_DIR%\_internal"
set "TESSERACT_DIR=%INSTALL_DIR%\runtime\tesseract"
set "TESSERACT_CMD=%TESSERACT_DIR%\tesseract.exe"
set "TESSERACT_TESSDATA=%TESSERACT_DIR%\tessdata"
set "DATA_DIR=%DATA_ROOT%\data"
set "LOG_DIR=%DATA_ROOT%\logs"

REM Stop and remove any previous registration. Errors are non-fatal —
REM "service not found" returns non-zero and we want to proceed.
"%NSSM%" stop PrintOps 2>nul
"%NSSM%" remove PrintOps confirm 2>nul

REM Register the service. NSSM wraps uvicorn so Windows treats it as a
REM proper service (autostart, recovery, supervised restart).
REM --loop asyncio required: uvloop can truncate VP FTP uploads (#1896).
"%NSSM%" install PrintOps "%PYTHON%" "-m uvicorn backend.app.main:app --host 0.0.0.0 --port %PORT% --loop asyncio"
if errorlevel 1 (
    echo [install-service] nssm install failed
    exit /b 1
)

REM Service configuration
"%NSSM%" set PrintOps AppDirectory "%APP_DIR%"
"%NSSM%" set PrintOps DisplayName "PrintOps"
"%NSSM%" set PrintOps Description "PrintOps — local-first Bambu Lab printer manager"
"%NSSM%" set PrintOps Start SERVICE_AUTO_START

REM Environment: point DATA_DIR + LOG_DIR at ProgramData, prepend our
REM bin/ to PATH so ffmpeg/ffprobe are found by the shutil.which() lookup
REM in backend/app/services/layer_timelapse.py.
"%NSSM%" set PrintOps AppEnvironmentExtra ^
    "DATA_DIR=%DATA_DIR%" ^
    "LOG_DIR=%LOG_DIR%" ^
    "PRINTOPS_SETUP_CODE_FILE=%SystemRoot%\System32\config\systemprofile\PrintOps\.setup-code" ^
    "PORT=%PORT%" ^
    "VERAPDF_CLI=%VERAPDF_CLI%" ^
    "WEASYPRINT_CLI=%WEASYPRINT_CLI%" ^
    "PRINTOPS_TESSERACT_CMD=%TESSERACT_CMD%" ^
    "TESSDATA_PREFIX=%TESSERACT_TESSDATA%" ^
    "PATH=%BIN_DIR%;%TESSERACT_DIR%;%JAVA_DIR%;%WEASYPRINT_DIR%;%WEASYPRINT_INTERNAL_DIR%;%PATH%"

REM Stdout / stderr capture. Rotate at 10MB.
"%NSSM%" set PrintOps AppStdout "%LOG_DIR%\service-stdout.log"
"%NSSM%" set PrintOps AppStderr "%LOG_DIR%\service-stderr.log"
"%NSSM%" set PrintOps AppRotateFiles 1
"%NSSM%" set PrintOps AppRotateOnline 1
"%NSSM%" set PrintOps AppRotateBytes 10485760

REM Run as LocalSystem (default). Required for binding 322/990/8883 if
REM the user later enables the Virtual Printer feature. Most non-VP
REM workloads would work as a less-privileged account, but service
REM identity changes are disruptive — pick the broader one once.

REM Start the service. If it fails to start, NSSM exits non-zero and
REM Inno Setup will surface this to the user.
"%NSSM%" start PrintOps
if errorlevel 1 (
    echo [install-service] nssm start failed — check %LOG_DIR%\service-stderr.log
    exit /b 1
)

echo [install-service] PrintOps service registered and started on port %PORT%
endlocal
exit /b 0
