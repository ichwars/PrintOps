"""Select the PR checks and validate editorial Markdown changes."""

from __future__ import annotations

import argparse
import posixpath
import re
import subprocess
from datetime import date
from urllib.parse import unquote, urlsplit

EDITORIAL_ROOT_FILES = {"CHANGELOG.md", "README.md"}
OPERATIONAL_DOCS = {"docs/release-security.md", "docs/repository-layout.md"}
# Backend sources the frontend build and its tests read, and frontend sources the
# backend tests read. A change here needs both suites.
READ_BY_FRONTEND = (
    "backend/app/resources/filaments/",
    "backend/app/api/routes/inventory.py",
    "backend/app/api/routes/small_parts.py",
    "backend/app/services/small_parts.py",
    "backend/app/services/stock_reservations.py",
    "backend/app/services/stock_availability.py",
)
READ_BY_BACKEND_TESTS = (
    "frontend/src/components/settings/WebhookEndpoints.tsx",
    "frontend/src/utils/filamentIdTables.ts",
)
MARKDOWN_LINK = re.compile(r"\[[^\]\n]+\]\(\s*(<[^>\n]+>|(?:[^\s()]|\([^()\s]*\))+)")
REFERENCE_LINK = re.compile(r"^ {0,3}\[[^\]\n]+\]:\s*(<[^>\n]+>|\S+)", re.M)
RELEASE_HEADING = re.compile(r"\[(\d+(?:\.\d+){3})\] - (\d{4}-\d{2}-\d{2})")
DIFF_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.M)
CODE_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
CODE_SPAN = re.compile(r"(?<![`\\])(`+)(?!`).*?(?<!`)\1(?!`)", re.S)


def git(*arguments: str) -> str:
    return subprocess.check_output(["git", *arguments], encoding="utf-8")


def commit(revision: str) -> str:
    return git("rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}").strip()


def changes(base: str, head: str) -> list[tuple[str, str]]:
    fields = git("diff", "--name-status", "--no-renames", "-z", base, head, "--").split("\0")
    return list(zip(fields[0:-1:2], fields[1:-1:2], strict=True))


def editorial(path: str) -> bool:
    if path in EDITORIAL_ROOT_FILES:
        return True
    return (
        path not in OPERATIONAL_DOCS
        and re.fullmatch(r"docs/(?:[A-Za-z0-9_-][\w.-]*/)*[A-Za-z0-9_-][\w.-]*\.md", path) is not None
    )


def docs_only(changed: list[tuple[str, str]], head: str) -> bool:
    return bool(changed) and all(
        status in {"A", "M"} and editorial(path) and git("ls-tree", head, "--", path).startswith("100644 blob ")
        for status, path in changed
    )


def limited_to(changed: list[tuple[str, str]], prefixes: tuple[str, ...], read_elsewhere: tuple[str, ...]) -> bool:
    """Whether only this side changed, editorial files aside, and nothing the other side reads."""
    paths = [path for _, path in changed]
    return (
        any(not editorial(path) for path in paths)
        and all(editorial(path) or path.startswith(prefixes) for path in paths)
        and not any(path.startswith(read_elsewhere) for path in paths)
    )


def strip_fenced_code(markdown: str) -> str:
    """Blank fenced blocks while preserving line numbers for the diff."""
    lines = []
    fence = ""
    for line in markdown.split("\n"):
        quote_body = re.sub(r"^(?: {0,3}>[ \t]?)+", "", line)
        marker = CODE_FENCE.match(quote_body)
        if fence:
            if marker and marker.group(1).startswith(fence) and not marker.group(2).strip():
                fence = ""
            lines.append("")
        elif marker and not (marker.group(1).startswith("`") and "`" in marker.group(2)):
            fence = marker.group(1)
            lines.append("")
        else:
            lines.append(line)
    return "\n".join(lines)


def added_prose(base: str, head: str, path: str, markdown: str) -> str:
    patch = git("diff", "--no-ext-diff", "--no-textconv", "--unified=0", base, head, "--", path)
    prose = CODE_SPAN.sub(lambda match: re.sub(r"[^\n]", " ", match.group()), strip_fenced_code(markdown))
    lines = prose.split("\n")
    additions = []
    for start, count in DIFF_HUNK.findall(patch):
        offset = int(start) - 1
        additions.extend(lines[offset : offset + int(count or "1")])
    return "\n".join(additions)


def anchors(markdown: str) -> set[str]:
    markdown = strip_fenced_code(markdown)
    found = set(re.findall(r"""<(?:a|h[1-6])\b[^>]*\b(?:id|name)=["']([^"']+)""", markdown, re.I))
    for heading in re.findall(r"^ {0,3}#{1,6}\s+(.+)$", markdown, re.M):
        plain = heading.strip().rstrip("#").strip().lower()
        slug = re.sub(r"[^\w -]", "", plain).replace(" ", "-")
        unique = slug
        suffix = 1
        while unique in found:
            unique = f"{slug}-{suffix}"
            suffix += 1
        found.add(unique)
    return found


def link_error(path: str, target: str, head: str) -> str | None:
    target = target.removeprefix("<").removesuffix(">")
    link = urlsplit(target)
    if link.scheme or link.netloc:
        return None
    if not link.path:
        destination = path
    elif link.path.startswith("/"):
        return None
    else:
        destination = posixpath.normpath(posixpath.join(posixpath.dirname(path), unquote(link.path)))
    if destination == ".." or destination.startswith("../"):
        return f"{path}: {target!r} points outside the repository"
    if destination == ".":
        return None  # The commit's root tree always exists.
    try:
        kind = subprocess.check_output(
            ["git", "cat-file", "-t", f"{head}:{destination}"], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except subprocess.CalledProcessError:
        return f"{path}: {target!r} does not exist"
    if kind == "blob" and destination.endswith(".md") and link.fragment:
        if unquote(link.fragment) not in anchors(git("show", f"{head}:{destination}")):
            return f"{path}: {target!r} has an unknown heading anchor"
    return None


def changelog_error(markdown: str) -> str | None:
    sections = list(re.finditer(r"^## (.+)$", markdown, re.M))
    if not markdown.startswith("# Changelog\n") or not sections:
        return "expected a Changelog title and a release section"
    first = sections[0].group(1)
    if first == "Unreleased":
        end = sections[1].start() if len(sections) > 1 else len(markdown)
        body = re.sub(r"<!--.*?-->", "", markdown[sections[0].end() : end], flags=re.S)
        if all(not line.strip() or line.lstrip().startswith("#") for line in body.splitlines()):
            return "omit the Unreleased section when it has no entries"
        first = sections[1].group(1) if len(sections) > 1 else ""
    release = RELEASE_HEADING.fullmatch(first)
    if release is None:
        return "expected the latest release heading to use [major.minor.patch.build] - YYYY-MM-DD"
    try:
        date.fromisoformat(release.group(2))
    except ValueError:
        return "latest release heading has an invalid date"
    return None


def validate_docs(base: str, head: str, changed: list[tuple[str, str]]) -> list[str]:
    errors = []
    for _, path in changed:
        markdown = git("show", f"{head}:{path}")
        text = added_prose(base, head, path, markdown)
        for target in sorted(set(MARKDOWN_LINK.findall(text) + REFERENCE_LINK.findall(text))):
            error = link_error(path, target, head)
            if error:
                errors.append(error)
        if path == "CHANGELOG.md":
            error = changelog_error(markdown)
            if error:
                errors.append(f"{path}: {error}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("profile", "docs"))
    parser.add_argument("base", help="Base commit to compare")
    parser.add_argument("head", nargs="?", default="HEAD", help="Commit to check (default: HEAD)")
    args = parser.parse_args()
    base, head = commit(args.base), commit(args.head)
    changed = changes(base, head)
    is_docs = docs_only(changed, head)
    if args.command == "profile":
        if is_docs:
            print("docs")
        elif limited_to(changed, ("backend/",), READ_BY_FRONTEND):
            print("backend")
        elif limited_to(changed, ("frontend/", "static/"), READ_BY_BACKEND_TESTS):
            print("frontend")
        else:
            print("full")
        return 0
    if not is_docs:
        parser.error("the diff is outside the editorial documentation profile")
    subprocess.run(["git", "diff", "--check", base, head, "--"], check=True)
    errors = validate_docs(base, head, changed)
    for error in errors:
        print(error)
    if errors:
        return 1
    print(f"Editorial Markdown checks passed for {len(changed)} file(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
