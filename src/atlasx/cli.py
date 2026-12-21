"""The ``atlasx`` command."""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import tomllib
from pathlib import Path

from atlasx import colour
from atlasx._version import __version__
from atlasx.check import DEFAULT_EXCLUDES, IGNORE_MARKER, Finding, check
from atlasx.names import NameFinding, RevisionError, check_names


def summary(findings: list[Finding], total: int, names: list[NameFinding] | None = None) -> str:
    """One line saying what was found in how many files.

    [names] is given when names were checked too (``--since``), even when it is empty.
    """
    files = f"{total} Markdown file{'' if total == 1 else 's'}"
    if names is not None:
        return _summary_with_names(findings, names, files)
    if not findings:
        return f"No references to missing files in {files}"
    count = len(findings)
    found = (
        "1 reference to a missing file" if count == 1 else f"{count} references to missing files"
    )
    return f"{found} in {len({finding.doc for finding in findings})} of {files}"


def _summary_with_names(findings: list[Finding], names: list[NameFinding], files: str) -> str:
    if not findings and not names:
        return f"No references to missing files or removed names in {files}"
    counts = []
    if findings:
        count = len(findings)
        counts.append(
            "1 reference to a missing file"
            if count == 1
            else f"{count} references to missing files"
        )
    if names:
        count = len(names)
        counts.append(
            "1 reference to a removed name"
            if count == 1
            else f"{count} references to removed names"
        )
    docs = {finding.doc for finding in findings} | {name.doc for name in names}
    return f"{' and '.join(counts)} in {len(docs)} of {files}"


def _message(finding: Finding | NameFinding, target: str) -> str:
    """What a finding says after its place, with its path or name written as [target]."""
    if isinstance(finding, NameFinding):
        return f"{target} is no longer defined (it was in {finding.was_in})"
    return f"{target} does not exist"


def _escape_message(value: str) -> str:
    """Escape a workflow-command message, as GitHub's docs require."""
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_property(value: str) -> str:
    """Escape a workflow-command property value, such as the file name."""
    return _escape_message(value).replace(":", "%3A").replace(",", "%2C")


def _settings(path: Path) -> tuple[tuple[str, ...], bool, tuple[str, ...]]:
    """Read the excludes, links-only and the names-only excludes from the checked repository."""
    try:
        with path.open("rb") as file:
            tool = tomllib.load(file).get("tool", {})
    except FileNotFoundError:
        return (), False, ()

    if not isinstance(tool, dict):
        raise ValueError("tool must be a table")
    settings = tool.get("atlasx", {})
    if not isinstance(settings, dict):
        raise ValueError("tool.atlasx must be a table")
    for key in settings:
        if key not in ("exclude", "links-only", "names-exclude"):
            raise ValueError(f"unknown setting in [tool.atlasx]: {key}")

    exclude = settings.get("exclude", [])
    if not isinstance(exclude, list) or not all(isinstance(glob, str) for glob in exclude):
        raise ValueError("tool.atlasx.exclude must be a list of strings")
    links_only = settings.get("links-only", False)
    if not isinstance(links_only, bool):
        raise ValueError("tool.atlasx.links-only must be true or false")
    names_exclude = settings.get("names-exclude", [])
    if not isinstance(names_exclude, list) or not all(
        isinstance(glob, str) for glob in names_exclude
    ):
        raise ValueError("tool.atlasx.names-exclude must be a list of strings")
    return tuple(exclude), links_only, tuple(names_exclude)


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
    checking.add_argument(
        "--since",
        metavar="REV",
        help=(
            "also report the functions, classes and settings that the Python code defined at REV "
            "and no longer defines, where a doc still names them in code"
        ),
    )
    checking.add_argument(
        "--names-exclude",
        action="append",
        default=[],
        metavar="GLOB",
        help=(
            "with --since, check no names in the Markdown files that match, though their paths "
            "are still checked; can be given more than once (always skipped for names: "
            "changelogs, release notes, migration and upgrade guides)"
        ),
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
    config = root / "pyproject.toml"
    try:
        exclude, links_only, names_exclude = _settings(config)
    except (OSError, ValueError) as error:
        print(f"atlasx: {config}: {error}", file=sys.stderr)
        return 2
    excludes = DEFAULT_EXCLUDES + exclude + tuple(args.exclude)
    names: list[NameFinding] | None = None
    if args.since is not None:
        try:
            names = check_names(
                root, args.since, excludes, names_exclude + tuple(args.names_exclude)
            )
        except RevisionError as error:
            print(f"atlasx: {error}", file=sys.stderr)
            return 2
    findings, total = check(root, excludes, links_only or args.links_only)
    every: list[Finding | NameFinding] = list(findings)
    if names is not None:
        # One list in the order of the docs, each path before a name on the same line.
        every = sorted([*findings, *names], key=lambda finding: (finding.doc, finding.line))
    if args.json:
        print(json.dumps([dataclasses.asdict(finding) for finding in every], indent=2))
    elif args.format == "github":
        for finding in every:
            message = _escape_message(_message(finding, finding.target))
            print(f"::error file={_escape_property(finding.doc)},line={finding.line}::{message}")
        print(summary(findings, total, names))
    else:
        palette = colour.for_stream(sys.stdout)
        for finding in every:
            said = _message(finding, palette.missing(finding.target))
            print(f"{finding.doc}:{finding.line}: {said}")
        print(palette.count(summary(findings, total, names), not every))
    return 1 if every else 0
