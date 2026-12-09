"""Verify the installer icon against the approved PrintOps favicon."""

from pathlib import Path

from PIL import Image, ImageChops

INSTALLER = Path(__file__).resolve().parents[1]
FAVICON = INSTALLER.parents[1] / "frontend" / "public" / "img" / "favicon.png"


def test_installer_icon_has_the_printops_mark_at_all_supported_sizes():
    sizes = {(edge, edge) for edge in (16, 32, 48, 64, 128, 256)}
    with Image.open(FAVICON) as favicon, Image.open(INSTALLER / "printops.ico") as icon:
        assert icon.ico.sizes() == sizes
        for size in sizes:
            expected = favicon.convert("RGBA").resize(size, Image.Resampling.LANCZOS)
            embedded = icon.ico.getimage(size).convert("RGBA")
            assert ImageChops.difference(embedded, expected).getbbox(alpha_only=False) is None, size


def test_installer_uses_the_printops_icon_for_setup_and_all_shortcuts():
    script = (INSTALLER / "printops.iss").read_text(encoding="utf-8")
    assert "SetupIconFile=printops.ico" in script
    assert r"UninstallDisplayIcon={app}\printops.ico" in script
    assert 'Source: "printops.ico"; DestDir: "{app}"' in script
    shortcuts = script.split("[Icons]\n", 1)[1].split("\n[Run]", 1)[0].splitlines()
    shortcuts = [line for line in shortcuts if line.startswith("Name:")]
    assert shortcuts
    for shortcut in shortcuts:
        assert r'IconFilename: "{app}\printops.ico"' in shortcut
