import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
NEW_MAPPING = '"${PORT:-8000}:${PORT:-8000}"'


def run_installer_sed(compose: str, tmp_path: Path) -> str:
    installer = (ROOT / "install/docker-install.sh").read_text(encoding="utf-8")
    function = installer.split("customize_compose() {", 1)[1].split("\n}", 1)[0]
    expressions = re.findall(r"^\s*-e '([^']+)'", function, re.MULTILINE)
    assert expressions

    compose_path = tmp_path / "docker-compose.yml"
    compose_path.write_text(compose, encoding="utf-8")
    command = ["sed", "-i.bak"]
    for expression in expressions:
        command.extend(["-e", expression])
    command.append(str(compose_path))
    subprocess.run(command, check=True, capture_output=True, text=True)
    return compose_path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "mapping_line",
    [
        f"    #  - {NEW_MAPPING}",
        f"      - {NEW_MAPPING}",
        '    #  - "${PORT:-8000}:8000"',
        '      - "${PORT:-8000}:8000"',
    ],
)
def test_macos_installer_rewrites_old_and_new_port_mappings(mapping_line: str, tmp_path: Path) -> None:
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    lines = compose.splitlines()
    mapping_indexes = [index for index, line in enumerate(lines) if '- "${PORT:-8000}:' in line]
    assert len(mapping_indexes) == 1
    lines[mapping_indexes[0]] = mapping_line

    result = run_installer_sed("\n".join(lines) + "\n", tmp_path)

    assert f"      - {NEW_MAPPING}" in result.splitlines()
    assert "    ports:" in result.splitlines()
    assert "#    network_mode: host" in result.splitlines()
    assert ':8000"' not in result
