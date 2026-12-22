#!/usr/bin/env python3
"""Delete aged, untagged GHCR versions after validating their references."""

import argparse
import http.client
import json
import re
import subprocess
import sys
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

GRACE_PERIOD = timedelta(days=7)
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
BEARER_TOKEN = re.compile(r"[A-Za-z0-9._~+/-]+=*")
INDEX_TYPES = {
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
}
IMAGE_TYPES = {
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
}


@dataclass(frozen=True)
class Version:
    id: int
    digest: str
    tagged: bool
    last_changed: datetime


def parse_digest(value: object) -> str:
    if not isinstance(value, str) or not DIGEST.fullmatch(value):
        raise ValueError("Invalid GHCR digest")
    return value


def parse_timestamp(value: str) -> datetime:
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError("Missing timezone on package version")
    return result


def parse_version(data: dict) -> Version:
    identifier = data["id"]
    tags = data["metadata"]["container"]["tags"]
    if type(identifier) is not int or identifier <= 0:
        raise ValueError("Invalid package version ID")
    if not isinstance(tags, list) or not all(isinstance(tag, str) and tag for tag in tags):
        raise ValueError("Invalid package tags")
    last_changed = max(parse_timestamp(data["created_at"]), parse_timestamp(data["updated_at"]))
    return Version(identifier, parse_digest(data["name"]), bool(tags), last_changed)


def package_api(path: str, *flags: str) -> str:
    result = subprocess.run(["gh", "api", path, *flags], check=True, stdout=subprocess.PIPE, text=True, timeout=60)
    return result.stdout


def package_versions(path: str) -> dict[int, Version]:
    pages = json.loads(package_api(f"{path}?per_page=100", "--paginate", "--slurp"))
    if not isinstance(pages, list) or not pages or not all(isinstance(page, list) for page in pages):
        raise ValueError("Invalid paginated package response")
    versions = {}
    for page in pages:
        for data in page:
            version = parse_version(data)
            if version.id in versions:
                raise ValueError("Package versions changed during pagination")
            versions[version.id] = version
    return versions


def registry_json(connection: http.client.HTTPSConnection, path: str, **headers: str) -> dict:
    connection.request("GET", path, headers=headers)
    response = connection.getresponse()
    body = response.read()
    if response.status != 200:
        raise ValueError(f"GHCR request failed with HTTP {response.status}")
    document = json.loads(body)
    if not isinstance(document, dict):
        raise ValueError("Expected a GHCR JSON object")
    return document


def manifest_references(document: dict) -> set[str]:
    if document.get("schemaVersion") != 2:
        raise ValueError("Unsupported GHCR manifest schema")
    media_type = document.get("mediaType")
    if media_type in INDEX_TYPES:
        manifests = document.get("manifests")
        if not isinstance(manifests, list) or not manifests:
            raise ValueError("Missing manifest index entries")
        return {parse_digest(entry["digest"]) for entry in manifests}
    if media_type in IMAGE_TYPES and "manifests" not in document:
        parse_digest(document["config"]["digest"])
        if not isinstance(document["layers"], list):
            raise ValueError("Invalid image layers")
        for layer in document["layers"]:
            parse_digest(layer["digest"])
        return set()
    raise ValueError("Unsupported GHCR manifest type")


def tagged_digests(versions: dict[int, Version]) -> set[str]:
    return {version.digest for version in versions.values() if version.tagged}


def scan_registry(repository: str, roots: set[str], candidates: set[str]) -> set[str]:
    """Return digests protected by tags, nested indexes, or artifact subjects."""
    if not roots:
        raise ValueError("No tagged versions available to verify")
    with closing(http.client.HTTPSConnection("ghcr.io", timeout=30)) as connection:
        query = urlencode({"scope": f"repository:{repository}:pull", "service": "ghcr.io"})
        token = registry_json(connection, f"/token?{query}").get("token")
        if not isinstance(token, str) or not BEARER_TOKEN.fullmatch(token):
            raise ValueError("Invalid GHCR pull token")

        def fetch_manifest(digest: str) -> dict:
            return registry_json(
                connection,
                f"/v2/{repository}/manifests/{digest}",
                Authorization=f"Bearer {token}",
                Accept=",".join(sorted(INDEX_TYPES | IMAGE_TYPES)),
            )

        protected = set()
        pending = set(roots)
        while pending:
            digest = pending.pop()
            document = fetch_manifest(digest)
            protected.add(digest)
            pending.update(manifest_references(document) - protected)

        for digest in candidates - protected:
            document = fetch_manifest(digest)
            manifest_references(document)
            if document.get("subject") is not None or document.get("artifactType"):
                protected.add(digest)
        return protected


def cleanup(owner: str, package: str, *, dry_run: bool) -> None:
    path = f"users/{owner}/packages/container/{package}/versions"
    cutoff = datetime.now(timezone.utc) - GRACE_PERIOD
    versions = package_versions(path)
    candidates = [version for version in versions.values() if not version.tagged and version.last_changed < cutoff]
    if not candidates:
        print("No untagged versions outside the grace period.")
        return

    roots = tagged_digests(versions)
    protected = scan_registry(f"{owner.lower()}/{package}", roots, {version.digest for version in candidates})
    candidates = [version for version in candidates if version.digest not in protected]
    print(f"Unreferenced versions outside the grace period: {len(candidates)}")
    if dry_run:
        print("Dry run. Version IDs:", ", ".join(str(version.id) for version in candidates[:20]))
        return
    if not candidates:
        return

    # Digests are immutable. Recheck the tagged roots to confirm that the graph
    # still applies, and skip candidates whose metadata changed during the scan.
    refreshed = package_versions(path)
    if tagged_digests(refreshed) != roots:
        raise ValueError("Tagged versions changed during cleanup")

    for version in candidates:
        if refreshed.get(version.id) != version:
            continue
        version_path = f"{path}/{version.id}"
        current = parse_version(json.loads(package_api(version_path)))
        if current != version:
            continue
        package_api(version_path, "-X", "DELETE", "--silent")
        print(f"Deleted package version {version.id}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--package", required=True)
    parser.add_argument("--delete", action="store_true", help="Delete candidates after rechecking metadata")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9-]+", args.owner) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", args.package):
        parser.error("invalid package owner or name")
    try:
        cleanup(args.owner, args.package, dry_run=not args.delete)
    except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException, subprocess.SubprocessError) as error:
        print(f"GHCR cleanup stopped: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
