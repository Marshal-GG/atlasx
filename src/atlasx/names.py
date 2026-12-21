"""Find the names a doc still cites in code that the Python code no longer defines.

A check of what a doc names now cannot work: docs hold many words in code that were
never code, such as package names, settings of other tools and classes from
libraries, and nothing tells them apart from a stale name.  A change can be
detected: a name the code defined at an earlier revision, no longer defines, and
a doc still cites.  git holds the earlier revision, so nothing needs to be stored.
"""

from __future__ import annotations

import ast
import posixpath
import re
import subprocess
import warnings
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

_PYTHON = (".py", ".pyi")
# `type Alias = ...`, from Python 3.12; an empty tuple matches nothing on 3.11.
_TYPE_ALIAS = getattr(ast, "TypeAlias", ())
# A dotted name such as `check`, `atlasx.check.Tree` or `Tree.exists`.
_DOTTED = re.compile(r"(?!\d)\w+(?:\.(?!\d)\w+)*")


# A doc whose job is the past names deleted code on purpose: a changelog, release notes, a
# migration or upgrade guide.  Its paths are still checked; its names are not.  Each word is
# matched against a file or folder name with its extension, case, "-", "_" and spaces left out.
PAST_DOC_NAMES = frozenset(
    {"changelog", "changes", "history", "news", "releases", "releasenotes", "whatsnew"}
)
PAST_DOC_PARTS = ("migrat", "upgrad")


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
    """A doc that names, in code, a Python name the code no longer defines."""

    doc: str
    """The Markdown file, relative to the root, with forward slashes."""
    line: int
    """The line it is on, counted from 1."""
    target: str
    """The name as the doc writes it, without a call's brackets or a decorator's ``@``."""
    kind: str
    """Always ``name``."""
    was_in: str
    """The Python file that defined it at the earlier revision, relative to the root."""


@dataclass(frozen=True)
class _Gone:
    """A name that a Python file defined at the base and no longer defines."""

    qualname: tuple[str, ...]
    """``("check",)`` for a function, ``("Tree", "exists")`` for a method."""
    is_class: bool
    file: str
    modules: frozenset[str]
    """The dotted names its module can be imported by, such as ``atlasx.check`` and ``check``."""


def check_names(
    root: Path, since: str, excludes: tuple[str, ...], names_excludes: tuple[str, ...] = ()
) -> list[NameFinding]:
    """The places in [root]'s docs that name, in code, what its Python code no longer defines.

    The code is compared between the point where [since] and ``HEAD`` meet and the
    files on the disk now.  The docs read are those [excludes] leave, less the
    records of the past and those [names_excludes] matches.  Raises RevisionError
    when that comparison cannot be made.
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

    still = _defined_anywhere(root, {entry.qualname[-1] for *_, entry in cited})
    findings: list[NameFinding] = []
    seen: set[tuple[str, int, str]] = set()
    for doc, number, name, entry in cited:
        # Defined anywhere now, under any module or class: it moved rather than went.
        if entry.qualname[-1] in still or (doc, number, name) in seen:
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
    """The names the Python files changed since [base] defined then and no longer define."""
    # Added files held no names at the base, and a commit can add thousands of them.
    listed = _git(
        root, "diff", "--name-only", "--no-renames", "--diff-filter=a", "--relative", "-z", base
    )
    paths = sorted(name for name in (listed or "").split("\0") if name.endswith(_PYTHON))
    if not paths:
        return []
    prefix = (_git(root, "rev-parse", "--show-prefix") or "").strip()
    sources = _blobs(root, [f"{base}:{prefix}{path}" for path in paths])
    gone: list[_Gone] = []
    for path, before_source in zip(paths, sources, strict=True):
        if before_source is None:
            continue
        before = _definitions(before_source)
        if before is None:
            continue
        now: set[tuple[str, ...]] = set()
        current = root / path
        if current.is_file():
            try:
                bound = _bindings(current.read_bytes())
            except OSError:
                continue
            if bound is None:
                # Not readable now, or able to define any name at run time: no telling.
                continue
            now = bound
        modules = _module_names(path)
        for qualname, is_class in sorted(before.items()):
            if qualname not in now:
                gone.append(_Gone(qualname, is_class, path, modules))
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


def _definitions(source: bytes) -> dict[tuple[str, ...], bool] | None:
    """The functions, classes, methods and module-level settings [source] defines.

    Each is keyed by its qualified name, with whether it is a class.  Names such
    as ``__init__`` are left out: docs use them for Python itself.  So is a name
    the module also imports, such as ``brotli = None`` after a failed
    ``import brotli``: it names a package, not code of the repository.  None when
    the source cannot be read as Python.
    """
    tree = _parse(source)
    if tree is None:
        return None
    found: dict[tuple[str, ...], bool] = {}

    def visit_class(node: ast.ClassDef, outer: tuple[str, ...]) -> None:
        name = (*outer, node.name)
        found[name] = True
        for child in node.body:
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) and not _dunder(
                child.name
            ):
                found[(*name, child.name)] = False
            elif isinstance(child, ast.ClassDef):
                visit_class(child, name)

    imported: set[str] = set()
    for node in _module_level(tree.body):
        if isinstance(node, ast.ClassDef):
            visit_class(node, ())
            continue
        if isinstance(node, ast.Import | ast.ImportFrom):
            imported.update(_top_names(node, imports=True))
            continue
        for name in _top_names(node, imports=False):
            if not _dunder(name):
                found[(name,)] = False
    for name in imported:
        found.pop((name,), None)
    return found


def _bindings(source: bytes) -> set[tuple[str, ...]] | None:
    """Every qualified name [source] defines or imports, for telling what is still there.

    None when it cannot be read, or defines a module ``__getattr__`` or star-imports,
    either of which can supply any name.
    """
    tree = _parse(source)
    if tree is None:
        return None
    bound: set[tuple[str, ...]] = set()

    def visit_class(node: ast.ClassDef, outer: tuple[str, ...]) -> None:
        name = (*outer, node.name)
        bound.add(name)
        for child in node.body:
            if isinstance(child, ast.ClassDef):
                visit_class(child, name)
            else:
                bound.update((*name, inner) for inner in _top_names(child, imports=True))

    for node in _module_level(tree.body):
        if isinstance(node, ast.ImportFrom) and any(alias.name == "*" for alias in node.names):
            return None
        if isinstance(node, ast.ClassDef):
            visit_class(node, ())
            continue
        names = _top_names(node, imports=True)
        if "__getattr__" in names:
            return None
        bound.update((name,) for name in names)
    return bound


_GREP = ("grep", "-z", "-l", "-w", "-F", "--untracked")
# From the top of the repository, whatever folder is checked: a name can move anywhere.
_EVERY_PYTHON_FILE = (":(top,glob)**/*.py", ":(top,glob)**/*.pyi")


def _defined_anywhere(root: Path, names: set[str]) -> set[str]:
    """Those of [names] that some Python file in the repository defines or imports now.

    A file that cannot be read as Python counts as defining every name it holds:
    atlasx never reports a name that may still be there.
    """
    if not names:
        return set()
    # A module or package of that name, such as `pkg.utils` for `pkg/utils.py`, is still there.
    files = _git(
        root,
        "ls-files",
        "-z",
        "--cached",
        "--others",
        "--exclude-standard",
        "--",
        *_EVERY_PYTHON_FILE,
    )
    if files is None:
        return set(names)
    modules = {
        part.rsplit(".", 1)[0] for path in files.split("\0") if path for part in path.split("/")
    }
    found = names & modules
    names = names - found
    if not names:
        return found
    patterns = [arg for name in sorted(names) for arg in ("-e", name)]
    try:
        done = subprocess.run(
            ["git", "-C", str(root), *_GREP, *patterns, "--", *_EVERY_PYTHON_FILE],
            capture_output=True,
            check=False,
        )
    except OSError:
        return found | names
    if done.returncode == 1:
        # git searched every Python file and none holds any of the words.
        return found
    if done.returncode != 0:
        return found | names
    still: set[str] = set(found)
    for path in (name for name in done.stdout.decode("utf-8", "replace").split("\0") if name):
        try:
            source = (root / path).read_bytes()
        except OSError:
            return found | names
        bound = _bindings(source)
        if bound is None:
            text = source.decode("utf-8", "replace")
            still.update(name for name in names if re.search(rf"\b{re.escape(name)}\b", text))
            continue
        still.update(qualname[-1] for qualname in bound if qualname[-1] in names)
    return still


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


def _module_names(path: str) -> frozenset[str]:
    """The dotted names that can come before a name defined in the module at [path].

    Each tail of its path, since where the import path starts depends on the
    project's layout: ``src/atlasx/check.py`` gives ``src.atlasx.check``,
    ``atlasx.check`` and ``check``.  And each tail of the package it is in, such as
    ``atlasx``, which may export the name for the module: ``httpx.Client`` is
    written for a class in ``httpx/_client.py``.  A package further out is not
    one: ``pydantic.Field`` does not name a ``Field`` of ``pydantic/v1/fields.py``.
    """
    parts = path.rsplit(".", 1)[0].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    tails = {".".join(parts[start:]) for start in range(len(parts))}
    package = parts[:-1]
    tails.update(".".join(package[start:]) for start in range(len(package)))
    return frozenset(tails)


def _module_level(body: list[ast.stmt]):
    """The statements of a module, with those inside ``if``, ``try`` and ``with`` blocks.

    What runs only as a script, under ``if __name__ == "__main__":``, defines nothing
    a doc could import.
    """
    for node in body:
        if isinstance(node, ast.If) and _is_main_guard(node.test):
            continue
        yield node
        if isinstance(node, ast.If):
            yield from _module_level(node.body)
            yield from _module_level(node.orelse)
        elif isinstance(node, ast.Try | ast.TryStar):
            yield from _module_level(node.body)
            for handler in node.handlers:
                yield from _module_level(handler.body)
            yield from _module_level(node.orelse)
            yield from _module_level(node.finalbody)
        elif isinstance(node, ast.With | ast.AsyncWith):
            yield from _module_level(node.body)


def _top_names(node: ast.stmt, imports: bool) -> list[str]:
    """The names a statement at the top of a module or class binds."""
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        return [node.name]
    if isinstance(node, ast.Assign):
        return [name for target in node.targets for name in _assigned(target)]
    if isinstance(node, ast.AnnAssign):
        return _assigned(node.target)
    if isinstance(node, _TYPE_ALIAS) and isinstance(node.name, ast.Name):
        return [node.name.id]
    if imports and isinstance(node, ast.Import):
        return [alias.asname or alias.name.split(".")[0] for alias in node.names]
    if imports and isinstance(node, ast.ImportFrom):
        return [alias.asname or alias.name for alias in node.names]
    return []


def _assigned(target: ast.expr) -> list[str]:
    """The plain names an assignment's target binds: ``a`` and ``b`` of ``a, b = ...``."""
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, ast.Tuple | ast.List):
        return [name for element in target.elts for name in _assigned(element)]
    if isinstance(target, ast.Starred):
        return _assigned(target.value)
    return []


def _is_main_guard(test: ast.expr) -> bool:
    return (
        isinstance(test, ast.Compare)
        and isinstance(test.left, ast.Name)
        and test.left.id == "__name__"
        and len(test.comparators) == 1
        and isinstance(test.comparators[0], ast.Constant)
        and test.comparators[0].value == "__main__"
    )


def _dunder(name: str) -> bool:
    return name.startswith("__") and name.endswith("__")


def _parse(source: bytes) -> ast.Module | None:
    """[source] read as Python, or None when it cannot be."""
    with warnings.catch_warnings():
        # Old code warns of escapes Python no longer likes; the names are still readable.
        warnings.simplefilter("ignore")
        try:
            return ast.parse(source)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            return None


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
