import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "pytest_retry.sh"


@unittest.skipUnless(importlib.util.find_spec("pytest_split") is not None, "pytest-split is not installed")
class PytestRetryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.reports = self.root / "reports"
        self.env = os.environ.copy()
        self.env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + self.env.get("PATH", "")
        self.env.pop("PYTEST_ADDOPTS", None)

    def write(self, name, content):
        (self.root / name).write_text(content, encoding="utf-8")

    def run_retry(self, *args):
        return subprocess.run(
            [str(SCRIPT), "1", "1", str(self.reports), *args],
            cwd=self.root,
            env=self.env,
            text=True,
            capture_output=True,
            check=False,
        )

    def write_flaky_tests(self):
        self.write(
            "test_sample.py",
            """from pathlib import Path


def test_flaky():
    with Path("calls.log").open("a") as stream:
        stream.write("flaky\\n")
    marker = Path("failed-once")
    if not marker.exists():
        marker.write_text("yes")
        raise AssertionError("first attempt")


def test_stable():
    with Path("calls.log").open("a") as stream:
        stream.write("stable\\n")
""",
        )

    def assert_flaky_retry(self, result):
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        calls = (self.root / "calls.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual(calls.count("flaky"), 2)
        self.assertEqual(calls.count("stable"), 1)
        self.assertIn(
            "::warning title=Flaky test::test_sample.py::test_flaky failed once and passed on the second attempt",
            result.stdout,
        )
        self.assertNotIn("::error::", output)

    def test_all_green_runs_once_without_annotations(self):
        self.write(
            "test_sample.py",
            """from pathlib import Path


def test_ok():
    with Path("calls.log").open("a") as stream:
        stream.write("ok\\n")
""",
        )
        result = self.run_retry("test_sample.py")
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        self.assertEqual((self.root / "calls.log").read_text(encoding="utf-8").splitlines(), ["ok"])
        self.assertNotIn("::warning", output)
        self.assertNotIn("::error::", output)
        self.assertTrue((self.reports / "first.xml").is_file())
        self.assertFalse((self.reports / "retry.xml").exists())

    def test_flaky_test_is_retried_alone_and_reported(self):
        self.write_flaky_tests()
        self.assert_flaky_retry(self.run_retry("test_sample.py"))

    def test_flaky_test_is_retried_with_xdist(self):
        self.write_flaky_tests()
        self.assert_flaky_retry(self.run_retry("-n", "2", "test_sample.py"))

    def test_persistent_failure_returns_one_without_warning(self):
        self.write(
            "test_sample.py",
            """from pathlib import Path


def test_always():
    with Path("calls.log").open("a") as stream:
        stream.write("always\\n")
    raise AssertionError("still broken")
""",
        )
        result = self.run_retry("test_sample.py")
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 1, output)
        self.assertEqual((self.root / "calls.log").read_text(encoding="utf-8").splitlines(), ["always", "always"])
        self.assertNotIn("::warning", output)
        self.assertEqual(output.count("::error::"), 1)
        self.assertIn("failed twice", output)

    def test_collection_error_does_not_end_green(self):
        self.write("test_broken.py", "raise RuntimeError('collection failed')\n")
        result = self.run_retry("test_broken.py")
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertNotIn("::warning", output)


if __name__ == "__main__":
    unittest.main()
