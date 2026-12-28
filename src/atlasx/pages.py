"""Which page describes which code, and whether the two change together.

A page says what it describes in a comment that does not show on it:

    <!-- atlasx: describes src/shop/refunds.py src/shop/ledger/ -->

Everything here follows from those comments: the code that no page describes, the code that
changed while its page did not, and the pages whose code has moved on since they last changed.
"""

from __future__ import annotations

import os
import posixpath
import re
from collections import defaultdict
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from atlasx.check import (
    _CODE,
    _SKIPPED_DIRS,
    DEFAULT_EXCLUDES,
    Finding,
    Tree,
    _excluded,
    _fenced,
    is_test_data,
    markdown_files,
)
from atlasx.git import RevisionError, _blobs, _changed, _git, _git_said, amends, parents
from atlasx.names import _base
from atlasx.questions import Answer, _plural, _row

_MARKER = re.compile(r"<!--\s*atlasx:\s*describes\b(.*?)-->", re.DOTALL)
# A path in the marker, in quotes when it holds a space.
_WRITTEN = re.compile(r'"([^"\n]+)"|([^\s"]+)')

CODE_EXTENSIONS = frozenset(
    {"py", "pyx", "rb", "php", "pl", "pm", "lua", "r", "jl", "sql", "graphql", "proto", "tf"}
    | {"js", "mjs", "cjs", "jsx", "ts", "mts", "cts", "tsx", "vue", "svelte", "astro"}
    | {"c", "h", "cc", "cpp", "cxx", "hh", "hpp", "hxx", "m", "mm", "swift", "rs", "go", "zig"}
    | {"java", "kt", "kts", "scala", "groovy", "clj", "cljs", "dart", "cs", "fs", "vb"}
    | {"ex", "exs", "erl", "hs", "ml", "mli", "elm", "el", "nim", "sol"}
    | {"sh", "bash", "zsh", "fish", "ps1", "psm1", "bat", "cmd"}
)
"""The extensions of the files counted as code, without the dot."""

_TEST_FOLDERS = frozenset({"test", "tests", "__tests__", "spec", "androidTest"})
# test_app.py, app_test.go, app.test.ts, app.spec.js, AppTest.kt and AppTests.swift.
_TEST_NAME = re.compile(
    r"^test_|^conftest\.py$|[_.](?:tests?|spec)\.\w+$|(?<=[a-z0-9])Tests?\.\w+$"
)
# Declarations and packed copies of code that is written elsewhere.
_NOT_WRITTEN = re.compile(r"\.d\.[cm]?ts$|\.min\.[cm]?js$")
_GENERATED = re.compile(
    rb"@generated\b|\bgenerated\b[^\n]*\bdo(?: not|n't)\s+(?:edit|modify|change)\b", re.IGNORECASE
)
_HEAD = 2048
"""How much of a file is read for a line saying that it is generated."""

# The line in a commit's message that says its docs need no change, and why.
_EXCUSE = re.compile(r"^docs:[ \t]*none\b[\s,:;.-]*(.*)$", re.IGNORECASE | re.MULTILINE)
EXCUSE_WORDS = 3
"""How many words the reason in that line needs."""
# What ``git merge --squash`` writes: the message of each commit it joins, four spaces in.
_SQUASHED = "Squashed commit of the following:"
_TAKES_BACK = re.compile(r"^This reverts commit ([0-9a-f]{7,64})", re.MULTILINE)
_FIXES = re.compile(r"(?:(?:fixup|squash|amend)! )+")
_FIXED_WITHIN = 500
"""How many commits back the one that a fixup names is looked for."""


@dataclass(frozen=True)
class Settings:
    """What counts as a page, and as code that needs one."""

    exclude: tuple[str, ...] = DEFAULT_EXCLUDES
    """Markdown files that are not read."""
    code: tuple[str, ...] = ()
    """More files to count as code, besides the usual extensions."""
    tests: tuple[str, ...] = ()
    """More files to count as tests, besides the usual names and folders."""
    pages_exclude: tuple[str, ...] = ()
    """Code that needs no page."""


@dataclass(frozen=True)
class Described:
    """One path that a page says it describes."""

    doc: str
    """The Markdown file, relative to the root, with forward slashes."""
    line: int
    """The line the path is on, counted from 1."""
    path: str
    """The path from the root, or as written when it leads out of the repository."""
    kind: str
    """``file``, ``folder`` or ``pattern``."""

    def holds(self, name: str) -> bool:
        """Whether the file [name], a path from the root, is what this describes."""
        if self.kind == "pattern":
            return _glob(self.path).match(name) is not None
        if self.kind == "folder":
            return self.path == "." or name.startswith(self.path + "/")
        return name == self.path

    @property
    def closeness(self) -> tuple[bool, int]:
        """How exactly this names what it describes: more for a file than for the folder it is
        in, and more for a folder than for the one around it."""
        if self.kind == "pattern":
            return False, len(re.split(r"[*?]", self.path, maxsplit=1)[0])
        return self.kind == "file", 0 if self.path == "." else len(self.path)


@dataclass(frozen=True)
class PageFinding:
    """Code without its page: no page describes it, or it changed and its page did not."""

    doc: str
    """The page that did not change; for code that no page describes, the code file itself."""
    line: int
    """The line that says what the page describes, counted from 1."""
    target: str
    """The code file, relative to the root, with forward slashes."""
    kind: str
    """``unchanged`` for a page that did not change with its code, ``undescribed`` for code
    that no page describes."""
    also: tuple[str, ...] = ()
    """The other pages that describe the file as closely: a change to one of them is enough."""


@dataclass(frozen=True)
class Excuse:
    """A commit that says its docs need no change."""

    commit: str
    """The commit, or nothing for the one being made."""
    subject: str
    why: str


@dataclass(frozen=True)
class Change:
    """What a change did to the code that pages describe."""

    findings: tuple[PageFinding, ...]
    excuses: tuple[Excuse, ...]
    """The commits whose reason was needed: without it their code would be in the findings."""
    code: int
    """How many files that a page describes changed."""
    skipped: str = ""
    """Why nothing was compared, when nothing was."""


@dataclass(frozen=True)
class Stale:
    """A page whose code changed since the page last did."""

    doc: str
    changed: str
    """The day the page's own words last changed, such as ``2026-12-20``."""
    commits: int
    """How many commits changed what it describes since then."""
    files: tuple[tuple[str, int], ...]
    """Each file they changed with in how many of them, the most changed first."""


class Pages:
    """What the pages of the repository at [root] describe, and the code it has."""

    def __init__(self, root: Path, settings: Settings | None = None, staged: bool = False) -> None:
        self.root = root.resolve()
        self.settings = settings or Settings()
        self.tree = Tree(self.root, staged)
        self.files = self.tree.files if self.tree.in_git else _walked_files(self.root)
        self.folders = self.tree.folders or {
            folder for name in self.files for folder in _folders_above(name)
        }
        docs = markdown_files(self.root, self.settings.exclude, self.tree)
        self.docs = [doc for doc in docs if not is_test_data(doc)]
        self._files: dict[str, list[Described]] = defaultdict(list)
        self._folders: dict[str, list[Described]] = defaultdict(list)
        self._patterns: list[Described] = []
        self.described: list[Described] = []
        for doc in self.docs:
            self._read(doc)
        self._generated = self._generated_files()

    def _read(self, doc: str) -> None:
        for each in described_in(doc, self.tree.text(doc) or "", self.folders):
            self.described.append(each)
            if each.kind == "pattern":
                self._patterns.append(each)
            elif each.kind == "folder":
                self._folders[each.path].append(each)
            else:
                self._files[each.path].append(each)

    def _generated_files(self) -> set[str]:
        """The code files that say at their top that a program writes them."""
        code = [name for name in self.files if self.is_code(name)]
        if self.tree.in_git and code:
            # Most files do not hold the word at all, and git finds those that do in one go.
            listed = _git(
                self.root, "grep", "-z", "-l", "-i", "-F", "-I", "--untracked", "-e", "generated"
            )
            holding = set((listed or "").split("\0"))
            code = [name for name in code if name in holding]
        return {name for name in code if _says_generated(_head(self.root / name))}

    # What a file is

    def is_code(self, name: str) -> bool:
        """Whether [name] is code that is not a test."""
        leaf = name.rsplit("/", 1)[-1]
        extension = leaf.rsplit(".", 1)[-1].lower() if "." in leaf else ""
        if _excluded(name, self.settings.code):
            return not self.is_test(name)
        if extension not in CODE_EXTENSIONS or _NOT_WRITTEN.search(leaf):
            return False
        return not self.is_test(name)

    def is_test(self, name: str) -> bool:
        parts = name.split("/")
        return (
            any(part in _TEST_FOLDERS for part in parts[:-1])
            or _TEST_NAME.search(parts[-1]) is not None
            or _excluded(name, self.settings.tests)
        )

    def is_generated(self, name: str) -> bool:
        return name in self._generated

    # What describes what

    def describing(self, name: str) -> list[Described]:
        """What says that it describes the file [name], the closest first.

        A folder or a pattern describes the code in it, without its tests and what a program
        writes; any other file is described only by its own path.
        """
        found = list(self._files.get(name, ()))
        if self.is_code(name) and not self.is_generated(name):
            for folder in _folders_above(name):
                found += self._folders.get(folder, ())
            found += self._folders.get(".", ())
            found += [each for each in self._patterns if each.holds(name)]
        found.sort(key=lambda each: (each.doc, each.line))
        return sorted(found, key=lambda each: each.closeness, reverse=True)

    def closest(self, name: str) -> list[Described]:
        """What describes the file [name] most closely: these pages change with it.

        A page about the whole folder does not have to change where another names the file.
        """
        found = self.describing(name)
        return [each for each in found if each.closeness == found[0].closeness]

    def code(self) -> list[str]:
        """The code that needs a page: not a test, not generated, and not left out by a setting."""
        return sorted(
            name
            for name in self.files
            if self.is_code(name)
            and not self.is_generated(name)
            and not _excluded(name, self.settings.pages_exclude)
        )

    def undescribed(self) -> list[PageFinding]:
        """The code that needs a page and has none."""
        return [
            PageFinding(name, 1, name, "undescribed")
            for name in self.code()
            if not self.describing(name)
        ]

    def by_page(self) -> dict[str, list[str]]:
        """Each page that describes something, with the files it describes."""
        found: dict[str, set[str]] = {each.doc: set() for each in self.described}
        for name in self.files:
            for each in self.describing(name):
                found[each.doc].add(name)
        return {doc: sorted(names) for doc, names in sorted(found.items())}

    def missing(self) -> list[Finding]:
        """The paths that a page says it describes and that are not there."""
        return [
            Finding(each.doc, each.line, each.path, "describes")
            for each in self.described
            if not self._there(each)
        ]

    def _there(self, each: Described) -> bool:
        if each.kind == "pattern":
            return any(each.holds(name) for name in self.files)
        return each.kind == "folder" or each.path in self.files or self.tree.exists(each.path)

    # Whether pages and code change together

    def compare(self, since: str | None = None, message: str | None = None) -> Change:
        """The code that a change touched while no page that describes it changed.

        With [since], the change is all that is new after the commit where it and HEAD meet, the
        files on the disk included.  Without it, the change is the commit being made: what is
        staged, with [message], its message.  Raises RevisionError when neither can be read.
        """
        if since is not None:
            base = _base(self.root, since)
            changed = _changed(self.root, base)
        else:
            if (_git(self.root, "rev-parse", "--is-inside-work-tree") or "").strip() != "true":
                raise RevisionError("--staged needs a git repository")
            if len(parents(self.root)) > 1:
                return Change((), (), 0, "this commit is a merge, and its parts were compared")
            base = "HEAD"
            changed = _changed(self.root, "--cached")
        late, touched = self._late(changed, base, staged=since is None)
        if since is None:
            late = self._late_with_what_it_joins(late, message or "")
            excuses, late = _excused_by_message(late, message or "", self.root)
        else:
            excuses, late = self._excused_by_commits(late, base)
        findings = []
        for name, pages in late.items():
            docs = list(dict.fromkeys(each.doc for each in pages))
            findings.append(PageFinding(docs[0], pages[0].line, name, "unchanged", tuple(docs[1:])))
        return Change(tuple(findings), tuple(excuses), touched)

    def _late(
        self, changed: dict[str, str], base: str, staged: bool
    ) -> tuple[dict[str, list[Described]], int]:
        """The code among [changed] none of whose pages changed since [base], with those pages, and
        how much code that a page describes there is among it."""
        late: dict[str, list[Described]] = {}
        touched = 0
        rewritten = self._rewritten(changed, base, staged)
        for name, status in sorted(changed.items()):
            pages = self.closest(name)
            if status == "D":
                # One that is gone and named by its own path is reported as missing already.
                pages = [each for each in pages if each.kind != "file"]
                if pages and self._was_generated(base, name):
                    continue
            if not pages:
                continue
            touched += 1
            if not any(each.doc in rewritten for each in pages):
                late[name] = pages
        return late, touched

    def _late_with_what_it_joins(
        self, late: dict[str, list[Described]], message: str
    ) -> dict[str, list[Described]]:
        """What is left of [late] when the commit being made is one with an earlier commit.

        ``--amend`` makes the last one again, and one that ``--fixup`` made is to become a part of
        the commit it names: the page may have changed there.
        """
        if late and amends(self.root):
            above = _git(self.root, "rev-parse", "HEAD^@") or ""
            if len(above.split()) == 1:
                whole, _ = self._late(
                    _changed(self.root, "--cached", "HEAD^"), "HEAD^", staged=True
                )
                late = {name: pages for name, pages in late.items() if name in whole}
            elif not above:
                # The first commit there is: everything in it came together.
                late = {}
        if late and (fixing := _FIXES.match(message)):
            named = message[fixing.end() :].partition("\n")[0].strip()
            commits = [
                commit
                for commit in _log(self.root, "HEAD", most=_FIXED_WITHIN)
                if named and (_FIXES.sub("", commit.subject) == named or commit.name == named)
            ]
            joined = {name for commit in commits for name in commit.files}
            late = {
                name: pages
                for name, pages in late.items()
                if not any(each.doc in joined for each in pages)
                and not any(commit.why for commit in commits)
            }
        return late

    def _rewritten(self, changed: dict[str, str], base: str, staged: bool) -> set[str]:
        """The pages among [changed] whose words changed, not only what they say they describe."""
        docs = sorted({each.doc for each in self.described} & changed.keys())
        prefix = (_git(self.root, "rev-parse", "--show-prefix") or "").strip()
        before = _blobs(self.root, [f"{base}:{prefix}{doc}" for doc in docs]) if docs else []
        if staged:
            now = _blobs(self.root, [f":{prefix}{doc}" for doc in docs]) if docs else []
        else:
            now = [_bytes(self.root / doc) for doc in docs]
        return {
            doc
            for doc, old, new in zip(docs, before, now, strict=True)
            if old is None or _words(old) != _words(new)
        }

    def _was_generated(self, base: str, name: str) -> bool:
        prefix = (_git(self.root, "rev-parse", "--show-prefix") or "").strip()
        before = _blobs(self.root, [f"{base}:{prefix}{name}"])[0]
        return before is not None and _says_generated(before[:_HEAD])

    def _excused_by_commits(
        self, late: dict[str, list[Described]], base: str
    ) -> tuple[list[Excuse], dict[str, list[Described]]]:
        """Which of [late] is left once the commits since [base] that give a reason are taken out.

        A file is excused only when every commit that changed it gives one, and it has no change
        that is not committed yet.
        """
        if not late:
            return [], late
        uncommitted = _changed(self.root, "HEAD").keys()
        commits = _log(self.root, f"{base}..HEAD")
        used: dict[str, Excuse] = {}
        left: dict[str, list[Described]] = {}
        for name, pages in late.items():
            by = [commit for commit in commits if name in commit.files]
            if not by or name in uncommitted or any(commit.why is None for commit in by):
                left[name] = pages
                continue
            for commit in by:
                used[commit.name] = Excuse(commit.name, commit.subject, commit.why or "")
        return list(used.values()), left

    # Which pages have fallen behind

    def stale(self) -> list[Stale]:
        """The pages whose code changed in some commit after the page last did, the most first.

        As when a change is compared, a commit that changed another page of the same file with it,
        or that says why its docs need no change, does not count.
        """
        if (_git(self.root, "rev-parse", "--is-inside-work-tree") or "").strip() != "true":
            raise RevisionError("atlasx stale needs a git repository")
        if _git(self.root, "rev-parse", "--verify", "--quiet", "HEAD") is None:
            return []
        lines: dict[str, list[Described]] = defaultdict(list)
        for each in self.described:
            lines[each.doc].append(each)
        # One whose words are changed and not committed yet is being brought up to date.
        now = self._rewritten(_changed(self.root, "HEAD"), "HEAD", staged=False)
        last = self._last_rewritten([doc for doc in lines if doc not in now])

        def since(doc: str) -> dict[str, set[str]]:
            """Each file [doc] describes that changed since it did, with the commits."""
            found: dict[str, set[str]] = defaultdict(set)
            paths = [_pathspec(each) for each in lines[doc]]
            for commit in _log(self.root, f"{last[doc][0]}..HEAD", paths):
                if commit.why is None:
                    for name in commit.files:
                        if any(each.doc == doc for each in self.closest(name)):
                            found[name].add(commit.name)
            return found

        with ThreadPoolExecutor(max_workers=8) as pool:
            behind = dict(zip(last, pool.map(since, last), strict=True))
        found = []
        for doc, files in behind.items():
            left: dict[str, set[str]] = {}
            for name, commits in files.items():
                for other in {each.doc for each in self.closest(name)} - {doc}:
                    # Another page of the same file that went along with a commit answers for it.
                    commits = commits & behind.get(other, {}).get(name, set())
                if commits:
                    left[name] = commits
            if left:
                each_file = sorted(
                    ((name, len(commits)) for name, commits in left.items()),
                    key=lambda item: (-item[1], item[0]),
                )
                total = len(set().union(*left.values()))
                found.append(Stale(doc, last[doc][1], total, tuple(each_file)))
        return sorted(found, key=lambda each: (-each.commits, each.doc))

    def _last_rewritten(self, docs: list[str]) -> dict[str, tuple[str, str]]:
        """For each of [docs] that is committed, the last commit that changed its own words, and
        its day.  A commit that only changed what the page says it describes is passed over."""
        if not docs:
            return {}
        history: dict[str, list[tuple[str, str]]] = {doc: [] for doc in docs}
        for commit in _log(self.root, "HEAD", [f":(literal){doc}" for doc in docs]):
            for name in commit.files:
                if name in history:
                    history[name].append((commit.name, commit.day))
        prefix = (_git(self.root, "rev-parse", "--show-prefix") or "").strip()
        found: dict[str, tuple[str, str]] = {}
        waiting = [doc for doc in docs if history[doc]]
        place = 0
        while waiting:
            objects = []
            for doc in waiting:
                name = history[doc][place][0]
                objects += [f"{name}:{prefix}{doc}", f"{name}^:{prefix}{doc}"]
            blobs = _blobs(self.root, objects)
            left = []
            for number, doc in enumerate(waiting):
                after, before = blobs[2 * number], blobs[2 * number + 1]
                oldest = place == len(history[doc]) - 1
                if before is None or oldest or _words(before) != _words(after):
                    found[doc] = history[doc][place]
                else:
                    left.append(doc)
            waiting = left
            place += 1
        return found


def pages(known: Pages, text: str) -> Answer:
    """Which page describes the file [text]?"""
    path = posixpath.normpath(text.strip().replace("\\", "/").removeprefix("./"))
    named = [path] if path in known.files else []
    named = named or sorted(name for name in known.files if name.endswith("/" + path))
    if len(named) != 1:
        said = "is not a file here" if not named else f"names {len(named)} files: give the path"
        rows = [_row(name, None, "") for name in named]
        return Answer("pages", text, f"{text} {said}", rows, known=False)
    name = named[0]
    rows = [
        _row(each.doc, each.line, "" if each.kind == "file" else f"describes {each.path}")
        for each in known.describing(name)
    ]
    docs = len({row["file"] for row in rows})
    if rows:
        closest = list(dict.fromkeys(each.doc for each in known.closest(name)))
        note = None
        if docs > 1:
            note = f"When the file changes, {' or '.join(closest)} changes with it."
        verb = "describes" if docs == 1 else "describe"
        return Answer("pages", text, f"{name}: {_plural(docs, 'page')} {verb} it", rows, note)
    note = None
    if known.is_generated(name):
        note = "A program writes it, so it needs none."
    elif not known.is_code(name) or _excluded(name, known.settings.pages_exclude):
        note = "It needs none."
    return Answer("pages", text, f"{name}: no page describes it", note=note)


# Reading a page


def described_in(doc: str, text: str, folders: set[str]) -> list[Described]:
    """What the page [doc], which holds [text], says it describes, where [folders] are there."""
    if "atlasx:" not in text:
        return []
    found = []
    for written, line in marked(text):
        path = _from_root(doc, written)
        if path is None:
            found.append(Described(doc, line, written, "file"))
        elif "*" in path or "?" in path:
            found.append(Described(doc, line, path, "pattern"))
        elif path == "." or path in folders:
            found.append(Described(doc, line, path, "folder"))
        else:
            found.append(Described(doc, line, path, "file"))
    return found


def marked(text: str) -> list[tuple[str, int]]:
    """Each path that the Markdown [text] says it describes, with its line.

    A marker in a code block, or written as code, is an example.
    """
    readable = _without_code(text)
    found = []
    for marker in _MARKER.finditer(readable):
        for written in _WRITTEN.finditer(readable, marker.start(1), marker.end(1)):
            line = readable.count("\n", 0, written.start()) + 1
            found.append((written.group(1) or written.group(2), line))
    return found


def _without_code(text: str) -> str:
    """[text] with its code blocks and code spans blanked, each line where it was."""
    lines = text.splitlines()
    fenced = _fenced(lines)
    return "\n".join(
        "" if number in fenced else _CODE.sub(lambda match: " " * len(match.group(0)), line)
        for number, line in enumerate(lines, 1)
    )


def _words(data: bytes | None) -> list[str]:
    """A page's own lines: without what it says it describes, and without empty lines."""
    text = _MARKER.sub("", (data or b"").decode("utf-8", "replace"))
    return [line.rstrip() for line in text.splitlines() if line.strip()]


def _from_root(doc: str, written: str) -> str | None:
    """[written] in [doc] as a path from the root, or None when it leads out of the repository.

    It is read from the root, or from the doc's folder when it starts with ``./`` or ``../``.
    """
    folder = posixpath.dirname(doc) if written.startswith(("./", "../")) else ""
    path = posixpath.normpath(posixpath.join(folder, written.lstrip("/")))
    return None if path == ".." or path.startswith("../") else path


_globs: dict[str, re.Pattern[str]] = {}


def _glob(pattern: str) -> re.Pattern[str]:
    """[pattern] as a regular expression: ``*`` and ``?`` stay inside a folder, ``**`` does not.

    Nothing else is special: a file may be named ``[id].tsx``.
    """
    known = _globs.get(pattern)
    if known is None:
        parts = re.split(r"(\*\*/|\*\*|\*|\?)", pattern)
        special = {"**/": r"(?:[^/]+/)*", "**": r".*", "*": r"[^/]*", "?": r"[^/]"}
        known = re.compile("".join(special.get(part, re.escape(part)) for part in parts) + r"\Z")
        _globs[pattern] = known
    return known


def _pathspec(each: Described) -> str:
    """What to ask git for, to see the commits that changed what [each] describes."""
    if each.kind == "pattern":
        return ":(glob)" + each.path.replace("[", r"\[")
    return ":(literal)" + each.path


# Reading files


def _folders_above(name: str) -> list[str]:
    """Every folder [name] is in, the closest first."""
    parts = name.split("/")[:-1]
    return ["/".join(parts[:end]) for end in range(len(parts), 0, -1)]


def _walked_files(root: Path) -> set[str]:
    """Every file under [root] outside hidden, build and dependency folders."""
    found: set[str] = set()
    for folder, dirs, files in os.walk(root):
        dirs[:] = [name for name in dirs if not name.startswith(".") and name not in _SKIPPED_DIRS]
        found.update(Path(folder, name).relative_to(root).as_posix() for name in files)
    return found


def _bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _head(path: Path) -> bytes:
    try:
        with path.open("rb") as file:
            return file.read(_HEAD)
    except OSError:
        return b""


def _says_generated(head: bytes) -> bool:
    return _GENERATED.search(head) is not None


# Reading git


@dataclass(frozen=True)
class _Commit:
    name: str
    day: str
    subject: str
    why: str | None
    """Why its docs need no change, when its message says so."""
    files: frozenset[str]


def excuse_in(message: str) -> str | None:
    """The reason a commit's [message] gives for leaving the docs as they are, or None.

    It is a line such as ``Docs: none, only the formatting changed``.  A reason of fewer than
    three words is no reason.
    """
    if message.lstrip().startswith(_SQUASHED):
        message = re.sub(r"^ {4}", "", message, flags=re.MULTILINE)
    for match in _EXCUSE.finditer(message):
        why = match.group(1).strip()
        if len(why.split()) >= EXCUSE_WORDS:
            return why
    return None


def _reasons(root: Path, messages: list[str]) -> list[str | None]:
    """The reason that each of [messages] gives, as excuse_in reads it.

    A commit that takes another one back needs none of its own when that one gave a reason: what
    needed no page to go in needs none to go out.
    """
    reasons = [excuse_in(message) for message in messages]
    back = {
        number: taken.group(1)
        for number, message in enumerate(messages)
        if reasons[number] is None and (taken := _TAKES_BACK.search(message))
    }
    if back:
        for number, held in zip(back, _blobs(root, list(back.values()), b"commit"), strict=True):
            if held is not None:
                said = held.decode("utf-8", "replace").partition("\n\n")[2]
                reasons[number] = excuse_in(said)
    return reasons


def _excused_by_message(
    late: dict[str, list[Described]], message: str, root: Path
) -> tuple[list[Excuse], dict[str, list[Described]]]:
    if not late:
        return [], late
    why = _reasons(root, [message])[0]
    if why is None:
        return [], late
    subject = next((line for line in message.splitlines() if line.strip()), "").strip()
    return [Excuse("", subject, why)], {}


def _log(
    root: Path, revisions: str, paths: Iterable[str] = (), most: int | None = None
) -> list[_Commit]:
    """The commits in [revisions] that changed one of [paths], the newest first, at [most] so many.

    Each holds the files it changed among them.  A merge holds none: what it brought in is in
    the commits it merged.
    """
    # On its standard input, as a repository can have more pages than a command line has room for.
    listed = _git_said(
        root,
        "log",
        "-z",
        "--no-show-signature",
        *(() if most is None else (f"--max-count={most}",)),
        "--no-renames",
        "--name-only",
        "--relative",
        "--format=%x1e%H%x1f%cs%x1f%s%x1f%B%x1f",
        "--stdin",
        given="\n".join([revisions, "--", *paths]) + "\n",
    )
    records = [record.split("\x1f", 4) for record in listed.split("\x1e")[1:]]
    reasons = _reasons(root, [message for _, _, _, message, _ in records])
    found = []
    for (name, day, subject, _, files), why in zip(records, reasons, strict=True):
        names = frozenset(each.strip("\n") for each in files.split("\0") if each.strip("\n"))
        found.append(_Commit(name, day, subject, why, names))
    return found
