"""Integrity/architecture boundaries for the native image build (no network)."""

import ast
import hashlib
import importlib.util
import re
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
SCRIPT = Path(__file__).resolve().parents[1] / "native_build.py"
README = SCRIPT.parent / "README.md"
SLICER_API = REPO / "backend" / "app" / "services" / "slicer_api.py"

# The wrapper commit whose /slice route parses ``filamentMap`` and forwards it
# as ``--filament-map`` with ``--filament-map-mode Manual``. PrintOps sends
# that field for a planned filament map (#4074/#729); an older pin drops it
# silently, so the pin is part of the slice contract.
FILAMENT_MAP_COMMIT = "6ba12014216e39325e2f87fe51d728fa798d9118"
FILAMENT_MAP_SHA256 = "3682e45eac2acb544f31ec077c0f44af4aebed36fe1876c0ca2c6e8bb71a4964"


class NativeBuildTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(SCRIPT.exists(), "native build integrity helper is missing")
        spec = importlib.util.spec_from_file_location("native_build", SCRIPT)
        self.build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.build)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def elf(self, machine, *, bits=2, endian=1):
        content = bytearray(64)
        content[:6] = b"\x7fELF" + bytes([bits, endian])
        struct.pack_into("<H", content, 18, machine)
        path = self.root / "engine"
        path.write_bytes(content)
        return path

    def test_official_arm_asset_and_machine_selected_together(self):
        asset = self.build.engine_asset("arm64")
        self.assertEqual(asset["machine"], 183)
        self.assertTrue(asset["url"].startswith("https://github.com/OrcaSlicer/OrcaSlicer/releases/download/v2.4.2/"))
        self.assertTrue(asset["url"].endswith("Ubuntu2404_aarch64_V2.4.2.AppImage"))
        self.assertEqual(asset["sha256"], "e1a07275a25f176626c55a5df39e91bc4476d8c28ee4a3192ff758e29dd5c3ba")

    def test_official_amd_asset_and_machine_selected_together(self):
        asset = self.build.engine_asset("amd64")
        self.assertEqual(asset["machine"], 62)
        self.assertTrue(asset["url"].endswith("Ubuntu2404_V2.4.2.AppImage"))
        self.assertEqual(asset["sha256"], "d12fb8c8eac1aecd2dfb6377acd48f994f8fa439ed5292fa532dd82880f029fd")

    def test_unknown_architecture_rejected_before_download(self):
        with patch.object(self.build, "download_verified") as download:
            with self.assertRaisesRegex(ValueError, "Unsupported architecture"):
                self.build.install_engine("arm", self.root)
            download.assert_not_called()

    def test_native_elf_accepted_on_each_supported_architecture(self):
        for arch, machine in [("arm64", 183), ("amd64", 62)]:
            self.build.verify_elf(self.elf(machine), arch)

    def test_foreign_elf_rejected(self):
        with self.assertRaisesRegex(ValueError, "ELF architecture mismatch"):
            self.build.verify_elf(self.elf(62), "arm64")

    def test_invalid_elf_class_endianness_and_truncation_rejected(self):
        for bits, endian in [(1, 1), (2, 2)]:
            with self.assertRaises(ValueError):
                self.build.verify_elf(self.elf(183, bits=bits, endian=endian), "arm64")
        path = self.root / "empty"
        path.write_bytes(b"\x7fELF")
        with self.assertRaises(ValueError):
            self.build.verify_elf(path, "arm64")

    def test_download_checks_hash_and_removes_untrusted_content(self):
        import io

        target = self.root / "download"
        with (
            patch.object(self.build.urllib.request, "urlopen", return_value=io.BytesIO(b"corrupt")),
            self.assertRaisesRegex(ValueError, "SHA256 mismatch"),
        ):
            self.build.download_verified("https://example.test/asset", "0" * 64, target)
        self.assertFalse(target.exists())

    def test_download_preserves_verified_content(self):
        import io

        target = self.root / "download"
        with patch.object(self.build.urllib.request, "urlopen", return_value=io.BytesIO(b"correct")):
            self.build.download_verified("https://example.test/asset", hashlib.sha256(b"correct").hexdigest(), target)
        self.assertEqual(target.read_bytes(), b"correct")

    def test_corrupt_engine_never_executes_extraction(self):
        with (
            patch.object(self.build, "download_verified", side_effect=ValueError("SHA256 mismatch")),
            patch.object(self.build.subprocess, "run") as run,
        ):
            with self.assertRaises(ValueError):
                self.build.install_engine("arm64", self.root)
            run.assert_not_called()

    def test_foreign_appimage_never_executes_extraction(self):
        def download(url, sha, target):
            target.write_bytes(self.elf(62).read_bytes())

        with (
            patch.object(self.build, "download_verified", side_effect=download),
            patch.object(self.build.subprocess, "run") as run,
        ):
            with self.assertRaises(ValueError):
                self.build.install_engine("arm64", self.root)
            run.assert_not_called()

    def test_extracted_engine_is_checked_not_just_appimage_runtime(self):
        def download(url, sha, target):
            target.write_bytes(self.elf(183).read_bytes())

        def extract(*args, **kwargs):
            engine = self.root / "squashfs-root/bin/orca-slicer"
            engine.parent.mkdir(parents=True)
            engine.write_bytes(self.elf(62).read_bytes())

        with (
            patch.object(self.build, "download_verified", side_effect=download),
            patch.object(self.build.subprocess, "run", side_effect=extract),
            self.assertRaisesRegex(ValueError, "ELF architecture mismatch"),
        ):
            self.build.install_engine("arm64", self.root)


class SidecarContractTests(unittest.TestCase):
    """The pinned wrapper understands the payload PrintOps sends (offline).

    The pin and the wire format have to agree: a pin without ``filamentMap``
    accepts the request and prints from the slicer's own side, and a payload
    the wrapper cannot parse is a 400 instead of a slice.
    """

    def _backend_function(self, name):
        """One top-level function of the backend slicer client, without imports."""
        module = ast.parse(SLICER_API.read_text())
        for node in module.body:
            if isinstance(node, ast.FunctionDef) and node.name == name:
                namespace = {}
                exec(compile(ast.Module(body=[node], type_ignores=[]), str(SLICER_API), "exec"), namespace)
                return namespace[name]
        self.fail(f"{name} is missing from {SLICER_API}")

    def test_the_pin_carries_the_filament_map_field(self):
        spec = importlib.util.spec_from_file_location("native_build_pin", SCRIPT)
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        self.assertEqual(
            build.WRAPPER_COMMIT,
            FILAMENT_MAP_COMMIT,
            "the wrapper pin predates filamentMap; the planned map would be dropped",
        )
        self.assertEqual(build.WRAPPER_SHA256, FILAMENT_MAP_SHA256)
        self.assertEqual(len(bytes.fromhex(build.WRAPPER_SHA256)), 32)

    def test_the_archive_url_is_the_pinned_commit(self):
        spec = importlib.util.spec_from_file_location("native_build_url", SCRIPT)
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)

        def download(_url, _sha, target):
            target.write_bytes(b"archive")

        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(build, "download_verified", side_effect=download) as verified,
            patch.object(build.subprocess, "run"),
        ):
            build.install_wrapper(Path(temp))
            self.assertFalse((Path(temp) / "wrapper.tar.gz").exists())
        url = verified.call_args.args[0]
        self.assertEqual(url, f"https://codeload.github.com/maziggy/orca-slicer-api/tar.gz/{build.WRAPPER_COMMIT}")
        self.assertEqual(verified.call_args.args[1], build.WRAPPER_SHA256)

    def test_the_readme_documents_the_pin_hash_and_the_field(self):
        readme = README.read_text()
        self.assertIn(FILAMENT_MAP_COMMIT, readme)
        self.assertIn(FILAMENT_MAP_SHA256, readme)
        self.assertIn("filamentMap", readme)
        self.assertNotIn("4c05506e40a0057db33234837db164143cbf3ad3", readme)
        self.assertIsNotNone(re.search(r"`--filament-map`", readme))

    def test_printops_sends_one_1_based_id_per_filament(self):
        add_filament_map = self._backend_function("_add_filament_map")
        data: dict[str, str] = {}
        add_filament_map(data, [1, 2])
        # The wrapper's parseFilamentMap splits on "," and requires [1-9][0-9]*.
        self.assertEqual(data, {"filamentMap": "1,2"})
        for side in data["filamentMap"].split(","):
            self.assertRegex(side, r"^[1-9][0-9]*$")

    def test_no_map_keeps_the_slice_request_unchanged(self):
        add_filament_map = self._backend_function("_add_filament_map")
        for filament_map in (None, []):
            data: dict[str, str] = {}
            add_filament_map(data, filament_map)
            self.assertEqual(data, {})


if __name__ == "__main__":
    unittest.main()
