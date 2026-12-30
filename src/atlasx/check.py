"""Find the places in Markdown docs that point at files which no longer exist."""

from __future__ import annotations

import fnmatch
import os
import posixpath
import re
import subprocess
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

from atlasx.git import _blobs, elsewhere

# Docs that record the past, where a path to a file since deleted is expected.
DEFAULT_EXCLUDES = (
    "CHANGELOG.md",
    "CHANGES.md",
    "HISTORY.md",
    "RELEASES.md",
    "AGENT_LOG.md",
    "archive/*",
    "archived/*",
    "logs/*",
)

# Markdown that a test reads or compares with, whose links lead nowhere on purpose; a README there
# is for people, and is read.
TEST_DATA = ("__fixtures__/*", "testdata/*", "test/fixtures/*", "tests/fixtures/*")

# A line holding this text is not checked.
IGNORE_MARKER = "atlasx: ignore"

_SKIPPED_DIRS = {"node_modules", "venv", "dist", "build", "__pycache__", "site-packages"}
_FENCE_OPEN = re.compile(r"^ *(`{3,}|~{3,})")
_FENCE_CLOSE = re.compile(r"^ *(`{3,}|~{3,})\s*$")
_LINK = re.compile(r"!?\[(?P<text>[^\]\n]*)\]\(\s*(?P<to><[^>\n]+>|[^)\s]+)(?:\s+[\"'(][^)\n]*)?\)")
_DEFINED = re.compile(r"^ {0,3}\[(?!\^)([^\]\n]+)\]:")
# A footnote, such as "[^1]: Some text", is not a link definition.
_REFERENCE = re.compile(r"^ {0,3}\[(?!\^)[^\]\n]+\]:\s*(<[^>\n]+>|\S+)")
_HEADING = re.compile(r"^ {0,3}#")
_CODE = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_PATH = re.compile(r"^(?:\./)?[\w.@+-]+(?:/[\w.@+-]+)+/?$")
# A part of a path that stands for a name of the reader's own, such as "foo", "xxx.py", "X.Y.Z" or
# "PROVIDER_NAME".  A word is one only by itself, and capitals only without an ending: foo-client is
# a folder, and MIME_TYPE.md a file.
_STANDS_FOR = re.compile(
    r"(?:^|/)(?:(?:foo|foobar|baz|xxx)(?:\.\w+)*|[A-Z_]+_(?:NAME|TYPE))(?=/|$)"
    r"|X{2,}(?![A-Za-z])|N{3,}(?![A-Za-z])|Y{4}(?![A-Za-z])|(?<![A-Za-z])X\.Y(?![A-Za-z])"
)
_FOLDERS_OF_CHANGES = frozenset({"changelogs", "releasenotes"})
_PAGES = (".md", ".mdx", ".markdown")
"""What the file of a page ends with, which its address on a website leaves out."""
_SITES = (".vitepress", ".vuepress", *(f"docusaurus.config.{end}" for end in ("js", "mjs", "ts")))
"""What is beside the docs of such a website, or above them."""
_LOCATION = re.compile(r"(?::\d+(?::\d+)?|#L\d+(?:-L?\d+)?)$")
_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s")


@dataclass(frozen=True)
class Finding:
    """A reference in a Markdown file to a path that does not exist."""

    doc: str
    """The Markdown file, relative to the root, with forward slashes."""
    line: int
    """The line it is on, counted from 1."""
    target: str
    """The missing path, relative to the root, with forward slashes."""
    kind: str
    """``link`` for a Markdown link, ``code`` for a path written as code."""
    repository: str = ""
    """The other repository it is missing from, as the docs call it; empty for this one."""
    moved_to: str = ""
    """Where git says this missing path moved, when known; empty otherwise."""


def check(
    root: Path,
    excludes: tuple[str, ...] = DEFAULT_EXCLUDES,
    links_only: bool = False,
    records: tuple[str, ...] = (),
    path_roots: tuple[str, ...] = (),
    others: Others | None = None,
    tree: Tree | None = None,
    docs: list[str] | None = None,
) -> tuple[list[Finding], int]:
    """The references to missing files in [root]'s Markdown files, and how many files were read.

    In the docs that [records] matches only links are checked: a record of the past names files
    that have gone since, on purpose.  A path written as code may also start from one of the
    folders [path_roots], and may be a path of one of the [others] that its paragraph names.
    [tree] is what exists under [root], when it is known already, and [docs] the Markdown files to
    read, when that is not every one of them.
    """
    root = root.resolve()
    tree = tree or Tree(root)
    if docs is None:
        docs = [doc for doc in markdown_files(root, tuple(excludes), tree) if not is_test_data(doc)]
    tops = top_folders(root)
    findings: list[Finding] = []
    for doc in docs:
        only = links_only or _excluded(doc, records)
        findings.extend(check_file(root, doc, tops, only, tree, path_roots, others))
    ignored = _git_ignored(root, sorted({finding.target for finding in findings}))
    kept = [finding for finding in findings if finding.target not in ignored]
    return _with_renames(root, kept), len(docs)


def top_folders(root: Path) -> set[str]:
    """The folders at the top of [root], one of which a path written as code starts with."""
    return {entry.name for entry in root.iterdir() if entry.is_dir()}


def is_test_data(doc: str) -> bool:
    """Whether [doc] is Markdown for a test to read, and not for a person."""
    return _excluded(doc, TEST_DATA) and not _is_a_readme(posixpath.basename(doc))


class Tree:
    """What exists under a root: git's list of its files when it has one, the disk otherwise.

    Looking a path up in git's list is far faster than asking the disk.  A path
    the list does not hold is still asked of the disk, so a file git ignores,
    such as build output, counts as present.

    With [staged] it is the commit being made that is looked at, whatever the disk holds: a page
    mended there and not staged is still broken in the commit, and what somebody else is writing
    is no part of it.
    """

    def __init__(self, root: Path, staged: bool = False, env: dict[str, str] | None = None) -> None:
        self.root = root
        self.staged = staged
        self.files: set[str] = set()
        self.folders: set[str] = set()
        self.casefolded_paths: set[str] = set()
        self.unadded: set[str] = set()
        """What the disk has and the commit being made has not: files never added, and folders of
        nothing else."""
        self._differing: set[str] = set()
        self._held: dict[str, bytes | None] = {}
        # A file that was deleted and not yet committed is still listed.
        asked = (
            [("--cached",), ("--others", "--exclude-standard"), ("--modified", "--deleted")]
            if staged
            else [("--cached", "--others", "--exclude-standard"), ("--deleted",)]
        )
        with ThreadPoolExecutor(max_workers=3) as pool:
            listed, *more = pool.map(lambda options: _git_files(root, *options, env=env), asked)
        self.in_git = listed is not None
        if listed is None:
            return
        if not staged:
            deleted = set(more[0] or ())
            self._hold(name for name in listed if name not in deleted)
            return
        self._hold(listed)
        unadded, differing = more
        self.unadded = {part for name in unadded or () for part in _with_folders(name)}
        self.unadded -= self.folders
        self._differing = set(differing or ())

    def _hold(self, names: Iterable[str]) -> None:
        """Take [names], paths from the root, as the files there are, with their folders."""
        for name in names:
            self.files.add(name)
            self.folders.update(_with_folders(name)[1:])
        self.casefolded_paths = {name.casefold() for name in self.files | self.folders}

    def exists(self, relative: str) -> bool:
        """Whether [relative], a path from the root with forward slashes, exists."""
        if relative in self.files or relative in self.folders or relative in ("", "."):
            return True
        if relative.casefold() in self.casefolded_paths or relative in self.unadded:
            return False
        return (self.root / relative).exists()

    def has_file(self, relative: str) -> bool:
        """Whether [relative] is a file that is there: in the commit being made, or on the disk."""
        return relative in self.files if self.staged else (self.root / relative).is_file()

    def read(self, relative: str) -> bytes | None:
        """What the file [relative] holds, or None when it is not there.

        It may be one of the repository that is not under the root, such as ``../tools/run.py``.
        """
        if self.staged and relative not in self.files:
            return _blobs(self.root, [f":{relative}"])[0] if relative.startswith("../") else None
        if relative in self._differing:
            if relative not in self._held:
                # With those of its kind: git takes as long for one file as for a hundred.
                ending = posixpath.splitext(relative)[1]
                names = [name for name in self._differing if posixpath.splitext(name)[1] == ending]
                blobs = _blobs(self.root, [f":./{name}" for name in names])
                self._held.update(zip(names, blobs, strict=True))
            return self._held[relative]
        try:
            return (self.root / relative).read_bytes()
        except OSError:
            return None

    def text(self, relative: str) -> str | None:
        """The text that the file [relative] holds, or None when it is not there or is no text."""
        held = self.read(relative)
        try:
            return None if held is None else held.decode("utf-8")
        except UnicodeDecodeError:
            return None

    def listed(self, relative: str) -> bool:
        """Whether [relative] is a file or folder that git lists, or on the disk outside git."""
        if self.in_git:
            return relative in self.files or relative in self.folders
        return (self.root / relative).exists()


class Others:
    """The other repositories that the docs speak of, each read when a path of it is first met."""

    def __init__(self, root: Path, repositories: Mapping[str, str]) -> None:
        self._folders = {name: root / folder for name, folder in repositories.items()}
        self._called = {
            name: re.compile(rf"(?<!\w){re.escape(name)}(?!\w)", re.I) for name in repositories
        }
        self._read: dict[str, tuple[Tree, set[str]] | None] = {}
        self.not_looked_for: Counter[str] = Counter()
        """How many paths nobody could look for, by the repository whose folder is not here."""

    def uncounted(self) -> Others:
        """The same repositories, as far as they were read, for a look that counts nothing."""
        same = Others(Path(), {})
        same._folders, same._called, same._read = self._folders, self._called, self._read
        return same

    def named_in(self, text: str) -> list[str]:
        """The repositories that [text] names."""
        return [name for name, called in self._called.items() if called.search(text)]

    def absent(self, names: list[str]) -> list[str]:
        """Those of [names] whose folder is not here, as on a machine that has this one alone."""
        return [name for name in names if self._tree(name) is None]

    def has(self, span: str, names: list[str]) -> bool:
        """Whether [span] is a path of one of [names]."""
        return any(_present(tree, "", path) for path, _, tree in self._paths(span, names))

    def could_have(self, span: str, names: list[str]) -> tuple[str, str] | None:
        """The path [span] is, and the first of [names] with the folder at the top that it names."""
        return next(((path, name) for path, name, _ in self._paths(span, names)), None)

    def _paths(self, span: str, names: list[str]) -> Iterator[tuple[str, str, Tree]]:
        for name in names:
            read = self._tree(name)
            path = _code_path(span, read[1]) if read else None
            if path is not None:
                yield path, name, read[0]

    def _tree(self, name: str) -> tuple[Tree, set[str]] | None:
        if name not in self._read:
            folder = self._folders[name]
            self._read[name] = None
            if folder.is_dir():
                tops = {entry.name for entry in folder.iterdir() if entry.is_dir()}
                self._read[name] = (Tree(folder, env=elsewhere()), tops)
        return self._read[name]


def _with_folders(name: str) -> list[str]:
    """The path [name] and every folder it is in, from the root."""
    parts = name.split("/")
    return [name, *("/".join(parts[:end]) for end in range(1, len(parts)))]


def markdown_files(root: Path, excludes: tuple[str, ...], tree: Tree | None = None) -> list[str]:
    """The Markdown files under [root] to read, relative to it, sorted.

    In a git repository these are the files git tracks or would add, so what
    ``.gitignore`` leaves out is left out here too.  Elsewhere they are every
    Markdown file outside hidden folders and the usual build and dependency
    folders.
    """
    tree = tree or Tree(root)
    if tree.in_git:
        found = [name for name in tree.files if name.lower().endswith((".md", ".markdown"))]
    else:
        found = _walked_markdown_files(root)
    return sorted(path for path in found if not _excluded(path, excludes))


class _HtmlLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.targets: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for attr, value in attrs:
            if not value:
                continue
            if attr in {"src", "href"}:
                self.targets.append(value)
            elif attr == "srcset":
                tokens = value.split()
                if tokens:
                    self.targets.append(tokens[0].rstrip(","))


def check_file(
    root: Path,
    doc: str,
    tops: set[str],
    links_only: bool = False,
    tree: Tree | None = None,
    path_roots: tuple[str, ...] = (),
    others: Others | None = None,
    text: str | None = None,
) -> list[Finding]:
    """The references to missing files in one Markdown file, [doc] relative to [root].

    Unless a code path starts with ./ or ../, it must start with one of the
    top-level folders in [tops], so examples such as ``path/to/file.py`` are skipped.  [text] is
    what the file holds, when that is not what is on the disk.
    """
    tree = tree or Tree(root)
    text = tree.text(doc) if text is None else text
    if text is None:
        return []
    base = (root / doc).parent
    folder = posixpath.dirname(doc)
    findings: list[Finding] = []
    seen: set[tuple[int, str]] = set()
    lines = text.splitlines()
    fenced = _fenced(lines)
    records_changes = _records_changes(doc)
    found = (_DEFINED.match(line) for number, line in enumerate(lines, 1) if number not in fenced)
    labels = {match.group(1).casefold() for match in found if match}
    # Link text that opened on an earlier line of this paragraph and has not closed yet.
    opened = ""

    def add(number: int, target: str, kind: str, repository: str = "") -> None:
        if (number, target) not in seen:
            seen.add((number, target))
            findings.append(Finding(doc, number, target, kind, repository))

    for number, line in enumerate(lines, 1):
        if number in fenced:
            opened = ""
            continue
        if not line.strip() or _HEADING.match(line):
            opened = ""
            continue
        if IGNORE_MARKER in line:
            opened = ""
            continue
        earlier = opened
        opened = _open_link_text(earlier, line)
        # Most lines hold no code, link or reference definition: skip them before any pattern.
        if "`" not in line and "](" not in line and "]:" not in line and "<" not in line:
            continue
        targets = []
        if "](" in line or "]:" in line or "<" in line:
            # Link syntax written as code, such as `[x](docs/x.md)`, is an example, not a link.
            prose = _CODE.sub(lambda match: " " * len(match.group(0)), line)
            targets = [match["to"] for match in _links(prose, labels)]
            reference = _REFERENCE.match(prose)
            if reference:
                targets.append(reference.group(1))
            if earlier:
                # A link whose text began on an earlier line ends on this one.
                joined = earlier + " " + prose
                targets += [
                    match["to"] for match in _links(joined, labels) if match.start() < len(earlier)
                ]
        if "<" in line:
            parser = _HtmlLinks()
            parser.feed(prose)
            targets.extend(parser.targets)
        for raw in targets:
            link = _link_path(raw)
            if link is None:
                continue
            resolved = _resolve(root, root if link.startswith("/") else base, link.lstrip("/"))
            if resolved is None or tree.exists(resolved) or _a_page(tree, doc, link):
                continue
            add(number, resolved, "link")
        # A record of what changed names files that went on purpose, though its links should work.
        if links_only or records_changes:
            continue
        about: list[str] | None = None
        for match in _CODE.finditer(line):
            span = match.group(1)
            path = _code_path(span, tops)
            if path is None and (others is None or "/" not in span):
                continue
            if _names_a_repository(line, match):
                continue
            if path is not None and path.startswith(("./", "../")):
                # The doc's folder is already in the resolved path. Don't try it twice.
                resolved = _resolve(root, base, path)
                if resolved is None or _present(tree, "", resolved):
                    continue
                if not _an_example(path):
                    add(number, resolved, "code")
                continue
            if path is not None and any(_present(tree, up, path) for up in (folder, *path_roots)):
                continue
            if others is not None:
                if path is None:
                    # `src/face.js` in `desk/README.md`: a path from the page's own folder, or from
                    # one above it, is this repository's, whatever another one has at its top.
                    beside = _code_path(span, {span.strip().split("/", 1)[0]})
                    ups = (folder, *path_roots)
                    if beside is not None and any(_present(tree, up, beside) for up in ups):
                        continue
                if about is None:
                    about = others.named_in(_paragraph(lines, number))
                if others.has(span, about):
                    continue
                absent = others.absent(about)
                if absent:
                    if path is not None:
                        others.not_looked_for[absent[0]] += 1
                    continue
                theirs = others.could_have(span, about)
                if theirs is not None:
                    add(number, theirs[0], "code", theirs[1])
                    continue
            if path is not None:
                add(number, path, "code")
    return findings


def _paragraph(lines: list[str], number: int) -> str:
    """The paragraph, list item or table row that line [number] of [lines], from 1, is in."""
    first = last = number - 1
    if lines[first].lstrip().startswith("|"):
        return lines[first]
    while first and not _ITEM.match(lines[first]) and _goes_on(lines[first - 1]):
        first -= 1
    while last + 1 < len(lines) and _goes_on(lines[last + 1]) and not _ITEM.match(lines[last + 1]):
        last += 1
    return "\n".join(lines[first : last + 1])


def _goes_on(line: str) -> bool:
    """Whether [line] can be a part of a paragraph."""
    return bool(line.strip()) and not _HEADING.match(line) and not line.lstrip().startswith("|")


def _links(line: str, labels: set[str]) -> Iterator[re.Match]:
    """The links in [line], of a doc that defines the [labels].

    In ``[Pino][pino](a library)`` the brackets in the middle are the name of a link, when it is
    defined, and what follows is prose.
    """
    for match in _LINK.finditer(line):
        by_name = line[match.start() - 1 : match.start()] == "]"
        if not (by_name and match["text"].casefold() in labels):
            yield match


def _fenced(lines: list[str]) -> set[int]:
    """The numbers of the [lines] of code blocks, those that open and close them included.

    A fence is read however far it is indented, as one in a list or in a site's note is.  As on
    GitHub, what closes it may be three spaces deeper than what it is in, and at most three when
    that is nothing, so an example in a block does not end the block; and a block in a list also
    ends where the list does, at a line that is not indented so far.
    """
    inside: set[int] = set()
    fence, indent = "", 0
    for number, line in enumerate(lines, 1):
        depth = len(line) - len(line.lstrip(" "))
        if fence and indent > 3 and line.strip() and depth < indent - 3 and line[0] != "\t":
            fence = ""
        fence_like = line[depth : depth + 3] in ("```", "~~~")
        if fence:
            inside.add(number)
            closing = _FENCE_CLOSE.match(line) if fence_like else None
            deepest = 3 if indent <= 3 else indent + 3
            if closing and closing.group(1).startswith(fence) and depth <= deepest:
                fence = ""
        elif fence_like:
            inside.add(number)
            fence, indent = _FENCE_OPEN.match(line).group(1), depth
    return inside


def _records_changes(doc: str) -> bool:
    """Whether [doc] is a changelog or release notes, or in a folder of them.

    A folder counts by its whole name: ``changelog-tool`` holds the docs of a tool.
    """
    *folders, name = doc.split("/")
    if ".changeset" in folders or not _FOLDERS_OF_CHANGES.isdisjoint(map(_plain, folders)):
        return True
    return _plain(name).startswith(("changelog", "releasenote"))


def _plain(name: str) -> str:
    """[name] as a person reads it: ``Release Notes`` and ``release-notes`` are the same."""
    return re.sub(r"[-_ .]", "", name).casefold()


def _a_page(tree: Tree, doc: str, link: str) -> bool:
    """Whether [link], which reaches no file of its own, is the address of a page or a file that
    is there on the website made from the docs.

    A website leaves out a page's ending, or writes ``.html`` for it, and then leaves out a folder
    called ``src``; reads what starts with ``/`` from the folder it is made from, or its ``public``
    or ``static``; and may show ``guide.md`` as the folder ``guide/``.  A link that names a file by
    its ending is one, as it is on GitHub, unless it starts with ``/`` and a website is made here.
    A README, and any doc at the top of the repository or in ``.github``, is read on GitHub, which
    does none of that.
    """
    folder, name = posixpath.split(doc)
    if folder in ("", ".github") or _is_a_readme(name):
        return False
    of_site = link.startswith("@site/")
    link = link.removeprefix("@site") if of_site else link
    page, ending = posixpath.splitext(link.strip("/") if link[0] == "/" else link.rstrip("/"))
    built = ending in (".html", ".htm")
    is_file = not built and re.match(r"\.[A-Za-z]", ending) is not None
    if link[0] == "/":
        starts = []
        for up in _above(folder):
            if not is_file or of_site or _is_of_a_site(tree, up):
                starts.append(up)
            starts += [posixpath.join(up, "public"), posixpath.join(up, "static")]
    elif is_file:
        return False
    elif built:
        starts = [folder, *([posixpath.dirname(folder)] if folder.endswith("/src") else [])]
    else:
        starts = [folder, posixpath.splitext(doc)[0]]
    files = [page + ending]
    if not is_file:
        inner = posixpath.join(posixpath.dirname(page), "src", posixpath.basename(page))
        stems = (page, inner) if built else (page + ending,)
        files += [stem + other for stem in stems for other in _PAGES]
    reached = (posixpath.normpath(posixpath.join(up, file)) for up in starts for file in files)
    return any(tree.listed(path) for path in reached if not path.startswith(".."))


def _is_a_readme(name: str) -> bool:
    """Whether a file called [name] is what GitHub shows for its folder, in any language."""
    return name.casefold().startswith("readme")


def _above(folder: str) -> list[str]:
    """[folder] and each folder above it, up to the root, which is ``""``."""
    found = [folder]
    while found[-1]:
        found.append(posixpath.dirname(found[-1]))
    return found


def _is_of_a_site(tree: Tree, folder: str) -> bool:
    """Whether a website that follows ``/guide/setup.md`` from its own top is made from [folder]."""
    return any(tree.listed(posixpath.join(up, name)) for up in _above(folder) for name in _SITES)


def _names_a_repository(line: str, code: re.Match) -> bool:
    """Whether [code] in [line] is the text of a link to the repository or the package it names:
    ``[`owner/name`](https://github.com/owner/name)``."""
    link = re.match(r"\]\(https?://[^/)\s]+/([^)\s#?]+?)(?:\.git)?/?[)#?]", line[code.end() :])
    return link is not None and link.group(1) == code.group(1)


def _an_example(path: str) -> bool:
    """Whether [path], written as code, is a single name after ``./`` that has no ending.

    ``./configure`` and ``./dist`` are what the reader runs or makes.  ``./install.sh`` is a file of
    the repository, and so is what is named with ``../``.
    """
    dots, _, named = path.rstrip("/").partition("/")
    return dots == "." and "/" not in named and not posixpath.splitext(named)[1]


def _present(tree: Tree, folder: str, path: str) -> bool:
    """Whether [path] exists from the root, from the doc's folder [folder] or from one above it,
    as a project inside the repository writes its own paths.

    A name such as ``internal/layout.AppID`` counts as present when the part
    before its last dot does: it names something inside that file or folder,
    and the part after the dot has a capital letter, which a file extension
    seldom has.
    """
    if tree.exists(path) or tree.exists(posixpath.join(folder, path)):
        return True
    above = posixpath.dirname(folder)
    while above:
        if tree.listed(posixpath.join(above, path)):
            return True
        above = posixpath.dirname(above)
    head, dot, symbol = path.rpartition(".")
    if not dot or "/" in symbol or not any(char.isupper() for char in symbol):
        return False
    return tree.exists(head) or tree.exists(posixpath.join(folder, head))


def _link_path(raw: str) -> str | None:
    """The file path a link target names, or None for a web link, an anchor or a pattern."""
    target = raw.strip()
    if target.startswith("<") and target.endswith(">"):
        target = target[1:-1].strip()
    if not target or target.startswith(("#", "//")) or _SCHEME.match(target):
        return None
    if "::" in target:
        # An item of a Rust crate, which its documentation links by name: tower_http::trace.
        return None
    target = unquote(target.split("#", 1)[0].split("?", 1)[0])
    if not target or any(char in target for char in "*{}$<>|"):
        return None
    return target


def _open_link_text(earlier: str, line: str) -> str:
    """The text from the last ``[`` of the paragraph so far that no ``]`` has closed yet.

    [earlier] is what an earlier line left open, and [line] the current line.
    Code spans are blanked first, so a ``[`` inside one opens nothing.
    """
    prose = _CODE.sub(lambda match: " " * len(match.group(0)), line)
    text = earlier + " " + prose if earlier else prose
    start = text.rfind("[")
    if start < 0 or "]" in text[start:]:
        return ""
    return text[start:]


def _code_path(span: str, tops: set[str]) -> str | None:
    """The repository path a code span names, or None when it does not look like one."""
    if "/" not in span:
        return None
    text = _LOCATION.sub("", span.strip())
    if not _PATH.match(text) or _STANDS_FOR.search(text):
        return None
    parts = text.rstrip("/").split("/")
    if parts[0] in (".", ".."):
        # Allow navigation, but still skip shortened examples such as ./src/.../app.py.
        if any(part.startswith("...") and set(part) == {"."} for part in parts):
            return None
        return text
    # What is in ".git" is git's own, and no file of the repository.
    if parts[0] not in tops or parts[0] == ".git" or any(set(part) == {"."} for part in parts):
        return None
    return text.rstrip("/")


def _resolve(root: Path, start: Path, target: str) -> str | None:
    """[target] from [start] as a path relative to [root], or None when it leaves [root]."""
    full = os.path.normpath(os.path.join(start, target))
    try:
        relative = os.path.relpath(full, root)
    except ValueError:
        return None
    if relative == os.pardir or relative.startswith(os.pardir + os.sep):
        return None
    return Path(relative).as_posix()


def _excluded(path: str, patterns: tuple[str, ...]) -> bool:
    """Whether [path] matches one of [patterns], at the top or in any folder."""
    return any(
        fnmatch.fnmatchcase(path, pattern) or fnmatch.fnmatchcase(path, "*/" + pattern)
        for pattern in patterns
    )


def _git_files(root: Path, *options: str, env: dict[str, str] | None = None) -> list[str] | None:
    """The files ``git ls-files`` lists under [root] with [options], or None outside git."""
    try:
        done = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", *options],
            capture_output=True,
            check=False,
            env=env,
        )
    except OSError:
        return None
    if done.returncode != 0:
        return None
    return [name for name in done.stdout.decode("utf-8", "replace").split("\0") if name]


def _git_ignored(root: Path, paths: list[str]) -> set[str]:
    """Those of [paths] that git ignores, such as build output, which a doc may name.

    Each is asked of as a file and as a folder: `dist/` in ``.gitignore`` is only about a folder,
    and git cannot see that a path that is not there would be one.
    """
    if not paths:
        return set()
    asked = [form for path in paths for form in (path, path + "/")]
    try:
        done = subprocess.run(
            ["git", "-C", str(root), "check-ignore", "-v", "-z", "--stdin"],
            input="\0".join(asked).encode("utf-8"),
            capture_output=True,
            check=False,
        )
    except OSError:
        return set()
    if done.returncode not in (0, 1):
        return set()
    # Four parts for each path: the file, the line and the pattern that matched, then the path.
    said = done.stdout.decode("utf-8", "replace").split("\0")
    return {
        path.rstrip("/")
        for pattern, path in zip(said[2::4], said[3::4], strict=False)
        # With "!" the pattern takes the path back.  And where a .gitignore's lines end in CRLF,
        # git takes an empty one for a pattern that any folder matches.
        if pattern and not pattern.startswith("!")
    }


def _walked_markdown_files(root: Path) -> list[str]:
    """Every Markdown file under [root] outside hidden, build and dependency folders."""
    found: list[str] = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = [name for name in dirs if not name.startswith(".") and name not in _SKIPPED_DIRS]
        for name in files:
            if name.lower().endswith((".md", ".markdown")):
                found.append(Path(folder, name).relative_to(root).as_posix())
    return found


def _git_renames(root: Path, missing: set[str]) -> dict[str, str]:
    """Return old_path -> new_path for staged or committed renames involving [missing]."""
    if not missing:
        return {}
    mapping: dict[str, str] = {}
    try:
        st = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        )
        if st.returncode != 0:
            return {}
        for line in st.stdout.splitlines():
            if line.startswith("R") and " -> " in line:
                old, new = line[3:].strip().split(" -> ", 1)
                old_p, new_p = old.strip('"').replace("\\", "/"), new.strip('"').replace("\\", "/")
                if old_p in missing:
                    mapping[old_p] = new_p
        still = missing - mapping.keys()
        if still:
            lg = subprocess.run(
                ["git", "log", "-M", "--diff-filter=R", "--name-status", "--pretty=format:"],
                cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
            )
            if lg.returncode == 0:
                for line in lg.stdout.splitlines():
                    parts = line.split("\t")
                    if len(parts) == 3 and parts[0].startswith("R"):
                        old_p, new_p = parts[1].replace("\\", "/"), parts[2].replace("\\", "/")
                        if old_p in still:
                            mapping.setdefault(old_p, new_p)
    except OSError:
        return {}
    return mapping


def _with_renames(root: Path, findings: list[Finding]) -> list[Finding]:
    missing = {f.target for f in findings if not f.repository}
    renames = _git_renames(root, missing)
    if not renames:
        return findings
    return [
        replace(f, moved_to=renames[f.target]) if not f.repository and f.target in renames else f
        for f in findings
    ]
