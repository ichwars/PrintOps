import shlex
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
INSTALLER = ROOT / "spoolbuddy/install/install.sh"


def installer_function(name: str, required: bool = True) -> str:
    source = INSTALLER.read_text(encoding="utf-8")
    try:
        start = source.index(f"{name}() {{")
        end = source.index("\n}\n", start) + 3
    except ValueError:
        if required:
            raise
        return ""
    return source[start:end]


def run_bash(script: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=5)
    except subprocess.TimeoutExpired:
        pytest.fail("installer function timed out")


def run_create_env(tmp_path: Path, existing: str | None, url: str, key: str) -> str:
    spoolbuddy_dir = tmp_path / "spoolbuddy"
    spoolbuddy_dir.mkdir()
    env_file = spoolbuddy_dir / ".env"
    if existing is not None:
        env_file.write_text(existing, encoding="utf-8")

    result = run_bash(f"""
{installer_function("create_spoolbuddy_env")}
info() {{ :; }}
success() {{ :; }}
chown() {{ :; }}
chgrp() {{ :; }}
INSTALL_PATH={shlex.quote(str(tmp_path))}
SPOOLBUDDY_SERVICE_USER=spoolbuddy
PRINTOPS_URL={shlex.quote(url)}
API_KEY={shlex.quote(key)}
create_spoolbuddy_env
""")
    assert result.returncode == 0, result.stderr
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o640
    assert list(spoolbuddy_dir.glob(".env.*")) == []
    return env_file.read_text(encoding="utf-8")


def test_rerun_preserves_operator_settings_and_special_characters(tmp_path: Path) -> None:
    existing = """# Operator comment
SPOOLBUDDY_BACKEND_URL=https://old.example
SPOOLBUDDY_API_KEY=old-key
SPOOLBUDDY_DEVICE_ID=device-123
SPOOLBUDDY_HOSTNAME=lab-pi
SPOOLBUDDY_ALLOWED_BACKEND_URLS="https://one.example https://two.example/a&b"
# Operator selected bus zero
SPOOLBUDDY_I2C_BUS=0
OPERATOR_SETTING=keep/$&|"'
"""
    key = "bb_/&|\\n\"'$HOME"

    result = run_create_env(tmp_path, existing, "https://new.example/base", key)

    assert "SPOOLBUDDY_BACKEND_URL=https://new.example/base" in result.splitlines()
    assert f"SPOOLBUDDY_API_KEY={key}" in result.splitlines()
    assert "SPOOLBUDDY_I2C_BUS=0" in result.splitlines()
    for line in existing.splitlines():
        if not line.startswith(("SPOOLBUDDY_BACKEND_URL=", "SPOOLBUDDY_API_KEY=")):
            assert line in result.splitlines()


def test_rerun_without_new_values_keeps_existing_url_and_key(tmp_path: Path) -> None:
    existing = """# Keep this file
SPOOLBUDDY_BACKEND_URL=https://printops.example
SPOOLBUDDY_API_KEY=existing-key
SPOOLBUDDY_DEVICE_ID=device-123
SPOOLBUDDY_I2C_BUS=1
"""

    assert run_create_env(tmp_path, existing, "", "") == existing


def test_new_env_file_keeps_installer_defaults(tmp_path: Path) -> None:
    result = run_create_env(tmp_path, None, "https://printops.example", "new-key")

    assert "# SpoolBuddy Configuration" in result
    assert "SPOOLBUDDY_BACKEND_URL=https://printops.example" in result.splitlines()
    assert "SPOOLBUDDY_API_KEY=new-key" in result.splitlines()
    assert "SPOOLBUDDY_I2C_BUS=1" in result.splitlines()


@pytest.mark.parametrize(
    "url",
    [
        "https://printops.example",
        "http://localhost:8000",
        "http://localhost.:8000",
        "http://127.0.0.2:8000",
        "http://[::1]:8000",
    ],
)
def test_installer_accepts_daemon_compatible_urls(url: str) -> None:
    result = run_bash(f"""
{installer_function("validate_printops_url")}
error() {{ printf '%s\n' "$1" >&2; exit 1; }}
validate_printops_url {shlex.quote(url)}
""")
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "url",
    [
        "http://192.168.1.100:8000",
        "http://printops.example",
        "http://127.0.0.1.example",
        "http://[::2]:8000",
        "https://user:secret@printops.example",
        "ftp://printops.example",
    ],
)
def test_installer_rejects_daemon_incompatible_urls(url: str) -> None:
    result = run_bash(f"""
{installer_function("validate_printops_url")}
error() {{ printf '%s\n' "$1" >&2; exit 1; }}
validate_printops_url {shlex.quote(url)}
""")
    assert result.returncode != 0


def test_invalid_argument_url_stops_during_argument_parsing() -> None:
    result = run_bash(f"""
{installer_function("validate_printops_url", required=False)}
{installer_function("parse_args")}
error() {{ printf '%s\n' "$1" >&2; exit 1; }}
parse_args --mode spoolbuddy --printops-url http://192.168.1.100:8000 --api-key key --yes
""")

    assert result.returncode != 0
    assert "HTTPS" in result.stderr
    assert "127.0.0.0/8" in result.stderr


def run_gather_config(tmp_path: Path, mode: str) -> subprocess.CompletedProcess[str]:
    return run_bash(f"""
{installer_function("validate_printops_url", required=False)}
{installer_function("gather_config")}
info() {{ :; }}
warn() {{ :; }}
error() {{ printf '%s\n' "$1" >&2; exit 1; }}
resolve_install_path() {{ printf '%s\n' "$1"; }}
normalize_github_repo_url() {{ printf '%s\n' "$1"; }}
prompt() {{ printf -v "$3" '%s' "$2"; }}
prompt_yes_no() {{ return 0; }}
INSTALL_MODE={mode}
INSTALL_PATH={shlex.quote(str(tmp_path))}
INSTALL_REPO=""
INSTALL_REF=""
DETECTED_INSTALLER_REF=""
GITHUB_REPO=https://github.com/ichwars/PrintOps.git
PRINTOPS_URL=""
API_KEY=""
PRINTOPS_PORT=8000
NON_INTERACTIVE=true
gather_config
printf 'RESULT_URL=%s\nRESULT_KEY=%s\n' "$PRINTOPS_URL" "$API_KEY"
""")


def test_unattended_gather_reuses_existing_url_and_key(tmp_path: Path) -> None:
    spoolbuddy_dir = tmp_path / "spoolbuddy"
    spoolbuddy_dir.mkdir()
    (spoolbuddy_dir / ".env").write_text(
        "SPOOLBUDDY_BACKEND_URL=https://existing.example\nSPOOLBUDDY_API_KEY=existing-key\n",
        encoding="utf-8",
    )

    result = run_gather_config(tmp_path, "spoolbuddy")

    assert result.returncode == 0, result.stderr
    assert "RESULT_URL=https://existing.example" in result.stdout
    assert "RESULT_KEY=existing-key" in result.stdout


def test_full_mode_validates_its_loopback_url(tmp_path: Path) -> None:
    result = run_gather_config(tmp_path, "full")

    assert result.returncode == 0, result.stderr
    assert "RESULT_URL=http://localhost:8000" in result.stdout


def test_usage_examples_require_https_for_remote_backends() -> None:
    source = INSTALLER.read_text(encoding="utf-8")

    assert "http://192.168.1.100:8000" not in source
    assert source.count("--printops-url https://printops.example") == 2
