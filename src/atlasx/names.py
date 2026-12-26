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
from dataclasses import dataclass
from pathlib import Path

from atlasx.check import (
    _CODE,
    _FENCE_CLOSE,
    _FENCE_OPEN,
    IGNORE_MARKER,
    _excluded,
    markdown_files,
)
from atlasx.languages import READERS, reader_of
from atlasx.reader import Reader

# A dotted name such as `check`, `atlasx.check.Tree` or `Tree.exists`.
_DOTTED = re.compile(r"(?!\d)\w+(?:\.(?!\d)\w+)*")


# A doc whose job is the past names deleted code on purpose: a changelog, release notes, a
# migration or upgrade guide.  Its paths are still checked; its names are not.  Each word is
# matched against a file or folder name with its extension, case, "-", "_" and spaces left out.
PAST_DOC_NAMES = frozenset(
    {"changelog", "changes", "history", "news", "releases", "releasenotes", "whatsnew"}
)
PAST_DOC_PARTS = ("migrat", "upgrad")

# What follows the last dot of a file's name, as a doc may write it without its folder.
_FILE_ENDINGS = frozenset(
    {ending.removeprefix(".") for reader in READERS for ending in reader.ENDINGS}
    | {"astro", "css", "html", "json", "less", "map", "md", "mdx", "scss", "svelte", "vue", "wasm"}
    | {"c", "cc", "cpp", "cs", "dart", "go", "h", "java", "kt", "php", "rb", "rs", "sql", "swift"}
)


def about_the_past(doc: str) -> bool:
    """Whether [doc], a Markdown path from the root, is a record of the past.

    ``CHANGES.md``, ``docs/release-notes/2.0.md``, ``docs/migration.md`` and
    ``docs/upgrade-guides.md`` are; ``docs/guide.md`` is not.
    """
    parts = doc.split("/")
    parts[-1] = posixpath.splitext(parts[-1])[0]
    for part in parts:
        word = re.sub(r"[-_ .]", "", part).casefold()
        if word in PAST_DOC_NAMES or any(piece in word for piece in PAST_DOC_PARTS):
            return True
    return False


class RevisionError(Exception):
    """The revision given to compare with cannot be used."""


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


def check_names(
    root: Path,
    since: str,
    excludes: tuple[str, ...],
    names_excludes: tuple[str, ...] = (),
    index: str = "",
) -> list[NameFinding]:
    """The places in [root]'s docs that name, in code, what its code no longer defines.

    The code is compared between the point where [since] and ``HEAD`` meet and the
    files on the disk now.  The docs read are those [excludes] leave, less the
    records of the past and those [names_excludes] matches.  [index] is where the
    atlas is kept, which holds every name the docs cite and says nothing of the
    code.  Raises RevisionError when that comparison cannot be made.
    """
    root = root.resolve()
    base = _base(root, since)
    gone = _gone_names(root, base)
    if not gone:
        return []
    by_last: dict[str, list[_Gone]] = {}
    for entry in gone:
        by_last.setdefault(entry.qualname[-1], []).append(entry)
    # A class that went takes every `Class.attribute` written of it along.
    classes = [entry for entry in gone if entry.is_class]

    cited: list[tuple[str, int, str, _Gone]] = []
    for doc in markdown_files(root, excludes):
        if about_the_past(doc):
            continue
        if _excluded(doc, names_excludes):
            continue
        for number, span in _code_spans(root / doc):
            name = _name_in(span)
            if name is None:
                continue
            entry = _match(name.split("."), by_last, classes)
            if entry is not None:
                cited.append((doc, number, name, entry))
    if not cited:
        return []

    still = {
        reader.SECTION: _still_there(
            root,
            {entry.qualname[-1] for *_, entry in cited if entry.reader is reader},
            reader,
            index,
            base,
        )
        for reader in READERS
    }
    findings: list[NameFinding] = []
    seen: set[tuple[str, int, str]] = set()
    for doc, number, name, entry in cited:
        # Defined anywhere now, under any module or class: it moved rather than went.
        there = entry.qualname[-1] in still[entry.reader.SECTION]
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


def _gone_names(root: Path, base: str) -> list[_Gone]:
    """The names the code files changed since [base] defined then and no longer define."""
    # Added files held no names at the base, and a commit can add thousands of them.
    listed = _git(
        root, "diff", "--name-only", "--no-renames", "--diff-filter=a", "--relative", "-z", base
    )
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
        current = root / path
        if current.is_file():
            try:
                bound = reader.bindings(path, current.read_bytes())
            except OSError:
                continue
            if bound is None:
                # Not readable now, or able to define any name at run time: no telling.
                continue
            now = bound
        modules = reader.prefixes(path)
        for qualname, is_class in sorted(before.items()):
            if qualname not in now:
                gone.append(_Gone(qualname, is_class, path, modules, reader))
    return gone


def _blobs(root: Path, objects: list[str]) -> list[bytes | None]:
    """The content of each of [objects], such as ``<commit>:<path>``, from one git process."""
    try:
        done = subprocess.run(
            ["git", "-C", str(root), "cat-file", "--batch"],
            input="".join(name + "\n" for name in objects).encode("utf-8"),
            capture_output=True,
            check=False,
        )
    except OSError:
        return [None] * len(objects)
    if done.returncode != 0:
        return [None] * len(objects)
    output, at = done.stdout, 0
    blobs: list[bytes | None] = []
    for _ in objects:
        end = output.find(b"\n", at)
        if end < 0:
            blobs.append(None)
            continue
        header = output[at:end].split()
        at = end + 1
        if len(header) == 3 and header[1] == b"blob":
            size = int(header[2])
            blobs.append(output[at : at + size])
            at += size + 1
        elif len(header) == 3:
            # A folder or a submodule where a file was: no names to read, skip its content.
            at += int(header[2]) + 1
            blobs.append(None)
        else:
            blobs.append(None)
    return blobs


# From the top of the repository, whatever folder is checked: a name can move anywhere.
_ANYWHERE = (
    ":(top)",
    ":(top,exclude,glob,icase)**/*.md",
    ":(top,exclude,glob,icase)**/*.markdown",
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


def _still_there(root: Path, names: set[str], reader: Reader, index: str, base: str) -> set[str]:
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
    listing = ("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--")
    files = _git(root, *listing, *(_ANYWHERE if reader.CAUTIOUS else own))
    if files is None:
        return set(names)
    still: set[str] = set()
    for path in files.split("\0"):
        # A module or package of that name, such as `pkg.utils` for `pkg/utils.py`, is still there.
        held = names & {part.rsplit(".", 1)[0] for part in path.split("/")}
        # git goes on listing a file that was deleted and not yet committed.
        if held and (not reader.CAUTIOUS or (root / path).exists()):
            still |= held
    code = _files_of(*READERS)
    if reader.CAUTIOUS:
        others = [*_ANYWHERE, *_files_of(reader, magic="top,exclude,glob")]
        others += [f":(exclude,literal){index}"] if index else []
        written = _grep(root, names - still, ("-h", "-o", "-I"), others)
        if written is None:
            return set(names)
        still |= names & set(written.splitlines())
        code = own
    holding = _grep(root, names - still, ("-z", "-l"), code)
    if holding is None:
        return set(names)
    for path in (name for name in holding.split("\0") if name):
        try:
            source = (root / path).read_bytes()
        except OSError:
            return set(names)
        other = reader_of(path)
        bound = (reader.bindings if other is reader else other.definitions)(path, source)
        if bound is None:
            text = source.decode("utf-8", "replace")
            still.update(name for name in names if re.search(rf"\b{re.escape(name)}\b", text))
            continue
        still.update(qualname[-1] for qualname in bound if qualname[-1] in names)
    if reader.CAUTIOUS and names - still and _moved_to_a_package(root, base, reader):
        return set(names)
    return still


def _moved_to_a_package(root: Path, base: str, reader: Reader) -> bool:
    """Whether a file gives on all of a package now, as ``export * from "@shop/money"`` does,
    that no file gave on at [base]: what went from the code may be in that package."""
    files = _files_of(reader)
    # A star and the module it is taken from are nearly always on one line; so is a package that
    # is the whole of what a file gives.
    lines = r"(\*|module\.exports[[:space:]]*=).*(from|require)"
    now = _git(root, *_PLAIN_GREP, "grep", "-h", "-E", "--untracked", "-e", lines, "--", *files)
    if not now:
        return False
    before = _git(root, *_PLAIN_GREP, "grep", "-h", "-E", "-e", lines, base, "--", *files)
    return bool(reader.given_on(now) - reader.given_on(before or ""))


def _grep(root: Path, names: set[str], options: tuple[str, ...], files: list[str]) -> str | None:
    """What ``git grep`` prints of the words [names] in [files], or None when it fails.

    Files not yet added to git are searched too.
    """
    if not names:
        return ""
    # One pattern of them all: given one each, git takes minutes over a large repository.
    any_of_them = f"({'|'.join(sorted(names))})"
    command = ["grep", "-w", "-E", "--untracked", *options, "-e", any_of_them, "--", *files]
    try:
        done = subprocess.run(
            ["git", "-C", str(root), *_PLAIN_GREP, *command], capture_output=True, check=False
        )
    except OSError:
        return None
    # A status of 1 says that git searched every file and none holds any of the words.
    return done.stdout.decode("utf-8", "replace") if done.returncode in (0, 1) else None


def _match(parts: list[str], by_last: dict[str, list[_Gone]], classes: list[_Gone]) -> _Gone | None:
    """The name that went which the dotted name [parts] refers to, if any.

    ``name`` refers to a function, class or setting at the top of a module; a
    method needs its class, ``Class.method``.  Anything written before the
    qualified name must be the module it was in, such as ``atlasx.check.Tree``:
    ``np.mean`` does not refer to a function ``mean`` of the repository.  A class
    that went also takes what is written after it, such as ``Ledger.balance``.
    """
    for entry in by_last.get(parts[-1], ()):
        size = len(entry.qualname)
        if tuple(parts[-size:]) == entry.qualname and _in_module(parts[:-size], entry):
            return entry
    for entry in classes:
        if entry.reader.CAUTIOUS and parts[-1] in _FILE_ENDINGS:
            # A file called after what it defines, such as `Button.tsx`, and no member of it.
            continue
        size = len(entry.qualname)
        for start in range(len(parts) - size):
            if tuple(parts[start : start + size]) == entry.qualname and _in_module(
                parts[:start], entry
            ):
                return entry
    return None


def _in_module(prefix: list[str], entry: _Gone) -> bool:
    """Whether [prefix], written before a name, is nothing or the module it was in."""
    return not prefix or ".".join(prefix) in entry.modules


def _name_in(span: str) -> str | None:
    """The dotted name a code span holds, such as ``check`` for ``check()``, or None."""
    text = span.strip().removeprefix("@")
    if text.endswith(")") and "(" in text:
        text = text[: text.index("(")]
    return text if _DOTTED.fullmatch(text) else None


def _code_spans(path: Path):
    """Each code span in the Markdown file [path], with its line, outside code blocks.

    A line holding the ignore marker is skipped, as the path check skips it.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return
    fence = ""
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
            continue
        if IGNORE_MARKER in line or "`" not in line:
            continue
        for match in _CODE.finditer(line):
            yield number, match.group(1)


def _git(root: Path, *args: str) -> str | None:
    """What ``git`` prints for [args] in [root], or None when it fails."""
    output = _git_bytes(root, *args)
    return None if output is None else output.decode("utf-8", "replace")


def _git_bytes(root: Path, *args: str) -> bytes | None:
    try:
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=False)
    except OSError:
        return None
    return done.stdout if done.returncode == 0 else None
