"""Find the names a doc still cites in code that the code no longer defines.

A check of what a doc names now cannot work: docs hold many words in code that were
never code, such as package names, settings of other tools and classes from
libraries, and nothing tells them apart from a stale name.  A change can be
detected: a name the code defined at an earlier revision, no longer defines, and
a doc still cites.  git holds the earlier revision, so nothing needs to be stored.
"""

from __future__ import annotations

import posixpath
import re
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from atlasx.check import (
    _CODE,
    IGNORE_MARKER,
    TEST_DATA,
    Tree,
    _excluded,
    _fenced,
    _plain,
    _records_changes,
    is_test_data,
    markdown_files,
)
from atlasx.git import RevisionError, _blobs, _git, parents
from atlasx.languages import READERS, reader_of
from atlasx.reader import Reader

# A dotted name such as `check`, `atlasx.check.Tree` or `Tree.exists`.
_DOTTED = re.compile(r"(?!\d)\w+(?:\.(?!\d)\w+)*")
# The same with the signs of other languages: `Tree::open`, `Tree#open` or `check!`.
_SIGNED = re.compile(r"(?:::)?(?!\d)\w+(?:(?:\.|::|#)(?!\d)\w+)*!?")
_JOINS = re.compile(r"\.|::|#")
# A type whose method is called through a pointer, as Go writes it: `(*Ledger).Post`.
_POINTER = re.compile(r"^((?:\w+\.)?)\(\*(\w+)\)\.")


# A macro called with other brackets than round ones: `check![1, 2]`.
_CALLED = re.compile(r"([\w:]+!)\s*[\[{]")

# A doc whose job is the past names deleted code on purpose: a changelog, release notes, a
# migration or upgrade guide.  Its paths are still checked; its names are not.  Each word is
# matched against a file or folder name with its extension, case, "-", "_" and spaces left out.
PAST_DOC_NAMES = frozenset(
    {"breakingchanges", "changelog", "changes", "history", "news", "releases", "releasenotes"}
    | {"whatsnew"}
)
PAST_DOC_PARTS = ("migrat", "upgrad")

# What follows the last dot of a file's name, as a doc may write it without its folder.
_FILE_ENDINGS = frozenset(
    {ending.removeprefix(".") for reader in READERS for ending in reader.ENDINGS}
    | {"astro", "css", "html", "json", "less", "map", "md", "mdx", "scss", "svelte", "vue", "wasm"}
    | {"c", "cc", "cpp", "cs", "dart", "go", "h", "java", "kt", "php", "rb", "rs", "sql", "swift"}
)


# Code in these shows how the project's own is used.  In `com/example` it is a package instead, the
# one that new projects in Java and Kotlin are made with.
_EXAMPLES = re.compile(r"(?:^|/)(?<!\bcom/)(?<!\bnet/)(?<!\borg/)[Ee]xamples?/$")


def about_the_past(doc: str) -> bool:
    """Whether [doc], a Markdown path from the root, is a record of the past.

    ``CHANGES.md``, ``docs/release-notes/2.0.md``, ``docs/migration.md`` and
    ``docs/upgrade-guides.md`` are; ``docs/guide.md`` is not.
    """
    if _records_changes(doc):
        return True
    parts = doc.split("/")
    parts[-1] = posixpath.splitext(parts[-1])[0]
    for part in parts:
        word = _plain(part)
        if word in PAST_DOC_NAMES or any(piece in word for piece in PAST_DOC_PARTS):
            return True
    return False


@dataclass(frozen=True)
class NameFinding:
    """A doc that names, in code, something the code no longer defines."""

    doc: str
    """The Markdown file, relative to the root, with forward slashes."""
    line: int
    """The line it is on, counted from 1."""
    target: str
    """The name as the doc writes it, without a call's brackets or a decorator's ``@``."""
    kind: str
    """Always ``name``."""
    was_in: str
    """The file that defined it at the earlier revision, relative to the root."""


@dataclass(frozen=True)
class _Gone:
    """A name that a file defined at the base and no longer defines."""

    qualname: tuple[str, ...]
    """``("check",)`` for a function, ``("Tree", "exists")`` for a method."""
    is_class: bool
    file: str
    modules: frozenset[str]
    """What can come before the name, such as ``atlasx.check`` and ``check``."""
    reader: Reader
    """The language it was defined in."""
    apart: str | None = None
    """For a test, test data or an example, the folder of them, with a slash after it."""

    def meant_in(self, doc: str, before: int) -> bool:
        """Whether [doc] can mean this name, when it writes so many words [before] it.  Of a test's
        or an example's own names only a doc beside it or above it in the folder of tests or
        examples does: elsewhere a doc that writes ``user`` or ``app.load`` nearly always means
        something else.  Two words more, as in ``shop.test_client.Client``, say which it is."""
        if self.apart is None or before > 1:
            return True
        folder = posixpath.dirname(doc) + "/"
        return folder.startswith(self.apart) and self.file.startswith(folder)

    @property
    def word(self) -> str:
        """The name's own last word: ``check`` for a macro that is written ``check!``."""
        return self.qualname[-1].removesuffix("!")

    @property
    def words(self) -> tuple[str, ...]:
        """The words that must all be there for the name to be: of ``Ledger.post``, both, as
        another class may have a ``post``."""
        return (*self.qualname[:-1], self.word)


def check_names(
    root: Path,
    since: str,
    excludes: tuple[str, ...],
    names_excludes: tuple[str, ...] = (),
    index: str = "",
    tests: tuple[str, ...] = (),
) -> list[NameFinding]:
    """The places in [root]'s docs that name, in code, what its code no longer defines.

    The code is compared between the point where [since] and ``HEAD`` meet and the
    files on the disk now.  The docs read are those [excludes] leave, less the
    records of the past and those [names_excludes] matches.  [index] is where the
    atlas is kept, which holds every name the docs cite and says nothing of the
    code.  [tests] match more files that are tests, as the setting does.  Raises
    RevisionError when that comparison cannot be made.
    """
    root = root.resolve()
    base = _base(root, since)
    return _names_since(root, base, excludes, names_excludes, index, tests, Tree(root))


def check_staged_names(
    root: Path,
    excludes: tuple[str, ...],
    names_excludes: tuple[str, ...] = (),
    index: str = "",
    tests: tuple[str, ...] = (),
    tree: Tree | None = None,
) -> list[NameFinding]:
    """The same for the commit being made, which is what [tree] holds.

    A merge is compared with each side it joins.  A name that one side had lost already, while
    that side's doc went on naming it, is no fault of the merge.
    """
    root = root.resolve()
    tree = tree or Tree(root, staged=True)
    sides = {
        side: _names_since(root, side, excludes, names_excludes, index, tests, tree)
        for side in parents(root)
    }
    found = sorted({finding for each in sides.values() for finding in each}, key=_place)
    if len(sides) == 1 or not found:
        return found
    docs = sorted({finding.doc for finding in found})
    prefix = (_git(root, "rev-parse", "--show-prefix") or "").strip()
    stale: set[tuple[str, str]] = set()
    for side, lost in sides.items():
        # What the side itself still defined is gone only now, though its docs named it.
        its_own = {(finding.doc, finding.target) for finding in lost}
        texts = _blobs(root, [f"{side}:{prefix}{doc}" for doc in docs])
        for doc, blob in zip(docs, texts, strict=True):
            for _, span in _code_spans((blob or b"").decode("utf-8", "replace")):
                named = (doc, _name_in(span) or "")
                if named not in its_own:
                    stale.add(named)
    kept: dict[tuple[str, int, str], NameFinding] = {}
    for finding in found:
        if (finding.doc, finding.target) not in stale:
            kept.setdefault(_place(finding), finding)
    return list(kept.values())


def _place(finding: NameFinding) -> tuple[str, int, str]:
    return finding.doc, finding.line, finding.target


def _names_since(
    root: Path,
    base: str,
    excludes: tuple[str, ...],
    names_excludes: tuple[str, ...],
    index: str,
    tests: tuple[str, ...],
    tree: Tree,
) -> list[NameFinding]:
    """The places in the docs of [tree] that name what the code defined at the commit [base] and
    defines no longer."""
    gone = _gone_names(root, base, tests, tree)
    if not gone:
        return []
    by_last: dict[str, list[_Gone]] = {}
    for entry in gone:
        by_last.setdefault(entry.word, []).append(entry)
    # A class that went takes every `Class.attribute` written of it along.
    classes = [entry for entry in gone if entry.is_class]

    cited: list[tuple[str, int, str, _Gone]] = []
    for doc in markdown_files(root, excludes, tree):
        if about_the_past(doc) or is_test_data(doc):
            continue
        if _excluded(doc, names_excludes):
            continue
        for number, span in _code_spans(tree.text(doc) or ""):
            name = _name_in(span)
            if name is None:
                continue
            entry = _match(name, by_last, classes, doc)
            if entry is not None:
                cited.append((doc, number, name, entry))
    if not cited:
        return []

    still = {
        reader.SECTION: _still_there(
            root,
            {word for *_, entry in cited if entry.reader is reader for word in entry.words},
            reader,
            index,
            base,
            tree,
        )
        for reader in READERS
    }
    findings: list[NameFinding] = []
    seen: set[tuple[str, int, str]] = set()
    for doc, number, name, entry in cited:
        # Defined anywhere now, under any module or class: it moved rather than went.
        there = still[entry.reader.SECTION].issuperset(entry.words)
        if there or (doc, number, name) in seen:
            continue
        seen.add((doc, number, name))
        findings.append(NameFinding(doc, number, name, "name", entry.file))
    return findings


def _base(root: Path, since: str) -> str:
    """The commit where [since] and HEAD meet, which the code is compared from."""
    if (_git(root, "rev-parse", "--is-inside-work-tree") or "").strip() != "true":
        raise RevisionError("--since needs a git repository")
    # With ^{commit} after it, even a revision that starts with "-" is never read as an option.
    commit = _git(root, "rev-parse", "--verify", "--quiet", since + "^{commit}")
    if commit is None:
        raise RevisionError(f"{since} is not a commit in this repository")
    if _git(root, "rev-parse", "--verify", "--quiet", "HEAD") is None:
        raise RevisionError("this repository has no commit yet to compare with")
    meeting = _git(root, "merge-base", commit.strip(), "HEAD")
    if meeting is None:
        raise RevisionError(
            f"{since} and HEAD share no history in this clone; fetch more of it "
            "(in GitHub Actions, check out with fetch-depth: 0)"
        )
    return meeting.strip()


def _gone_names(root: Path, base: str, tests: tuple[str, ...], tree: Tree) -> list[_Gone]:
    """The names the code files changed since [base] defined then and no longer define."""
    # Added files held no names at the base, and a commit can add thousands of them.
    shown = ("--name-only", "--no-renames", "--diff-filter=a", "--relative", "-z")
    listed = _git(root, "diff", *(("--cached",) if tree.staged else ()), *shown, base)
    changed = sorted((listed or "").split("\0"))
    files = [(name, reader) for reader in READERS for name in changed if reader_of(name) is reader]
    if not files:
        return []
    prefix = (_git(root, "rev-parse", "--show-prefix") or "").strip()
    sources = _blobs(root, [f"{base}:{prefix}{path}" for path, _ in files])
    gone: list[_Gone] = []
    for (path, reader), before_source in zip(files, sources, strict=True):
        if before_source is None:
            continue
        before = reader.definitions(path, before_source)
        if before is None:
            continue
        now: set[tuple[str, ...]] = set()
        if tree.has_file(path):
            source = tree.read(path)
            bound = None if source is None else reader.bindings(path, source)
            if bound is None:
                # Not readable now, or able to define any name at run time: no telling.
                continue
            now = bound
        lost = sorted((name, held) for name, held in before.items() if name not in now)
        if lost:
            modules = reader.prefixes(path) | reader.called(root, path, before_source)
            apart = _apart(path, reader, tests)
            gone += [_Gone(name, held, path, modules, reader, apart) for name, held in lost]
    return gone


def _apart(path: str, reader: Reader, tests: tuple[str, ...]) -> str | None:
    """The outermost folder of tests, test data or examples that holds the code file [path], with a
    slash after it; for a test that only its name tells, the folder it is in; None for the
    project's own code."""
    folder, name = posixpath.split(path)
    # A name that says nothing, so that only the folder can tell.
    other = "A" + posixpath.splitext(name)[1]
    inside = ""
    for part in folder.split("/"):
        inside += part + "/"
        if (
            _EXAMPLES.search(inside)
            or reader.is_test(inside + other)
            or _excluded(inside + other, TEST_DATA + tests)
        ):
            return inside
    return inside if reader.is_test(path) or _excluded(path, tests) else None


# From the top of the repository, whatever folder is checked: a name can move anywhere.
_ANYWHERE = (
    ":(top)",
    ":(top,exclude,glob,icase)**/*.md",
    ":(top,exclude,glob,icase)**/*.markdown",
    # A page of a site: it says a name as a doc does, and is only not checked.
    ":(top,exclude,glob,icase)**/*.mdx",
)


# A person's own settings can put a line's number or a colour before each word that git finds, or
# have it search submodules, which it refuses to do together with files not yet added.
_PLAIN_GREP = (
    *("-c", "grep.lineNumber=false", "-c", "grep.column=false", "-c", "grep.fullName=false"),
    *("-c", "color.grep=never", "-c", "submodule.recurse=false"),
)


def _files_of(*readers: Reader, magic: str = "top,glob") -> list[str]:
    """What tells git the files of [readers]' languages."""
    return [f":({magic})**/*{ending}" for reader in readers for ending in reader.ENDINGS]


def _still_there(
    root: Path, names: set[str], reader: Reader, index: str, base: str, tree: Tree
) -> set[str]:
    """Those of [names], which went from code in [reader]'s language, that may still be there.

    A name is there when some file of that language defines or imports it now, a file of
    another language defines it, or a module or package has it for a name.  A file that
    cannot be read counts as defining every name it holds.  When the reader is CAUTIOUS,
    so does any other file of the repository but its docs, and every name may be there when a
    file gives on all of a package that none did at [base].  atlasx never reports a name that
    may still be there.
    """
    if not names:
        return set()
    own = _files_of(reader)
    besides = () if tree.staged else ("--others", "--exclude-standard")
    listing = ("ls-files", "-z", "--cached", *besides, "--")
    files = _git(root, *listing, *(_ANYWHERE if reader.CAUTIOUS else own))
    if files is None:
        return set(names)
    still: set[str] = set()
    for path in files.split("\0"):
        # A module or package of that name, such as `pkg.utils` for `pkg/utils.py`, is still there.
        held = names & {part.rsplit(".", 1)[0] for part in path.split("/")}
        # git goes on listing a file that was deleted and not yet committed.
        if held and (not reader.CAUTIOUS or tree.staged or (root / path).exists()):
            still |= held
    code = _files_of(*READERS)
    if reader.CAUTIOUS:
        others = [*_ANYWHERE, *_files_of(reader, magic="top,exclude,glob")]
        others += [f":(exclude,literal){index}"] if index else []
        written = _grep(root, names - still, ("-h", "-o", "-I"), others, tree.staged)
        if written is None:
            return set(names)
        still |= names & set(written.splitlines())
        code = own
    holding = _grep(root, names - still, ("-z", "-l"), code, tree.staged)
    if holding is None:
        return set(names)
    for path in (name for name in holding.split("\0") if name):
        source = tree.read(path)
        if source is None:
            return set(names)
        other = reader_of(path)
        bound = (reader.bindings if other is reader else other.definitions)(path, source)
        if bound is None:
            text = source.decode("utf-8", "replace")
            still.update(name for name in names if re.search(rf"\b{re.escape(name)}\b", text))
            continue
        still.update(names & {qualname[-1].removesuffix("!") for qualname in bound})
    if reader.CAUTIOUS and names - still:
        still |= _may_be_made(root, names - still, reader, base, tree.staged)
    return still


def _may_be_made(root: Path, names: set[str], reader: Reader, base: str, staged: bool) -> set[str]:
    """Those of [names] that something may make now which made nothing at [base]: all of them when
    a file gives on all of a package, as ``export * from "@shop/money"`` does, since what went from
    the code may be in it; and those that hold the name of what a build makes code from."""
    files, lines = _files_of(reader), ("-h", "-E", "-A", "3", "-e", reader.GIVING)
    now = _git(root, *_PLAIN_GREP, "grep", _searched(staged), *lines, "--", *files)
    if not now:
        return set()
    before = _git(root, *_PLAIN_GREP, "grep", *lines, base, "--", *files)
    new = reader.given_on(now) - reader.given_on(before or "")
    made_from = [held.partition(" ")[2].strip("_").casefold() for held in new]
    return {name for name in names if any(held in name.casefold() for held in made_from)}


def _searched(staged: bool) -> str:
    """What ``git grep`` searches: what is staged, or the disk with what is not yet added to git."""
    return "--cached" if staged else "--untracked"


def _grep(
    root: Path, names: set[str], options: tuple[str, ...], files: list[str], staged: bool
) -> str | None:
    """What ``git grep`` prints of the words [names] in [files], or None when it fails."""
    if not names:
        return ""
    # One pattern of them all: given one each, git takes minutes over a large repository.
    any_of_them = f"({'|'.join(sorted(names))})"
    command = ["grep", "-w", "-E", _searched(staged), *options, "-e", any_of_them, "--", *files]
    try:
        done = subprocess.run(
            ["git", "-C", str(root), *_PLAIN_GREP, *command], capture_output=True, check=False
        )
    except OSError:
        return None
    # A status of 1 says that git searched every file and none holds any of the words.
    return done.stdout.decode("utf-8", "replace") if done.returncode in (0, 1) else None


@lru_cache(maxsize=65536)
def parts_of(name: str, reader: Reader) -> tuple[str, ...]:
    """The words of [name], as a doc writes it, when [reader]'s language writes names so: ``Tree``
    and ``open`` of ``Tree::open`` in Rust, and none in Python.  A macro's keeps its ``!``."""
    if len(reader.SIGNS) == 1:
        return tuple(name.split(".")) if _DOTTED.fullmatch(name) else ()
    return tuple(_JOINS.split(name.removeprefix("::")))


def _match(
    name: str, by_last: dict[str, list[_Gone]], classes: list[_Gone], doc: str
) -> _Gone | None:
    """The name that went which [name], as [doc] writes it, refers to, if any.

    ``name`` refers to a function, class or setting at the top of a module; a
    method needs its class, ``Class.method``.  Anything written before the
    qualified name must be the module it was in, such as ``atlasx.check.Tree``:
    ``np.mean`` does not refer to a function ``mean`` of the repository.  A class
    that went also takes what is written after it, such as ``Ledger.balance``.
    """
    for entry in by_last.get(_LAST_WORD.search(name).group(1), ()):
        parts = parts_of(name, entry.reader)
        size = len(entry.qualname)
        if not entry.meant_in(doc, len(parts) - size):
            continue
        if named_by(parts[-size:], entry.qualname) and _in_module(parts[:-size], entry):
            return entry
    for entry in classes:
        parts = parts_of(name, entry.reader)
        if len(parts) <= len(entry.qualname):
            continue
        if entry.reader.CAUTIOUS and parts[-1] in _FILE_ENDINGS:
            # A file called after what it defines, such as `Button.tsx`, and no member of it.
            continue
        size = len(entry.qualname)
        for start in range(len(parts) - size):
            if parts[start : start + size] != entry.qualname:
                continue
            if _in_module(parts[:start], entry) and entry.meant_in(doc, start):
                return entry
    return None


_LAST_WORD = re.compile(r"(\w+)!?$")


def named_by(parts: tuple[str, ...], qualname: tuple[str, ...]) -> bool:
    """Whether a doc's [parts] are [qualname]; a macro may be written without its ``!``."""
    return parts == qualname or (
        qualname[-1].endswith("!") and (*parts[:-1], f"{parts[-1]}!") == qualname
    )


def _in_module(prefix: tuple[str, ...], entry: _Gone) -> bool:
    """Whether [prefix], written before a name, is nothing or the module it was in."""
    return not prefix or ".".join(prefix) in entry.modules


def without_pointer(text: str) -> str:
    """[text] with ``Ledger.Post`` for ``(*Ledger).Post``, which no other language writes."""
    return _POINTER.sub(r"\1\2.", text)


def _name_in(span: str) -> str | None:
    """The name a code span holds, such as ``check`` for ``check()``, or None: a dotted one, or
    one with another language's signs, such as ``Tree::open`` or ``check!``."""
    text = without_pointer(span.strip().removeprefix("@"))
    if text.endswith(")") and "(" in text:
        text = text[: text.index("(")]
    elif text.endswith(("]", "}")) and (called := _CALLED.match(text)):
        text = called.group(1)
    return text if _SIGNED.fullmatch(text) else None


def _code_spans(text: str) -> Iterator[tuple[int, str]]:
    """Each code span in the Markdown [text], with its line, outside code blocks.

    A line holding the ignore marker is skipped, as the path check skips it.
    """
    lines = text.splitlines()
    fenced = _fenced(lines)
    for number, line in enumerate(lines, 1):
        if number in fenced or IGNORE_MARKER in line or "`" not in line:
            continue
        for match in _CODE.finditer(line):
            if match.group(1) is not None:
                yield number, match.group(1)
