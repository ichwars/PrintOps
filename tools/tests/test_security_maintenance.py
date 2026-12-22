"""Verify read-only requests, trusted report fields, and fail-closed errors."""

import fcntl
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import run_security_maintenance as maintenance


class MaintenanceTests(unittest.TestCase):
    def test_fork_origin_is_rejected_before_github_access(self):
        repo = Path("/authorized/repo")
        with (
            patch.object(maintenance.shutil, "which", return_value="tool"),
            patch.object(
                maintenance, "command", side_effect=[str(repo), "https://github.com/other/PrintOps.git"]
            ) as command,
        ):
            with self.assertRaisesRegex(ValueError, "authorized PrintOps"):
                maintenance.preflight(repo)
            self.assertEqual(command.call_count, 2)

    def test_github_requests_use_get_and_pagination(self):
        repo = Path("/authorized/repo")
        with patch.object(maintenance, "command", return_value='[[{"number": 42}]]') as command:
            self.assertEqual(maintenance.github_items(repo, "dependabot/alerts?state=open"), [{"number": 42}])
        command.assert_called_once_with(
            "gh",
            "api",
            "--method",
            "GET",
            "repos/ichwars/PrintOps/dependabot/alerts?state=open",
            "--paginate",
            "--slurp",
            cwd=repo,
        )

    def test_wrong_response_shape_does_not_count_as_empty(self):
        with (
            patch.object(maintenance, "github", return_value=[{}]),
            self.assertRaisesRegex(ValueError, "Invalid list"),
        ):
            maintenance.github_items(Path("."), "dependabot/alerts?state=open")

    def test_report_contains_only_trusted_fields(self):
        sha = "a" * 40
        entry = {
            "id": 13,
            "path": ".github/workflows/ci.yml",
            "head_sha": sha,
            "head_branch": "main",
            "event": "push",
            "status": "completed",
            "conclusion": "success",
        }
        pages = [
            [{"object": {"sha": sha}}],
            [[{"number": 7, "title": "UNTRUSTED_ALERT_TEXT"}], [{"number": 8}]],
            [[{"number": 9, "description": "UNTRUSTED_ALERT_BODY"}]],
            [[{"number": 10, "body": "UNTRUSTED_ISSUE_BODY"}]],
            [
                {
                    "workflow_runs": [
                        entry,
                        {**entry, "run_attempt": 2, "conclusion": "failure"},
                        {**entry, "id": 14, "head_sha": "b" * 40},
                    ]
                }
            ],
        ]
        with patch.object(maintenance, "preflight"), patch.object(maintenance, "github", side_effect=pages):
            report = maintenance.collect_report(Path("."))
        self.assertIn(f"`{sha}`", report)
        self.assertIn("/security/dependabot/8", report)
        self.assertIn("/security/code-scanning/9", report)
        self.assertIn("/issues/10", report)
        self.assertIn("/actions/runs/13) · fehlgeschlagen oder abgebrochen", report)
        self.assertNotIn("/actions/runs/14", report)
        self.assertNotIn("UNTRUSTED", report)

    def test_parallel_run_is_rejected_without_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            with (state / "run.lock").open("a") as lock, patch.object(maintenance, "collect_report") as report:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaisesRegex(ValueError, "already running"):
                    maintenance.run(state, state)
                report.assert_not_called()

    def test_collection_error_does_not_emit_empty_success_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            with (
                patch.object(maintenance, "collect_report", side_effect=ValueError("API error")),
                self.assertRaisesRegex(ValueError, "API error"),
            ):
                maintenance.run(state, state)
            self.assertEqual(list(state.glob("*/summary.md")), [])

    def test_successful_run_writes_report_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            with patch.object(maintenance, "collect_report", return_value="report"):
                self.assertEqual(maintenance.run(state, state), 0)
            [summary] = state.glob("*/summary.md")
            self.assertEqual(summary.read_text(), "report")
            self.assertEqual(list(summary.parent.iterdir()), [summary])


if __name__ == "__main__":
    unittest.main()
