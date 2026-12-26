"""The ``atlasx`` command."""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import time
import tomllib
from collections import Counter
from pathlib import Path

from atlasx import atlas, colour, mcp, questions
from atlasx._version import __version__
from atlasx.check import DEFAULT_EXCLUDES, IGNORE_MARKER, TEST_DATA, Finding, check
from atlasx.languages import READERS, language_of, spoken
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


# More findings than this do not fit on a screen, so the files that hold most are listed after.
_MANY = 20
_MOST = 5


def _where_most_are(docs: list[str]) -> list[str]:
    """Lines that say which files hold the most findings, given the doc of each finding.

    A first run on a repository with many docs may find hundreds, most of them often in a file or
    two that a build writes or that another site shows.
    """
    counts = Counter(docs).most_common()
    if len(docs) <= _MANY or len(counts) == 1:
        return []
    others = counts[_MOST:]
    rest = sum(count for _, count in others)
    width = len(str(max(counts[0][1], rest)))
    lines = ["", "The files with the most:"]
    lines += [f"  {count:>{width}}  {doc}" for doc, count in counts[:_MOST]]
    if others:
        lines.append(f"  {rest:>{width}}  in {len(others)} other file{'s' * (len(others) > 1)}")
    return [
        *lines,
        "To leave a file out of the check: --exclude FILE, or exclude in pyproject.toml",
    ]


def _escape_message(value: str) -> str:
    """Escape a workflow-command message, as GitHub's docs require."""
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_property(value: str) -> str:
    """Escape a workflow-command property value, such as the file name."""
    return _escape_message(value).replace(":", "%3A").replace(",", "%2C")


_LISTS = ("exclude", "names-exclude", "records", "tests", "python-roots")


def _read_settings(path: Path) -> dict:
    """The settings in [tool.atlasx] of the checked repository, each checked for its type."""
    try:
        with path.open("rb") as file:
            tool = tomllib.load(file).get("tool", {})
    except FileNotFoundError:
        return {}

    if not isinstance(tool, dict):
        raise ValueError("tool must be a table")
    settings = tool.get("atlasx", {})
    if not isinstance(settings, dict):
        raise ValueError("tool.atlasx must be a table")
    for key in settings:
        if key not in (*_LISTS, "links-only", "index"):
            raise ValueError(f"unknown setting in [tool.atlasx]: {key}")
    for key in _LISTS:
        value = settings.get(key, [])
        if not isinstance(value, list) or not all(isinstance(glob, str) for glob in value):
            raise ValueError(f"tool.atlasx.{key} must be a list of strings")
    if not isinstance(settings.get("links-only", False), bool):
        raise ValueError("tool.atlasx.links-only must be true or false")
    if not isinstance(settings.get("index", ""), str):
        raise ValueError("tool.atlasx.index must be a string")
    return settings


def _settings(path: Path) -> tuple[tuple[str, ...], bool, tuple[str, ...]]:
    """Read the excludes, links-only and the names-only excludes from the checked repository."""
    settings = _read_settings(path)
    return (
        tuple(settings.get("exclude", [])),
        settings.get("links-only", False),
        tuple(settings.get("names-exclude", [])),
    )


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
            f"than once (always skipped: {', '.join(DEFAULT_EXCLUDES)}, and all but READMEs in "
            f"{', '.join(TEST_DATA)})"
        ),
    )
    checking.add_argument(
        "--links-only", action="store_true", help="check links only, not paths written as code"
    )
    checking.add_argument(
        "--since",
        metavar="REV",
        help=(
            "also report the functions, classes and settings that the Python, JavaScript or "
            "TypeScript code defined at REV and no longer defines, where a doc still names them "
            "in code"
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
    indexing = commands.add_parser(
        "index",
        help="write the atlas: what the code defines, imports and uses, and what docs cite",
        description=(
            "Write the atlas of a repository to one file: what each Python, JavaScript and "
            "TypeScript file defines, imports and uses, and the paths and names each Markdown "
            "file cites. Only files that changed since it was last written are read again. Every "
            "question brings it up to date first, so you need to run this only to see what it "
            "holds or to check it."
        ),
    )
    _add_atlas_options(indexing)
    indexing.add_argument(
        "--check",
        action="store_true",
        help="write nothing; exit with 1 when the index on disk is out of date",
    )
    for name, (helps, description) in _QUESTIONS.items():
        asking = commands.add_parser(name, help=helps, description=description)
        if name == "duplicates":
            asking.add_argument("name", nargs="?", default="", help="only names holding this text")
        else:
            asking.add_argument(
                "name",
                help="a name such as Tree.exists, a module such as pkg.core, or a file's path",
            )
        _add_atlas_options(asking)
        asking.add_argument("--json", action="store_true", help="print the answer as JSON")
    serving = commands.add_parser(
        "mcp",
        help="answer the same questions over MCP, on standard input and output",
        description=(
            "Run an MCP server on standard input and output that answers the questions find, "
            "dependents, docs, tests and duplicates answer, for one repository. Register it "
            "with your coding agent, for example: claude mcp add atlasx -- atlasx mcp"
        ),
    )
    _add_atlas_options(serving)
    args = parser.parse_args(argv)

    if args.command == "mcp":
        try:
            root, settings = _atlas_settings(args)
        except ValueError as error:
            print(f"atlasx: {error}", file=sys.stderr)
            return 2
        return mcp.main(root, settings)
    if args.command == "index":
        return _index(args)
    if args.command in _QUESTIONS:
        return _ask(args)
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
        index = _read_settings(config).get("index", atlas.DEFAULT_INDEX)
    except (OSError, ValueError) as error:
        print(f"atlasx: {config}: {error}", file=sys.stderr)
        return 2
    excludes = DEFAULT_EXCLUDES + exclude + tuple(args.exclude)
    names: list[NameFinding] | None = None
    if args.since is not None:
        try:
            names = check_names(
                root, args.since, excludes, names_exclude + tuple(args.names_exclude), index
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
        for line in _where_most_are([finding.doc for finding in every]):
            print(line)
    return 1 if every else 0


_EVERY_QUESTION = (
    " The atlas is brought up to date first, so the answer is about the files as they are."
)
_QUESTIONS = {
    "find": (
        "does a name exist in the code, and where",
        "List where a function, class, type, method, setting or module is defined. Exits with 1 "
        "when it is defined nowhere." + _EVERY_QUESTION,
    ),
    "dependents": (
        "which files import a module, or import and use a name",
        "List the files that depend on a module, a file or a name: those that import it, or "
        "import its module and use it." + _EVERY_QUESTION,
    ),
    "docs": (
        "which docs mention a file, a module or a name",
        "List the Markdown files that cite a file by its path, or a name as code, with live docs "
        "apart from records of the past, such as changelogs." + _EVERY_QUESTION,
    ),
    "tests": (
        "which test files import a module, or import and use a name",
        "List the test files that depend on a module, a file or a name, with how many tests "
        "each holds." + _EVERY_QUESTION,
    ),
    "duplicates": (
        "which functions and classes are defined in more than one file",
        "List the functions and classes whose name is defined in more than one file that is "
        "not a test." + _EVERY_QUESTION,
    ),
}


def _ask(args: argparse.Namespace) -> int:
    try:
        root, settings = _atlas_settings(args)
    except ValueError as error:
        print(f"atlasx: {error}", file=sys.stderr)
        return 2
    answer = ask(root, settings, args.command, args.name)
    if args.json:
        print(json.dumps(answer.as_dict(), indent=2))
    else:
        print(answer.text())
    return 0 if answer.known else 1


def ask(root: Path, settings: atlas.Settings, question: str, name: str) -> questions.Answer:
    """The answer to [question] about [name], from the atlas of [root] brought up to date."""
    try:
        done = atlas.refresh(root, settings)
    except OSError:
        # The index cannot be written, as in a read-only checkout: answer from the files anyway.
        done = atlas.refresh(root, settings, write=False)
    known = questions.Atlas(done.index, settings)
    if question == "duplicates":
        return questions.duplicates(known, name)
    return questions.QUESTIONS[question](known, name)


def _add_atlas_options(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--root", default=".", help="the repository to read (default: the current folder)"
    )
    command.add_argument(
        "--index",
        metavar="FILE",
        help=f"where the index is, from the root (default: {atlas.DEFAULT_INDEX})",
    )


def _atlas_settings(args: argparse.Namespace) -> tuple[Path, atlas.Settings]:
    """The root and the atlas's settings, from [tool.atlasx] and the options.

    Raises ValueError, with what to say, when either cannot be used.
    """
    root = Path(args.root)
    if not root.is_dir():
        raise ValueError(f"{args.root} is not a folder")
    config = root / "pyproject.toml"
    try:
        settings = _read_settings(config)
    except (OSError, ValueError) as error:
        raise ValueError(f"{config}: {error}") from error
    index = args.index or settings.get("index") or atlas.DEFAULT_INDEX
    found = atlas.Settings(
        exclude=tuple(settings.get("exclude", [])),
        records=tuple(settings.get("records", [])),
        tests=tuple(settings.get("tests", [])),
        python_roots=tuple(
            root.strip("/") for root in settings.get("python-roots", []) if root.strip("/")
        ),
        index=index,
    )
    return root, found


def _index(args: argparse.Namespace) -> int:
    try:
        root, settings = _atlas_settings(args)
    except ValueError as error:
        print(f"atlasx: {error}", file=sys.stderr)
        return 2
    started = time.perf_counter()
    try:
        done = atlas.refresh(root, settings, write=not args.check)
    except OSError as error:
        print(f"atlasx: cannot write the index: {error}", file=sys.stderr)
        return 2
    seconds = time.perf_counter() - started
    code = {name: entry for reader in READERS for name, entry in done.index[reader.SECTION].items()}
    counts = _counts(code, len(done.index["docs"]))
    changes = f"{len(done.read)} read, {done.kept} unchanged, {len(done.dropped)} gone"
    if args.check:
        if done.changed:
            print(
                f"atlasx: {settings.index} is out of date ({changes}); "
                "run atlasx index to write it",
                file=sys.stderr,
            )
            return 1
        print(f"{settings.index} is up to date: {counts}")
        return 0
    said = f"Wrote {settings.index}" if done.written else f"{settings.index} was up to date"
    print(f"{said}: {counts} ({changes}) in {seconds:.2f}s")
    for name, entry in sorted(code.items()):
        if "error" in entry:
            print(f"  not read as {language_of(name) or 'JSON'}: {name}: {entry['error']}")
        elif "left out" in entry:
            print(f"  left out: {name}: {entry['left out']}")
    return 0


def _counts(code: dict[str, dict], docs: int) -> str:
    """How many files there are of each language, and of docs: Python is named even with none."""
    languages = [language for reader in READERS for language in reader.LANGUAGES]
    held = [language_of(name) for name in code]
    there = [name for name in languages if name in held] or ["Python"]
    files = [(held.count(name), name) for name in there] + [(docs, "Markdown")]
    return spoken(
        [f"{count} {name} file{'' if count == 1 else 's'}" for count, name in files], "and"
    )
