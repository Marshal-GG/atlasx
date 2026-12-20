"""The ``atlasx`` command."""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

from atlasx import colour
from atlasx._version import __version__
from atlasx.check import DEFAULT_EXCLUDES, IGNORE_MARKER, Finding, check


def summary(findings: list[Finding], total: int) -> str:
    """One line saying what was found in how many files."""
    files = f"{total} Markdown file{'' if total == 1 else 's'}"
    if not findings:
        return f"No references to missing files in {files}"
    count = len(findings)
    found = (
        "1 reference to a missing file" if count == 1 else f"{count} references to missing files"
    )
    return f"{found} in {len({finding.doc for finding in findings})} of {files}"


def _escape_message(value: str) -> str:
    """Escape a workflow-command message, as GitHub's docs require."""
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_property(value: str) -> str:
    """Escape a workflow-command property value, such as the file name."""
    return _escape_message(value).replace(":", "%3A").replace(",", "%2C")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="atlasx",
        description="Find references in your docs to files that no longer exist.",
    )
    parser.add_argument("--version", action="version", version=f"atlasx {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    checking = commands.add_parser(
        "check",
        help="list the links and file paths in Markdown files that point at missing files",
        description=(
            "List the links and file paths in Markdown files that point at missing files. "
            f"A line holding '{IGNORE_MARKER}' is not checked. "
            "Exits with 1 when something is found."
        ),
    )
    checking.add_argument(
        "--root", default=".", help="the repository to check (default: the current folder)"
    )
    checking.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="GLOB",
        help=(
            "skip the Markdown files that match, at the top or in any folder; can be given more "
            f"than once (always skipped: {', '.join(DEFAULT_EXCLUDES)})"
        ),
    )
    checking.add_argument(
        "--links-only", action="store_true", help="check links only, not paths written as code"
    )
    checking.add_argument("--json", action="store_true", help="print the findings as JSON")
    checking.add_argument(
        "--format",
        choices=("text", "github"),
        default="text",
        help="text (the default), or github for one ::error annotation per finding",
    )
    args = parser.parse_args(argv)

    if args.json and args.format == "github":
        print("atlasx: --json cannot be combined with --format github", file=sys.stderr)
        return 2

    root = Path(args.root)
    if not root.is_dir():
        print(f"atlasx: {args.root} is not a folder", file=sys.stderr)
        return 2
    findings, total = check(root, DEFAULT_EXCLUDES + tuple(args.exclude), args.links_only)
    if args.json:
        print(json.dumps([dataclasses.asdict(finding) for finding in findings], indent=2))
    elif args.format == "github":
        for finding in findings:
            message = _escape_message(f"{finding.target} does not exist")
            print(f"::error file={_escape_property(finding.doc)},line={finding.line}::{message}")
        print(summary(findings, total))
    else:
        palette = colour.for_stream(sys.stdout)
        for finding in findings:
            print(f"{finding.doc}:{finding.line}: {palette.missing(finding.target)} does not exist")
        print(palette.count(summary(findings, total), not findings))
    return 1 if findings else 0
