import json
import subprocess
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from tools import cleanup_ghcr

ROOT = "sha256:" + "a" * 64
NESTED = "sha256:" + "b" * 64
LIVE = "sha256:" + "c" * 64
ORPHAN = "sha256:" + "d" * 64
NEW = "sha256:" + "e" * 64
REFERRER = "sha256:" + "f" * 64
PATH = "users/ichwars/packages/container/printops/versions"


def version(identifier, digest, *, tagged=False, days_old=14):
    timestamp = datetime.now(timezone.utc) - timedelta(days=days_old)
    return {
        "id": identifier,
        "name": digest,
        "created_at": timestamp.isoformat(),
        "updated_at": timestamp.isoformat(),
        "metadata": {"container": {"tags": ["current"] if tagged else []}},
    }


def index(digest):
    return {
        "schemaVersion": 2,
        "mediaType": "application/vnd.oci.image.index.v1+json",
        "manifests": [{"digest": digest}],
    }


def image(**fields):
    return {
        "schemaVersion": 2,
        "mediaType": "application/vnd.oci.image.manifest.v1+json",
        "config": {"digest": "sha256:" + "0" * 64},
        "layers": [],
        **fields,
    }


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.versions = [
            version(1, ROOT, tagged=True),
            version(2, LIVE),
            version(3, ORPHAN),
            version(4, NEW, days_old=1),
            version(5, REFERRER),
        ]
        self.manifests = {
            ROOT: index(NESTED),
            NESTED: index(LIVE),
            LIVE: image(),
            ORPHAN: image(),
            REFERRER: image(subject={"digest": ROOT}),
        }
        registry = patch.object(cleanup_ghcr, "registry_json", side_effect=self.get_document)
        self.registry = registry.start()
        self.addCleanup(registry.stop)

    def get_document(self, connection, path, **headers):
        if path.startswith("/token?"):
            return {"token": "test-registry-token"}
        return self.manifests[path.rsplit("/", 1)[1]]

    def test_only_old_unreferenced_version_is_deleted(self):
        listing = json.dumps([self.versions[:2], self.versions[2:]])
        replies = [listing, listing, json.dumps(self.versions[2]), ""]
        with patch.object(cleanup_ghcr, "package_api", side_effect=replies) as api:
            cleanup_ghcr.cleanup("ichwars", "printops", dry_run=False)
        self.assertEqual(api.call_count, 4)
        api.assert_called_with(f"{PATH}/3", "-X", "DELETE", "--silent")

    def test_dry_run_uses_only_read_access(self):
        with patch.object(cleanup_ghcr, "package_api", return_value=json.dumps([self.versions])) as api:
            cleanup_ghcr.cleanup("ichwars", "printops", dry_run=True)
        api.assert_called_once_with(f"{PATH}?per_page=100", "--paginate", "--slurp")

    def test_manifest_failure_aborts_before_deletion(self):
        self.manifests[NESTED] = {"schemaVersion": 2, "mediaType": "application/vnd.oci.image.index.v1+json"}
        with (
            patch.object(cleanup_ghcr, "package_api", return_value=json.dumps([self.versions])) as api,
            self.assertRaises(ValueError),
        ):
            cleanup_ghcr.cleanup("ichwars", "printops", dry_run=False)
        self.assertEqual(api.call_count, 1)

    def test_changed_tags_abort_before_deletion(self):
        before = json.dumps([self.versions])
        self.versions[2]["metadata"]["container"]["tags"] = ["new-tag"]
        after = json.dumps([self.versions])
        with (
            patch.object(cleanup_ghcr, "package_api", side_effect=[before, after]) as api,
            self.assertRaisesRegex(ValueError, "Tagged versions changed"),
        ):
            cleanup_ghcr.cleanup("ichwars", "printops", dry_run=False)
        self.assertEqual(api.call_count, 2)

    def test_candidate_retagged_during_final_check_is_preserved(self):
        before = json.dumps([self.versions])
        self.versions[2]["metadata"]["container"]["tags"] = ["new-tag"]
        with patch.object(
            cleanup_ghcr, "package_api", side_effect=[before, before, json.dumps(self.versions[2])]
        ) as api:
            cleanup_ghcr.cleanup("ichwars", "printops", dry_run=False)
        self.assertEqual(api.call_count, 3)
        api.assert_called_with(f"{PATH}/3")

    def test_final_api_error_aborts_before_deletion(self):
        before = json.dumps([self.versions])
        replies = [before, before, subprocess.CalledProcessError(1, "gh api")]
        with (
            patch.object(cleanup_ghcr, "package_api", side_effect=replies) as api,
            self.assertRaises(subprocess.CalledProcessError),
        ):
            cleanup_ghcr.cleanup("ichwars", "printops", dry_run=False)
        self.assertEqual(api.call_count, 3)

    def test_missing_pull_token_aborts_before_manifest_requests(self):
        self.registry.side_effect = None
        self.registry.return_value = {"token": None}
        with (
            patch.object(cleanup_ghcr, "package_api", return_value=json.dumps([self.versions])),
            self.assertRaisesRegex(ValueError, "pull token"),
        ):
            cleanup_ghcr.cleanup("ichwars", "printops", dry_run=False)
        self.assertEqual(self.registry.call_count, 1)
