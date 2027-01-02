"""The ``atlasx`` command."""

from __future__ import annotations

import argparse
import dataclasses
import glob
import hashlib
import json
import os
import sys
import time
import tomllib
from codecs import BOM_UTF16_BE, BOM_UTF16_LE
from collections import Counter
from collections.abc import Callable, Collection
from pathlib import Path

from atlasx import atlas, colour, hook, mcp, pages, questions, suggest
from atlasx._version import __version__
from atlasx.before import Before
from atlasx.check import (
    DEFAULT_EXCLUDES,
    IGNORE_MARKER,
    TEST_DATA,
    Finding,
    Others,
    _excluded,
    check,
    with_moves,
)
from atlasx.git import RevisionError, _git, parents
from atlasx.languages import EVERY, READERS, language_of, spoken
from atlasx.names import NameFinding, _base, check_names, check_staged_names
from atlasx.pages import Change, PageFinding, Pages

Found = Finding | NameFinding | PageFinding
"""One thing that the check found."""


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


def _message(finding: Finding | NameFinding, target: str, unadded: Collection[str] = ()) -> str:
    """What a finding says after its place, with its path or name written as [target].

    The files [unadded] are on the disk, and the commit being made leaves them out.
    """
    if finding.kind != "name" and finding.target in unadded:
        return f"{target} is not in this commit: it was not added"
    if isinstance(finding, NameFinding):
        return f"{target} is no longer defined (it was in {finding.was_in})"
    if finding.kind == "describes" and ("*" in finding.target or "?" in finding.target):
        return f"no file matches {target}"
    if finding.repository:
        return f"{target} does not exist here, nor in {finding.repository}"
    now = f" (now {finding.moved_to})" if finding.moved_to else ""
    return f"{target} does not exist{now}"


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
        "To leave a file out of the check: --exclude FILE, or exclude in the settings",
    ]


def _escape_message(value: str) -> str:
    """Escape a workflow-command message, as GitHub's docs require."""
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_property(value: str) -> str:
    """Escape a workflow-command property value, such as the file name."""
    return _escape_message(value).replace(":", "%3A").replace(",", "%2C")


def _together(every: list[Found]) -> list[list[Found]]:
    """[every] thing found, with what is one thing to do in one list.

    That is the files that changed without the same pages; anything else is alone in its list.
    """
    groups: list[list[Found]] = []
    behind: dict[tuple[str, tuple[str, ...]], list[Found]] = {}
    for finding in every:
        group = [finding]
        if isinstance(finding, PageFinding) and finding.kind == "unchanged":
            group = behind.setdefault((finding.doc, finding.also), [])
            group.append(finding)
        if len(group) == 1:
            groups.append(group)
    return groups


def _wrong(
    group: list[Found], paint: Callable[[str], str] = str, unadded: Collection[str] = ()
) -> str:
    """What is wrong with one [group] of ``_together``, with [paint] over what it names."""
    finding = group[0]
    if not isinstance(finding, PageFinding):
        return _message(finding, paint(finding.target), unadded)
    if finding.kind == "undescribed":
        return "no page describes this file"
    return _unchanged([each.target for each in group], finding.also, paint)


def _said(
    every: list[Found], paint: Callable[[str], str] = str, unadded: Collection[str] = ()
) -> list[tuple[str, int, str]]:
    """``(file, line, what is wrong)`` for each thing found, with [paint] over what it names."""
    groups = _together(every)
    return [(group[0].doc, group[0].line, _wrong(group, paint, unadded)) for group in groups]


def _unchanged(files: list[str], also: tuple[str, ...], paint: Callable[[str], str]) -> str:
    """What to say of a page that did not change with [files], which [also] describe too."""
    shown = [paint(name) for name in files[:3]]
    if len(files) > 3:
        shown.append(f"{len(files) - 3} more")
    named = shown[0] if len(shown) == 1 else f"{', '.join(shown[:-1])} and {shown[-1]}"
    if also:
        return f"{named} changed, and neither this page nor {' nor '.join(also)} did"
    return f"{named} changed, and this page did not"


def _pages_summary(known: Pages, change: Change | None, undescribed: int | None) -> list[str]:
    """What was found about pages and the code they describe, in a line for each question."""
    lines = []
    if change is not None and known.described:
        late = len(change.findings)
        if change.skipped:
            lines.append(f"Pages were not compared: {change.skipped}")
        elif late:
            said = (
                "1 file changed and its page"
                if late == 1
                else f"{late} files changed and their pages"
            )
            lines.append(f"{said} did not")
        elif change.code:
            files = "1 file" if change.code == 1 else f"{change.code} files"
            reason = ", or a commit that says why not" if change.excuses else ""
            lines.append(f"{files} changed together with a page{reason}")
        else:
            lines.append("No file that a page describes changed")
    if undescribed is not None:
        code = len(known.code())
        files = f"{code} code file{'' if code == 1 else 's'}"
        if undescribed:
            lines.append(
                f"{undescribed} of {files} {'has' if undescribed == 1 else 'have'} no page"
            )
        else:
            lines.append(f"No code file without a page, of {files}")
    return lines


def _excused(excuse: pages.Excuse) -> str:
    """What to say of a commit that gives a reason to leave its docs as they are."""
    if not excuse.commit:
        return f"This commit says its docs need no change: {excuse.why}"
    return f"{excuse.commit[:7]} says its docs need no change: {excuse.why} ({excuse.subject})"


_LISTS = (
    "exclude",
    "names-exclude",
    "pages-exclude",
    "code",
    "records",
    "tests",
    "python-roots",
    "path-roots",
)
_SWITCHES = ("links-only", "new-only", "pages")
_TABLES = ("other-repositories",)


def _read_settings(root: Path) -> dict:
    """The settings of the repository at [root], each checked for its type.

    They are in ``atlasx.toml``, or in the ``[tool.atlasx]`` table of ``pyproject.toml``.
    Raises ValueError, naming the file, when they cannot be used.
    """
    shared = _table(root / "pyproject.toml", ("tool", "atlasx"))
    own = _table(root / "atlasx.toml", ())
    if own is not None and shared is not None:
        raise ValueError(
            f"{root / 'atlasx.toml'}: pyproject.toml has a [tool.atlasx] table too; keep one"
        )
    return own or shared or {}


def _table(path: Path, names: tuple[str, ...]) -> dict | None:
    """The settings in the table [names] of the TOML file [path], or None when it has none."""
    try:
        held = path.read_bytes()
        # PowerShell writes a file with a mark at its start, and an old one in two bytes a letter.
        coding = "utf-16" if held.startswith((BOM_UTF16_LE, BOM_UTF16_BE)) else "utf-8-sig"
        table = tomllib.loads(held.decode(coding))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise ValueError(f"{path}: {error}") from error
    for depth, name in enumerate(names, 1):
        if name not in table:
            return None
        table = table[name]
        if not isinstance(table, dict):
            raise ValueError(f"{path}: {'.'.join(names[:depth])} must be a table")
    try:
        _check_settings(table, ".".join(names))
    except ValueError as error:
        raise ValueError(f"{path}: {error}") from error
    return table


def _check_settings(settings: dict, table: str) -> None:
    before = f"{table}." if table else ""
    for key in settings:
        if key not in (*_LISTS, *_SWITCHES, *_TABLES, "index"):
            raise ValueError(f"unknown setting{f' in [{table}]' if table else ''}: {key}")
    for key in _LISTS:
        value = settings.get(key, [])
        if not isinstance(value, list) or not all(isinstance(glob, str) for glob in value):
            raise ValueError(f"{before}{key} must be a list of strings")
    for key in _SWITCHES:
        if not isinstance(settings.get(key, False), bool):
            raise ValueError(f"{before}{key} must be true or false")
    for key in _TABLES:
        value = settings.get(key, {})
        if not isinstance(value, dict) or not all(isinstance(at, str) for at in value.values()):
            raise ValueError(f"{before}{key} must be a table of names and folders")
    if not isinstance(settings.get("index", ""), str):
        raise ValueError(f"{before}index must be a string")


def _path_roots(root: Path, settings: dict) -> tuple[str, ...]:
    """The folders of the repository at [root] that paths in its docs may start from.

    Raises ValueError when one is not there: a setting is out of date as a doc is.
    """
    folders = tuple(folder.strip("/") for folder in settings.get("path-roots", []))
    for folder in folders:
        if not folder or not (root / folder).is_dir():
            raise ValueError(f"path-roots: {folder or 'an empty name'} is not a folder")
    return folders


def _page_settings(settings: dict, excludes: tuple[str, ...] = ()) -> pages.Settings:
    """What counts as a page and as code, from the repository's [settings]."""
    return pages.Settings(
        exclude=DEFAULT_EXCLUDES + tuple(settings.get("exclude", [])) + excludes,
        code=tuple(settings.get("code", [])),
        tests=tuple(settings.get("tests", [])),
        pages_exclude=tuple(settings.get("pages-exclude", [])),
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
    compared = checking.add_mutually_exclusive_group()
    compared.add_argument(
        "--since",
        metavar="REV",
        help=(
            "also report what the change since REV left behind in the docs: the functions, "
            f"classes and settings that the {spoken(EVERY, 'or')} code no longer defines, "
            "where a doc still names them in code, and the pages that did not change with the "
            "code they describe"
        ),
    )
    compared.add_argument(
        "--staged",
        action="store_true",
        help="the same for the commit being made: what is staged, compared with the last commit",
    )
    checking.add_argument(
        "--message",
        metavar="FILE",
        help=(
            "with --staged, the file holding the commit's message, as git gives it to a "
            "commit-msg hook; a line 'Docs: none, <why>' in it says that no page needs a change"
        ),
    )
    checking.add_argument(
        "--pages",
        action="store_true",
        help="also report the code that no page says it describes",
    )
    checking.add_argument(
        "--new-only",
        action="store_true",
        help=(
            "with --since or --staged, leave out what was wrong before the change, so that a "
            "repository with old faults can be checked from today on"
        ),
    )
    checking.add_argument(
        "--names-exclude",
        action="append",
        default=[],
        metavar="GLOB",
        help=(
            "check no removed names in the Markdown files that match, though their paths "
            "are still checked; can be given more than once (always skipped for names: "
            "changelogs, release notes, migration and upgrade guides)"
        ),
    )
    checking.add_argument("--json", action="store_true", help="print the findings as JSON")
    checking.add_argument(
        "--format",
        choices=("text", "github", "gitlab"),
        default="text",
        help=(
            "text (the default), github for one ::error annotation per finding, "
            "or gitlab for a Code Quality report"
        ),
    )
    indexing = commands.add_parser(
        "index",
        help="write the atlas: what the code defines, imports and uses, and what docs cite",
        description=(
            f"Write the atlas of a repository to one file: what each {spoken(EVERY, 'and')} file "
            "defines, imports and uses, and the paths and names each Markdown file cites. Only "
            "files that changed since it was last written are read again. Every question brings it "
            "up to date first, so you need to run this only to see what it holds or to check it."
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
    describing = commands.add_parser(
        "pages",
        help="which page describes each file of code, and what code has none",
        description=(
            "List the pages and how many files of code each says it describes, then the code no "
            "page describes. With a file, list the pages that describe it, and exit with 1 when "
            "there is none. A page says what it describes in a comment: "
            "<!-- atlasx: describes src/app.py src/shop/ -->. With --suggest, print that comment "
            "for each page that speaks of code without one, for you to judge and paste."
        ),
    )
    describing.add_argument(
        "--suggest",
        action="store_true",
        help="for the code no page describes, which page speaks most of it, as a comment to paste",
    )
    describing.add_argument("file", nargs="?", default="", help="a file, by its path from the root")
    ageing = commands.add_parser(
        "stale",
        help="which pages have not changed since the code they describe did",
        description=(
            "List the pages whose code changed in some commit after the page's own words last "
            "did, with how many commits and which files. It is a list to read, not a check: it "
            "exits with 0. Needs a git repository with its history."
        ),
    )
    for command in (describing, ageing):
        command.add_argument(
            "--root", default=".", help="the repository to read (default: the current folder)"
        )
        command.add_argument("--json", action="store_true", help="print the answer as JSON")
    hooking = commands.add_parser(
        "hook",
        help="run the check before each commit, and see which repositories do",
        description=(
            "Add a commit-msg hook to a repository, so that git runs atlasx check on each commit "
            "and refuses one that changes code without its page, or breaks a reference. With "
            "--check or --try, change nothing and say for each repository whether its commits are "
            "checked, and what to do when they are not. Exits with 1 when those of one are not."
        ),
    )
    hooking.add_argument(
        "folders", nargs="*", default=["."], help="the repositories (default: the current folder)"
    )
    asked = hooking.add_mutually_exclusive_group()
    asked.add_argument(
        "--check", action="store_true", help="only say whether each repository has the hook"
    )
    asked.add_argument(
        "--try",
        dest="try_it",
        action="store_true",
        help=(
            "run each repository's hook on a made-up commit that it has to refuse, and say whether "
            "it did; nothing in the repository changes"
        ),
    )
    serving = commands.add_parser(
        "mcp",
        help="answer the same questions over MCP, on standard input and output",
        description=(
            "Run an MCP server on standard input and output that answers the questions find, "
            "dependents, docs, tests, duplicates and pages answer, for one repository. Register it "
            "with your coding agent, for example: claude mcp add atlasx -- atlasx mcp"
        ),
    )
    _add_atlas_options(serving)
    args = parser.parse_args(argv)

    if args.command == "mcp":
        try:
            root, settings = _atlas_settings(args)
            about_pages = _page_settings(_read_settings(root))
        except ValueError as error:
            print(f"atlasx: {error}", file=sys.stderr)
            return 2
        return mcp.main(root, settings, about_pages)
    if args.command == "index":
        return _index(args)
    if args.command in _QUESTIONS:
        return _ask(args)
    if args.command == "pages":
        return _pages(args)
    if args.command == "stale":
        return _stale(args)
    if args.command == "hook":
        return _hook(args)
    return _check(args)


def _check(args: argparse.Namespace) -> int:
    if args.json and args.format != "text":
        print(f"atlasx: --json cannot be combined with --format {args.format}", file=sys.stderr)
        return 2
    if args.message is not None and not args.staged:
        print("atlasx: --message goes with --staged", file=sys.stderr)
        return 2
    compared = args.staged or args.since is not None
    if args.new_only and not compared:
        print("atlasx: --new-only goes with --since or --staged", file=sys.stderr)
        return 2

    root = Path(args.root)
    if not root.is_dir():
        print(f"atlasx: {args.root} is not a folder", file=sys.stderr)
        return 2
    try:
        settings = _read_settings(root)
        path_roots = _path_roots(root, settings)
        message = None if args.message is None else _message_in(Path(args.message))
        index = settings.get("index", atlas.DEFAULT_INDEX)
        tests = tuple(settings.get("tests", []))
    except (OSError, ValueError) as error:
        print(f"atlasx: {error}", file=sys.stderr)
        return 2
    excludes = DEFAULT_EXCLUDES + tuple(settings.get("exclude", [])) + tuple(args.exclude)
    records = tuple(settings.get("records", []))
    names_excludes = tuple(settings.get("names-exclude", [])) + tuple(args.names_exclude)
    links_only = args.links_only or settings.get("links-only", False)
    known = Pages(root, _page_settings(settings, tuple(args.exclude)), staged=args.staged)
    names: list[NameFinding] | None = None
    change: Change | None = None
    before: Before | None = None
    new_only = compared and (args.new_only or settings.get("new-only", False))
    try:
        if args.staged:
            change = known.compare(message=message)
            # Before the first commit there is nothing a name could have gone from.
            if _git(root, "rev-parse", "--verify", "--quiet", "HEAD") is not None:
                left_out = names_excludes + records
                names = check_staged_names(root, excludes, left_out, index, tests, known.tree)
                before = Before(root, parents(root), known.tree) if new_only else None
        elif args.since is not None:
            left_out = names_excludes + records
            names = check_names(root, args.since, excludes, left_out, index, tests)
            change = known.compare(since=args.since)
            before = Before(root, [_base(root, args.since)], known.tree) if new_only else None
    except RevisionError as error:
        print(f"atlasx: {error}", file=sys.stderr)
        return 2
    beside = settings.get("other-repositories")
    others = Others(root, beside) if beside else None
    docs = before.touched(known.docs) if before else known.docs
    findings, total = check(
        root, excludes, links_only, records, path_roots, others, known.tree, docs
    )
    findings += [each for each in known.missing() if not before or each.doc in set(docs)]
    undescribed = known.undescribed() if args.pages or settings.get("pages", False) else None
    older = 0
    if before:
        findings, older = before.new(findings, links_only, records, path_roots, others)
        undescribed = None if undescribed is None else before.new_code(undescribed)
    findings = with_moves(root, findings, known.tree)
    every: list[Found] = [
        *findings,
        *(names or ()),
        *(change.findings if change else ()),
        *(undescribed or ()),
    ]
    # One list in the order of the files, each path before a name on the same line.
    every.sort(key=lambda finding: (finding.doc, finding.line))
    about_pages = _pages_summary(known, change, None if undescribed is None else len(undescribed))
    if older:
        was = "1 more was" if older == 1 else f"{older} more were"
        about_pages.insert(0, f"{was} there before this change: atlasx check lists them")
    left = others.not_looked_for if others else {}
    unseen = [_not_looked_for(name, count) for name, count in left.items()]
    excuses = [_excused(excuse) for excuse in change.excuses] if change else []
    if args.json:
        print(json.dumps([_as_dict(finding) for finding in every], indent=2))
    elif args.format == "github":
        above = _above_root(root)
        for doc, line, said in _said(every, unadded=known.tree.unadded):
            place = _escape_property(above + doc)
            print(f"::error file={place},line={line}::{_escape_message(said)}")
        for said in excuses:
            print(f"::notice::{_escape_message(said)}")
        print("\n".join([summary(findings, total, names), *unseen, *about_pages]))
    elif args.format == "gitlab":
        report = _gitlab_report(every, _above_root(root), known.tree.unadded)
        print(json.dumps(report, indent=2))
        # Standard output is kept as the report, so it holds nothing else.
        counted = [summary(findings, total, names), *unseen]
        print("\n".join([*counted, *about_pages, *excuses]), file=sys.stderr)
    else:
        palette = colour.for_stream(sys.stdout)
        for doc, line, said in _said(every, palette.missing, known.tree.unadded):
            print(f"{doc}:{line}: {said}")
        nothing_new = before is not None and total == 0 and not names
        said = "No Markdown file changed" if nothing_new else summary(findings, total, names)
        print(palette.count(said, not (findings or names)))
        for said in unseen:
            print(said)
        in_step = not (undescribed or (change and change.findings))
        for said in about_pages:
            print(palette.count(said, in_step))
        for said in excuses:
            print(said)
        if args.staged and change and change.findings:
            print(
                "Change the page in the same commit. If it needs no change, say why in a line of "
                f"the message, in {pages.EXCUSE_WORDS} words or more: Docs: none, <why>"
            )
        for said in _where_most_are([finding.doc for finding in (*findings, *(names or ()))]):
            print(said)
    return 1 if every else 0


def _above_root(root: Path) -> str:
    """The folders that [root] is in, from the top of its git repository, such as ``web/docs/``.

    GitHub and GitLab show a finding on a file that is named from there.
    """
    return (_git(root, "rev-parse", "--show-prefix") or "").strip()


def _gitlab_report(every: list[Found], above: str, unadded: Collection[str]) -> list[dict]:
    """[every] thing found as a Code Quality report, which GitLab shows on the merge request.

    GitLab takes two findings for one when their fingerprints are the same, and an old one for new
    when its fingerprint changed.  So it is made of what is wrong and where, without the line, and
    without the words, as git may come to know where a file went.
    """
    report = []
    alike: Counter[str] = Counter()
    for group in _together(every):
        finding = group[0]
        doc = above + finding.doc
        what = "\0".join([doc, finding.kind, *(each.target for each in group)])
        alike[what] += 1
        report.append(
            {
                "description": _wrong(group, unadded=unadded),
                "check_name": f"atlasx-{finding.kind}",
                "fingerprint": hashlib.sha256(f"{what}\0{alike[what]}".encode()).hexdigest(),
                "severity": "major",
                "location": {"path": doc, "lines": {"begin": finding.line}},
            }
        )
    return report


def _as_dict(finding: Found) -> dict:
    """[finding] for the JSON output, with another repository and a new place only where there is
    one."""
    fields = dataclasses.asdict(finding)
    seldom = ("repository", "moved_to")
    return {key: value for key, value in fields.items() if value or key not in seldom}


def _not_looked_for(name: str, count: int) -> str:
    """What to say of the paths of the repository [name], whose folder is not here."""
    return f"{count} path{' was' if count == 1 else 's were'} not looked for: {name} is not here"


def _message_in(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _pages(args: argparse.Namespace) -> int:
    try:
        known = _known_pages(args)
    except ValueError as error:
        print(f"atlasx: {error}", file=sys.stderr)
        return 2
    if args.suggest:
        return _suggest(known, tuple(_read_settings(Path(args.root)).get("records", [])), args.json)
    if args.file:
        answer = pages.pages(known, args.file)
        print(json.dumps(answer.as_dict(), indent=2) if args.json else answer.text())
        return 0 if answer.known and answer.rows else 1
    by_page = known.by_page()
    without = [finding.target for finding in known.undescribed()]
    code = len(known.code())
    if args.json:
        listed = [{"doc": doc, "files": files} for doc, files in by_page.items()]
        print(json.dumps({"pages": listed, "undescribed": without, "code": code}, indent=2))
        return 0
    for doc, files in by_page.items():
        print(f"{doc} describes {len(files)} file{'' if len(files) == 1 else 's'}")
    if without:
        print(f"{'' if not by_page else chr(10)}No page describes:")
        for name in without:
            print(f"  {name}")
    total = f"{code} code file{'' if code == 1 else 's'}"
    print(f"{code - len(without)} of {total} {'has' if code == 1 else 'have'} a page")
    return 0


def _suggest(known: Pages, records: tuple[str, ...], as_json: bool) -> int:
    """Print the comment each page could have, for the code that no page describes yet."""
    left_out = {doc for doc in known.docs if _excluded(doc, records)}
    found, silent = suggest.suggest(known, left_out)
    if as_json:
        listed = [{"doc": each.doc, "describes": each.paths, "files": each.files} for each in found]
        print(json.dumps({"pages": listed, "undescribed": silent}, indent=2))
        return 0
    for each in found:
        files = "1 file" if len(each.files) == 1 else f"{len(each.files)} files"
        print(f"{each.doc} speaks most of {files} without a page:\n{each.marker}\n")
    if silent:
        print("No page speaks of:")
        for name in silent:
            print(f"  {name}")
    elif not found:
        print("Every code file has a page")
    return 0


def _stale(args: argparse.Namespace) -> int:
    try:
        known = _known_pages(args)
        found = known.stale()
    except (ValueError, RevisionError) as error:
        print(f"atlasx: {error}", file=sys.stderr)
        return 2
    if args.json:
        listed = [
            {
                "doc": each.doc,
                "changed": each.changed,
                "commits": each.commits,
                "files": [{"file": name, "commits": count} for name, count in each.files],
            }
            for each in found
        ]
        print(json.dumps(listed, indent=2))
        return 0
    for each in found:
        times = f"{each.commits} commit{'' if each.commits == 1 else 's'}"
        print(f"{each.doc} last changed on {each.changed}, and its code in {times} since:")
        for name, count in each.files:
            print(f"  {name} ({count})")
    total = len({each.doc for each in known.described})
    of = f"{total} page{'' if total == 1 else 's'} that {_describes(total)} code"
    if not total:
        print("No page says what code it describes")
    elif found:
        print(f"{len(found)} of {of} {'has' if len(found) == 1 else 'have'} fallen behind it")
    else:
        print(f"None of {of} has fallen behind it")
    return 0


def _hook(args: argparse.Namespace) -> int:
    """Add the hook to each repository, or say which of them have it."""
    states = []
    for folder in _spread(args.folders):
        state = _hook_in(Path(folder), args)
        states.append(state)
        print(f"{folder}: {state.said}")
        for line in state.todo.splitlines():
            print(f"  {line}")
    on = sum(state.on for state in states)
    if len(states) > 1:
        print(f"{on} of {len(states)} repositories check their commits")
    return 0 if on == len(states) else 1


def _spread(folders: list[str]) -> list[str]:
    """The [folders] with ``~`` and ``*`` filled in, which the shells of Windows leave as typed."""
    found: list[str] = []
    for folder in map(os.path.expanduser, folders):
        there = map(Path, sorted(glob.glob(folder)) if "*" in folder else ())
        found += [str(path) for path in there if path.is_dir()] or [folder]
    return found


def _hook_in(root: Path, args: argparse.Namespace) -> hook.State:
    try:
        settings = _page_settings(_read_settings(root))
    except ValueError as error:
        return hook.State(False, f"off: its settings cannot be used: {error}")
    if args.try_it:
        return hook.tried(root, settings)
    state = hook.state(root, settings)
    if args.check or not state.missing:
        return state
    return hook.add(root, settings)


def _describes(count: int) -> str:
    return "describes" if count == 1 else "describe"


def _known_pages(args: argparse.Namespace) -> Pages:
    """The pages of the repository that --root names.  Raises ValueError, with what to say."""
    root = Path(args.root)
    if not root.is_dir():
        raise ValueError(f"{args.root} is not a folder")
    return Pages(root, _page_settings(_read_settings(root)))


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
    settings = _read_settings(root)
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
