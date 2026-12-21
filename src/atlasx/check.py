"""Find the places in Markdown docs that point at files which no longer exist."""

from __future__ import annotations

import fnmatch
import os
import posixpath
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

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

# A line holding this text is not checked.
IGNORE_MARKER = "atlasx: ignore"

_SKIPPED_DIRS = {"node_modules", "venv", "dist", "build", "__pycache__", "site-packages"}
_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_FENCE_CLOSE = re.compile(r"^ {0,3}(`{3,}|~{3,})\s*$")
_LINK = re.compile(r"!?\[[^\]\n]*\]\(\s*(<[^>\n]+>|[^)\s]+)(?:\s+[\"'(][^)\n]*)?\)")
# A footnote, such as "[^1]: Some text", is not a link definition.
_REFERENCE = re.compile(r"^ {0,3}\[(?!\^)[^\]\n]+\]:\s*(<[^>\n]+>|\S+)")
_HEADING = re.compile(r"^ {0,3}#")
_CODE = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_PATH = re.compile(r"^(?:\./)?[\w.@+-]+(?:/[\w.@+-]+)+/?$")
_LOCATION = re.compile(r"(?::\d+(?::\d+)?|#L\d+(?:-L?\d+)?)$")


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


def check(
    root: Path, excludes: tuple[str, ...] = DEFAULT_EXCLUDES, links_only: bool = False
) -> tuple[list[Finding], int]:
    """The references to missing files in [root]'s Markdown files, and how many files were read."""
    root = root.resolve()
    tree = Tree(root)
    docs = markdown_files(root, tuple(excludes), tree)
    tops = {entry.name for entry in root.iterdir() if entry.is_dir()}
    findings: list[Finding] = []
    for doc in docs:
        findings.extend(check_file(root, doc, tops, links_only, tree))
    ignored = _git_ignored(root, sorted({finding.target for finding in findings}))
    return [finding for finding in findings if finding.target not in ignored], len(docs)


class Tree:
    """What exists under a root: git's list of its files when it has one, the disk otherwise.

    Looking a path up in git's list is far faster than asking the disk.  A path
    the list does not hold is still asked of the disk, so a file git ignores,
    such as build output, counts as present.
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self.files: set[str] = set()
        self.folders: set[str] = set()
        self.casefolded_paths: set[str] = set()
        with ThreadPoolExecutor(max_workers=2) as pool:
            listing = pool.submit(_git_files, root, "--cached", "--others", "--exclude-standard")
            # Deleted but not yet committed: git still lists it, the disk no longer has it.
            removed = pool.submit(_git_files, root, "--deleted")
            listed = listing.result()
            deleted = set(removed.result() or ())
        self.in_git = listed is not None
        if listed is None:
            return
        for name in listed:
            if name in deleted:
                continue
            self.files.add(name)
            parts = name.split("/")
            for end in range(1, len(parts)):
                self.folders.add("/".join(parts[:end]))

        self.casefolded_paths = {name.casefold() for name in self.files | self.folders}

    def exists(self, relative: str) -> bool:
        """Whether [relative], a path from the root with forward slashes, exists."""
        if relative in self.files or relative in self.folders or relative in ("", "."):
            return True
        if relative.casefold() in self.casefolded_paths:
            return False
        return (self.root / relative).exists()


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
    root: Path, doc: str, tops: set[str], links_only: bool = False, tree: Tree | None = None
) -> list[Finding]:
    """The references to missing files in one Markdown file, [doc] relative to [root].

    Unless a code path starts with ./ or ../, it must start with one of the
    top-level folders in [tops], so examples such as ``path/to/file.py`` are skipped.
    """
    try:
        text = (root / doc).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return []
    tree = tree or Tree(root)
    base = (root / doc).parent
    folder = posixpath.dirname(doc)
    findings: list[Finding] = []
    seen: set[tuple[int, str]] = set()
    fence = ""
    # Link text that opened on an earlier line of this paragraph and has not closed yet.
    opened = ""

    def add(number: int, target: str, kind: str) -> None:
        if (number, target) not in seen:
            seen.add((number, target))
            findings.append(Finding(doc, number, target, kind))

    for number, line in enumerate(text.splitlines(), 1):
        fence_like = line.lstrip(" ")[:3] in ("```", "~~~")
        if fence:
            closing = _FENCE_CLOSE.match(line) if fence_like else None
            if closing and closing.group(1)[0] == fence[0] and len(closing.group(1)) >= len(fence):
                fence = ""
            continue
        opening = _FENCE_OPEN.match(line) if fence_like else None
        if opening:
            fence = opening.group(1)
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
            targets = [match.group(1) for match in _LINK.finditer(prose)]
            reference = _REFERENCE.match(prose)
            if reference:
                targets.append(reference.group(1))
            if earlier:
                # A link whose text began on an earlier line ends on this one.
                joined = earlier + " " + prose
                targets += [
                    match.group(1)
                    for match in _LINK.finditer(joined)
                    if match.start() < len(earlier)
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
            if resolved is not None and not tree.exists(resolved):
                add(number, resolved, "link")
        if links_only:
            continue
        for match in _CODE.finditer(line):
            path = _code_path(match.group(1), tops)
            if path is None:
                continue
            if path.startswith(("./", "../")):
                # The doc's folder is already in the resolved path. Don't try it twice.
                resolved = _resolve(root, base, path)
                if resolved is not None and not _present(tree, "", resolved):
                    add(number, resolved, "code")
            elif not _present(tree, folder, path):
                add(number, path, "code")
    return findings


def _present(tree: Tree, folder: str, path: str) -> bool:
    """Whether [path] exists from the root or from the doc's folder [folder].

    A name such as ``internal/layout.AppID`` counts as present when the part
    before its last dot does: it names something inside that file or folder,
    and the part after the dot has a capital letter, which a file extension
    seldom has.
    """
    if tree.exists(path) or tree.exists(posixpath.join(folder, path)):
        return True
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
    if not _PATH.match(text):
        return None
    parts = text.rstrip("/").split("/")
    if parts[0] in (".", ".."):
        # Allow navigation, but still skip shortened examples such as ./src/.../app.py.
        if any(part.startswith("...") and set(part) == {"."} for part in parts):
            return None
        return text
    if parts[0] not in tops or any(set(part) == {"."} for part in parts):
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


def _git_files(root: Path, *options: str) -> list[str] | None:
    """The files ``git ls-files`` lists under [root] with [options], or None outside git."""
    try:
        done = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", *options],
            capture_output=True,
            check=False,
        )
    except OSError:
        return None
    if done.returncode != 0:
        return None
    return [name for name in done.stdout.decode("utf-8", "replace").split("\0") if name]


def _git_ignored(root: Path, paths: list[str]) -> set[str]:
    """Those of [paths] that git ignores, such as build output, which a doc may name."""
    if not paths:
        return set()
    try:
        done = subprocess.run(
            ["git", "-C", str(root), "check-ignore", "-z", "--stdin"],
            input="\0".join(paths).encode("utf-8"),
            capture_output=True,
            check=False,
        )
    except OSError:
        return set()
    if done.returncode not in (0, 1):
        return set()
    return {path for path in done.stdout.decode("utf-8", "replace").split("\0") if path}


def _walked_markdown_files(root: Path) -> list[str]:
    """Every Markdown file under [root] outside hidden, build and dependency folders."""
    found: list[str] = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = [name for name in dirs if not name.startswith(".") and name not in _SKIPPED_DIRS]
        for name in files:
            if name.lower().endswith((".md", ".markdown")):
                found.append(Path(folder, name).relative_to(root).as_posix())
    return found
