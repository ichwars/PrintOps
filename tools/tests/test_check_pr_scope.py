import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

CHECK = Path(__file__).resolve().parents[1] / "check_pr_scope.py"
RELEASE = "## [1.2.8.5] - 2026-11-28\n\n- Published change.\n"


class PRScopeTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repository = Path(temporary.name)
        self.git("init", "-q")
        self.git("config", "user.name", "PrintOps tests")
        self.git("config", "user.email", "tests@example.invalid")
        self.write("CHANGELOG.md", "# Changelog\n\n" + RELEASE)
        self.write("README.md", "# PrintOps\n\n[Pre-existing broken link](missing.md)\n")
        self.write("docs/warehouse.md", "# Warehouse\n\n## Wareneingänge\n")
        self.write("backend/route.py", "pass\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Baseline")
        self.base = self.git("rev-parse", "HEAD").strip()

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repository, text=True)

    def write(self, name, content):
        path = self.repository / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def evaluate(self, command):
        self.git("add", "-A")
        if self.git("diff", "--cached", "--name-only"):
            self.git("commit", "-qm", "Candidate")
        return subprocess.run(
            [sys.executable, str(CHECK), command, self.base, "HEAD"],
            cwd=self.repository,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_editorial_pr_checks_changelog_and_new_links(self):
        self.write("CHANGELOG.md", "# Changelog\n\n" + RELEASE + "\n[Guide](docs/warehouse.md#wareneingänge)\n")
        self.assertEqual(self.evaluate("profile").stdout.strip(), "docs")
        result = self.evaluate("docs")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_regular_document_is_eligible_and_only_new_links_are_checked(self):
        path = self.repository / "README.md"
        path.write_text(path.read_text() + "\n[Guide](docs/warehouse.md)\n", encoding="utf-8")
        self.assertEqual(self.evaluate("profile").stdout.strip(), "docs")
        result = self.evaluate("docs")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_broken_anchor_fails_the_editorial_check(self):
        self.write("docs/new.md", "# New\n\n[Guide](warehouse.md#not-a-heading)\n")
        result = self.evaluate("docs")
        self.assertIn("unknown heading anchor", result.stdout)

    def test_repository_root_is_a_valid_relative_target(self):
        self.write("docs/new.md", "# New\n\n[Repository root](../)\n")
        result = self.evaluate("docs")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_code_examples_are_ignored_and_links_outside_code_are_checked(self):
        path = "docs/example.md"
        self.write(path, "# Example\n\n```markdown\nOriginal code\n```\n")
        self.evaluate("docs")
        self.base = self.git("rev-parse", "HEAD").strip()
        self.write(
            path,
            "# Example\n\n```markdown\n[Literal block](missing.md)\n```\n\n"
            "``[Literal inline](missing.md)`` and [`actual link`](warehouse.md)\n",
        )
        result = self.evaluate("docs")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        with (self.repository / path).open("a", encoding="utf-8") as target:
            target.write("\n[Broken link outside code](also-missing.md)\n")
        result = self.evaluate("docs")
        self.assertEqual(result.returncode, 1)
        self.assertIn("also-missing.md", result.stdout)
        self.assertEqual(result.returncode, 1)

    def test_empty_unreleased_fails_the_editorial_check(self):
        self.write("CHANGELOG.md", "# Changelog\n\n## Unreleased\n\n### Changes\n\n" + RELEASE)
        result = self.evaluate("docs")
        self.assertEqual(result.returncode, 1)
        self.assertIn("omit the Unreleased section", result.stdout)

    def test_doc_combined_with_code_or_infrastructure_needs_full_checks(self):
        self.write("README.md", "# Edited\n")
        for path in (
            "backend/route.py",
            "backend/migrations/new.py",
            "requirements.lock.txt",
            "Dockerfile",
            ".github/workflows/ci.yml",
            "tools/security-maintenance-prompt.md",
            "docs/release-security.md",
        ):
            with self.subTest(path=path):
                self.write(path, "changed\n")
                self.assertEqual(self.evaluate("profile").stdout.strip(), "full")
                self.git("reset", "--hard", self.base)
                self.write("README.md", "# Edited\n")

    def test_moving_app_content_to_docs_requires_full_checks(self):
        self.git("mv", "backend/route.py", "docs/moved.md")
        self.assertEqual(self.evaluate("profile").stdout.strip(), "full")

    def test_an_added_symlink_cannot_use_the_docs_profile(self):
        (self.repository / "docs/alias.md").symlink_to("../README.md")
        self.assertEqual(self.evaluate("profile").stdout.strip(), "full")

    def test_an_empty_diff_needs_full_checks(self):
        self.assertEqual(self.evaluate("profile").stdout.strip(), "full")
