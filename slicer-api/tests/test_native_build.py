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
COMPOSE = SCRIPT.parent / "docker-compose.yml"

# The wrapper commit whose /slice route parses ``filamentMap`` (#4074/#729) and
# ``nozzleVolumeType`` (#438, E3D High Flow). PrintOps sends both; an older pin
# drops them silently, so the pin is part of the slice contract.
WRAPPER_COMMIT = "631215737a02364eaef35172d80bfd2b548d1d1e"
WRAPPER_SHA256 = "c97d4048ed5ec233a309e5dc2a33f2625bf66398156f2f742f1d0f34a5535ea6"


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
        self.assertTrue(asset["url"].startswith("https://github.com/OrcaSlicer/OrcaSlicer/releases/download/v2.5.3/"))
        self.assertTrue(asset["url"].endswith("Ubuntu2404_aarch64_V2.5.3.AppImage"))
        self.assertEqual(asset["sha256"], "c81ccb6553e92d138d3a67e887029cf82f7f68c44df7a6c9fea9eb0675f53810")

    def test_official_amd_asset_and_machine_selected_together(self):
        asset = self.build.engine_asset("amd64")
        self.assertEqual(asset["machine"], 62)
        self.assertTrue(asset["url"].endswith("Ubuntu2404_V2.5.3.AppImage"))
        self.assertEqual(asset["sha256"], "9f267beb0d6264d0326c888616d2a5a81461acb847de1c44a5a3178b3049b89a")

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

    def test_the_pin_carries_the_filament_map_and_nozzle_flow_fields(self):
        spec = importlib.util.spec_from_file_location("native_build_pin", SCRIPT)
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        self.assertEqual(
            build.WRAPPER_COMMIT,
            WRAPPER_COMMIT,
            "the wrapper pin predates filamentMap/nozzleVolumeType; the slice would be cut for the wrong side or flow",
        )
        self.assertEqual(build.WRAPPER_SHA256, WRAPPER_SHA256)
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
        self.assertIn(WRAPPER_COMMIT, readme)
        self.assertIn(WRAPPER_SHA256, readme)
        self.assertIn("filamentMap", readme)
        self.assertIn("nozzleVolumeType", readme)
        self.assertNotIn("4c05506e40a0057db33234837db164143cbf3ad3", readme)
        self.assertIsNotNone(re.search(r"`--filament-map`", readme))

    def test_the_default_images_are_pinned_by_digest_and_documented(self):
        compose = COMPOSE.read_text()
        readme = README.read_text()
        for service in ("orca-slicer-api", "bambu-studio-api"):
            match = re.search(rf"ghcr\.io/maziggy/{service}:\$\{{SIDECAR_TAG:-([^}}]+)\}}", compose)
            self.assertIsNotNone(match, f"{service} is not pinned")
            reference = match[1]
            # A mutable tag may be republished; the digest is the pin.
            self.assertRegex(reference, r"^[a-z]+@sha256:[0-9a-f]{64}$", service)
            self.assertIn(reference, readme, f"the {service} pin is not documented")
        # The images must be new enough to parse the nozzle flow (#438).
        self.assertIn("nozzleVolumeType", readme)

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

    def test_printops_sends_the_nozzle_flow_per_extruder(self):
        add_flows = self._backend_function("_add_nozzle_volume_type")
        data: dict[str, str] = {}
        add_flows(data, ["High Flow", "Standard"])
        self.assertEqual(data, {"nozzleVolumeType": "High Flow,Standard"})

    def test_no_flow_keeps_the_slice_request_unchanged(self):
        add_flows = self._backend_function("_add_nozzle_volume_type")
        for flows in (None, []):
            data: dict[str, str] = {}
            add_flows(data, flows)
            self.assertEqual(data, {})


if __name__ == "__main__":
    unittest.main()
