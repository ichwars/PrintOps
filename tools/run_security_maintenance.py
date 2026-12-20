#!/usr/bin/env python3
"""Collect a private weekly PrintOps security report using GitHub reads."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "ichwars/PrintOps"
GITHUB = f"https://github.com/{REPOSITORY}"
ALERTS = (
    ("Dependabot", "dependabot/alerts?state=open", "security/dependabot"),
    ("Code-Scanning", "code-scanning/alerts?state=open", "security/code-scanning"),
    ("Automatische Sicherheitsissues", "issues?state=open&labels=security,automated", "issues"),
)
WORKFLOWS = {
    ".github/workflows/ci.yml": "CI",
    ".github/workflows/codeql.yml": "CodeQL",
    ".github/workflows/security.yml": "Security Audit",
}


def command(*args: str, cwd: Path, timeout: int = 120) -> str:
    result = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        # Remote content and authentication errors may be sensitive.
        raise ValueError(f"{Path(args[0]).name} failed (exit {result.returncode})")
    return result.stdout.strip()


def preflight(repo: Path) -> None:
    for executable in ("git", "gh"):
        if not shutil.which(executable):
            raise ValueError(f"Required executable missing: {executable}")
    if command("git", "rev-parse", "--show-toplevel", cwd=repo) != str(repo):
        raise ValueError("--repo must name the repository root")
    remote = command("git", "remote", "get-url", "origin", cwd=repo)
    if remote not in (
        "https://github.com/ichwars/PrintOps.git",
        "https://github.com/ichwars/PrintOps",
        "git@github.com:ichwars/PrintOps.git",
    ):
        raise ValueError("origin is not the authorized PrintOps repository")


def github(repo: Path, endpoint: str) -> list:
    output = command(
        "gh", "api", "--method", "GET", f"repos/{REPOSITORY}/{endpoint}", "--paginate", "--slurp", cwd=repo
    )
    try:
        pages = json.loads(output)
    except ValueError:
        raise ValueError("Invalid response from GitHub") from None
    if not isinstance(pages, list) or not pages:
        raise ValueError("Missing or invalid response from GitHub")
    return pages


def github_items(repo: Path, endpoint: str, field: str | None = None) -> list[dict]:
    items = []
    for page in github(repo, endpoint):
        rows = page if field is None else page[field]
        if not isinstance(rows, list) or not all(isinstance(item, dict) for item in rows):
            raise ValueError("Invalid list returned by GitHub")
        items.extend(rows)
    return items


def collect_report(repo: Path) -> str:
    preflight(repo)
    [ref] = github(repo, "git/ref/heads/main")
    sha = ref["object"]["sha"]
    if re.fullmatch(r"[a-f0-9]{40}", sha) is None:
        raise ValueError("Invalid main commit returned by GitHub")

    lines = ["# PrintOps · Wöchentlicher Sicherheitsbericht", "", f"Geprüfter main-Commit `{sha}`.", ""]
    for title, endpoint, link_prefix in ALERTS:
        numbers = {item["number"] for item in github_items(repo, f"{endpoint}&per_page=100")}
        if any(type(number) is not int or number < 1 for number in numbers):
            raise ValueError("Invalid alert number returned by GitHub")
        lines.extend([f"## {title} ({len(numbers)})", ""])
        for number in sorted(numbers):
            lines.append(f"- [#{number}]({GITHUB}/{link_prefix}/{number})")
        lines.append("")

    runs = [
        run
        for run in github_items(repo, f"actions/runs?head_sha={sha}&event=push&per_page=100", "workflow_runs")
        if run["head_sha"] == sha and run["head_branch"] == "main" and run["event"] == "push"
    ]
    lines.extend(["## Prüfungen für main", ""])
    for path, name in WORKFLOWS.items():
        latest = max(
            (run for run in runs if run["path"] == path),
            key=lambda run: (run["id"], run.get("run_attempt", 1)),
            default=None,
        )
        if latest is None:
            lines.append(f"- {name} · kein Lauf vorhanden")
            continue
        run_id = latest["id"]
        if type(run_id) is not int or run_id < 1:
            raise ValueError("Invalid workflow run ID returned by GitHub")
        if latest["status"] != "completed":
            status = "ausstehend"
        elif latest["conclusion"] == "success":
            status = "erfolgreich"
        else:
            status = "fehlgeschlagen oder abgebrochen"
        lines.append(f"- [{name}]({GITHUB}/actions/runs/{run_id}) · {status}")
    return "\n".join(lines) + "\n"


def run(repo: Path, state: Path) -> int:
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (state / "run.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Security maintenance is already running") from None
        report = collect_report(repo)
        run_dir = Path(tempfile.mkdtemp(prefix=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-"), dir=state))
        summary = run_dir / "summary.md"
        summary.write_text(report, encoding="utf-8")
        print(f"Security maintenance completed; private report: {summary}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=ROOT)
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("--check-config", action="store_true", help="Read sources without writing a report")
    args = parser.parse_args(argv)
    previous_umask = os.umask(0o077)
    try:
        repo = args.repo.expanduser().resolve()
        if args.check_config:
            collect_report(repo)
            print("GitHub read access for the security report verified")
            return 0
        state = args.state_dir.expanduser().resolve() if args.state_dir else repo / ".cache/security-maintenance"
        return run(repo, state)
    except (ValueError, KeyError, TypeError, OSError, subprocess.TimeoutExpired) as error:
        # Shape errors may carry fields from a remote response.
        message = str(error) if isinstance(error, ValueError) else type(error).__name__
        print(f"Security maintenance failed: {message}", file=sys.stderr)
        return 1
    finally:
        os.umask(previous_umask)


if __name__ == "__main__":
    raise SystemExit(main())
