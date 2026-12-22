import unittest
from unittest.mock import patch

from tools import check_release_readiness
from tools.check_release_readiness import RELEASE_BUILDS, REQUIRED, require_successful_runs


class ReleaseReadinessTests(unittest.TestCase):
    def runs(self):
        return [
            {
                "id": index + 1,
                "path": path,
                "head_sha": "abc",
                "head_branch": "main",
                "event": "workflow_dispatch" if path in RELEASE_BUILDS else "push",
                "display_title": "build v1.2.8.1" if path in RELEASE_BUILDS else "Main checks",
                "status": "completed",
                "conclusion": "success",
            }
            for index, path in enumerate(sorted(REQUIRED))
        ]

    def test_all_exact_commit_checks_allow_promotion(self):
        require_successful_runs(self.runs(), "abc", "v1.2.8.1")

    def test_windows_or_attestation_failure_prevents_promotion(self):
        for path in (".github/workflows/windows-installer.yml", ".github/workflows/release-container.yml"):
            runs = self.runs()
            next(run for run in runs if run["path"] == path)["conclusion"] = "failure"
            with self.subTest(path=path), self.assertRaises(ValueError):
                require_successful_runs(runs, "abc", "v1.2.8.1")

    def test_missing_pending_or_other_commit_checks_do_not_count(self):
        for change in ("missing", "pending", "wrong_sha"):
            runs = self.runs()
            if change == "missing":
                runs.pop()
            elif change == "pending":
                runs[0]["status"] = "in_progress"
            else:
                runs[0]["head_sha"] = "other"
            with self.subTest(change=change), self.assertRaises(ValueError):
                require_successful_runs(runs, "abc", "v1.2.8.1")

    def test_newer_failed_attempt_cannot_use_an_older_success(self):
        runs = self.runs()
        runs.append({**runs[0], "run_attempt": 2, "conclusion": "failure"})
        with self.assertRaises(ValueError):
            require_successful_runs(runs, "abc", "v1.2.8.1")

    def test_preview_other_tag_or_non_main_runs_cannot_authorize_promotion(self):
        for change in (
            {"event": "push", "head_branch": "v1.2.8.1"},
            {"head_branch": "feature"},
            {"display_title": "build v1.2.8.2"},
            {"display_title": "promote v1.2.8.1"},
            {"display_title": "Windows installer preview"},
        ):
            for path in RELEASE_BUILDS:
                runs = self.runs()
                next(run for run in runs if run["path"] == path).update(change)
                with self.subTest(path=path, change=change), self.assertRaises(ValueError):
                    require_successful_runs(runs, "abc", "v1.2.8.1")

    def test_promotion_run_does_not_replace_build_evidence(self):
        runs = self.runs()
        build = next(run for run in runs if run["path"] == ".github/workflows/release-container.yml")
        runs.append({**build, "id": 50, "display_title": "promote v1.2.8.1", "status": "in_progress"})
        require_successful_runs(runs, "abc", "v1.2.8.1")

    def test_change_in_tag_target_blocks_promotion_before_workflow_lookup(self):
        replies = [
            [{"draft": False, "prerelease": False}],
            [{"tag_name": "v1.2.8.1"}],
            [{"object": {"type": "commit", "sha": "b" * 40}}],
        ]
        with patch.object(check_release_readiness, "api", side_effect=replies) as api:
            with self.assertRaisesRegex(ValueError, "no longer matches the workflow commit"):
                check_release_readiness.main(["v1.2.8.1", "--expected-sha", "a" * 40])
            self.assertEqual(api.call_count, 3)


if __name__ == "__main__":
    unittest.main()
