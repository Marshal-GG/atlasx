"""The atlas: one file holding what each file of code defines, imports and uses, and what each
Markdown file cites.

Each entry comes from its file's own bytes and nothing else, with the file's SHA-1, so the index
can be brought up to date by reading again only the files that changed.  What depends on other
files, such as which module a file is or whether a doc is a record, is worked out when a question
is asked (``atlasx.questions``), so a change of settings can never leave the index wrong.
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
from dataclasses import dataclass, field
from pathlib import Path

from atlasx.check import (
    _CODE,
    _LOCATION,
    _PATH,
    _SKIPPED_DIRS,
    IGNORE_MARKER,
    Tree,
    _fenced,
    _link_path,
    markdown_files,
)
from atlasx.languages import READERS
from atlasx.names import _name_in
from atlasx.reader import Reader
from atlasx.workers import read_all

FORMAT = 4
"""The version of the index's layout.  An index of another version is read again from scratch."""

SECTIONS = (*(reader.SECTION for reader in READERS), "docs")
"""The parts of the index that hold one entry for each file."""

DEFAULT_INDEX = ".atlasx/index.json"

ABOUT = (
    "Made by `atlasx index`; ask it questions with `atlasx find`, `dependents`, `docs`, `tests` "
    "and `duplicates`, or over MCP with `atlasx mcp`. Rebuilt from the files whenever it is used."
)

COVERS = {
    "python": "*.py files: definitions, imports (also inside functions) and the names used, by ast",
    "javascript": (
        "*.js, *.mjs, *.cjs, *.jsx, *.ts, *.mts, *.cts and *.tsx files: definitions, exports, "
        "imports and the names used, by a scanner; and where tsconfig.json and package.json say "
        "imports lead"
    ),
    "dart": (
        "*.dart files: definitions, imports, exports, parts and the names used, by a scanner; and "
        "the names of packages in pubspec.yaml"
    ),
    "rust": (
        "*.rs files: definitions, modules, imports, paths and the names used, by a scanner; and "
        "the crates in Cargo.toml"
    ),
    "kotlin": (
        "*.kt and *.kts files: definitions, packages, imports and the names used, by a scanner"
    ),
    "markdown": "*.md and *.markdown files: paths and names cited in links and code spans",
    "not read": "other languages, stub files (*.pyi), notebooks, and text outside Markdown",
}

# A link's target, wherever its text began: a link whose text wraps still ends on one line.
_LINK_END = re.compile(r"\]\(\s*(<[^>\n]+>|[^)\s]+)")
_REFERENCE_DEF = re.compile(r"^ {0,3}\[(?!\^)[^\]\n]+\]:\s*(<[^>\n]+>|\S+)")
# A file name written as code, such as `check.py`, with no folder.
_FILE_NAME = re.compile(r"^[\w.@+-]+\.[A-Za-z][\w]*$")
# The extensions a dotted span ends with when it is a file name rather than a name in the code.
_FILE_EXTENSIONS = frozenset(
    {"py", "pyi", "md", "markdown", "rst", "txt", "toml", "json", "yml", "yaml", "cfg", "ini"}
    | {"sh", "html", "css", "lock"}
    | {ending.removeprefix(".") for reader in READERS for ending in reader.ENDINGS}
)
# Those that are also what a member may be called, as `go` of `Router.go` in another language.
OR_A_MEMBER = tuple(
    ending for reader in READERS if len(reader.SIGNS) > 1 for ending in reader.ENDINGS
)


# Half of a character, written as an escape, which no text can hold: "\ud800".
_HALF = re.compile(rb"\\u(?:0000)?d[89a-f]", re.IGNORECASE)


@dataclass(frozen=True)
class Settings:
    """What the atlas reads, and how it tells one kind of file from another."""

    exclude: tuple[str, ...] = ()
    """Markdown files left out of the atlas, as for ``atlasx check``."""
    records: tuple[str, ...] = ()
    """More docs to count as records of the past, besides changelogs, logs and archives."""
    tests: tuple[str, ...] = ()
    """More files of code to count as tests, besides the usual names and folders."""
    python_roots: tuple[str, ...] = ()
    """Folders that Python imports start from, when ``__init__.py`` files do not say."""
    index: str = DEFAULT_INDEX
    """Where the index is written, relative to the root."""


@dataclass
class Refresh:
    """What bringing the index up to date did."""

    index: dict
    read: list[str] = field(default_factory=list)
    """The files read again, because they are new or changed."""
    dropped: list[str] = field(default_factory=list)
    """The files that were in the index and are gone."""
    kept: int = 0
    """How many files were unchanged and not read again."""
    written: bool = False
    """Whether the index was written, which it is only when it moved."""

    @property
    def changed(self) -> bool:
        return bool(self.read or self.dropped)


def index_path(root: Path, settings: Settings) -> Path:
    return root / settings.index


def empty() -> dict:
    sections = {section: {} for section in SECTIONS}
    return {"about": ABOUT, "atlasx_index": FORMAT, "covers": COVERS, **sections}


def load(path: Path) -> dict:
    """The index at [path], or an empty one when there is none or it cannot be used."""
    try:
        index = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return empty()
    if (
        not isinstance(index, dict)
        or index.get("atlasx_index") != FORMAT
        or not all(isinstance(index.get(section), dict) for section in SECTIONS)
    ):
        return empty()
    return index


def render(index: dict) -> str:
    """The index as text: sorted, so the same files always give the same bytes.

    One line for each file, so that a change to a file changes one line.
    """

    def compact(value: object) -> str:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))

    lines = ["{"]
    keys = sorted(index)
    for number, key in enumerate(keys):
        end = "," if number < len(keys) - 1 else ""
        value = index[key]
        if key in SECTIONS and isinstance(value, dict) and value:
            lines.append(f"{compact(key)}: {{")
            names = sorted(value)
            for place, name in enumerate(names):
                comma = "," if place < len(names) - 1 else ""
                lines.append(f"  {compact(name)}: {compact(value[name])}{comma}")
            lines.append("}" + end)
        else:
            lines.append(f"{compact(key)}: {compact(value)}{end}")
    lines.append("}")
    return "\n".join(lines) + "\n"


def _held_by(reader: Reader, root: Path, files: list[str]) -> list[str]:
    """The [files] of [root] that the index holds for [reader].

    A link to another file of the repository is not one more file, as when a Swift package
    gathers its sources in one folder; for Python and JavaScript it counts, as it always did.
    """
    held = [name for name in files if reader.indexed(name)]
    if len(reader.SIGNS) == 1:
        return held
    return [
        name
        for name in held
        if not (root / name).is_symlink() or not (root / name).resolve().is_relative_to(root)
    ]


def refresh(root: Path, settings: Settings, write: bool = True) -> Refresh:
    """Bring the index of [root] up to date with its files, and write it unless [write] is False.

    Only files whose bytes changed since the index was written are read again.
    """
    root = root.resolve()
    path = index_path(root, settings)
    old = load(path)
    tree = Tree(root)
    files = _files(root, tree)
    docs = markdown_files(root, settings.exclude, tree)

    done = Refresh(empty())
    held = {reader.SECTION: _held_by(reader, root, files) for reader in READERS} | {"docs": docs}
    wanted: list[tuple[str, str]] = []
    for section, names in held.items():
        for name in names:
            entry = old[section].get(name)
            digest = _digest_of(root / name) if isinstance(entry, dict) else None
            if digest is not None and entry.get("sha1") == digest:
                done.index[section][name] = entry
                done.kept += 1
            else:
                wanted.append((section, name))
    for (section, name), entry in zip(wanted, read_all(root, wanted, read_one), strict=True):
        # One that git lists and that is gone from the disk is not there to describe.
        if entry is not None:
            done.index[section][name] = entry
            done.read.append(name)
    for section in SECTIONS:
        done.dropped += sorted(set(old[section]) - set(done.index[section]))
        done.index[section] = dict(sorted(done.index[section].items()))

    if write and (done.changed or render(old) != render(done.index)):
        save(path, done.index, root / DEFAULT_INDEX == path)
        done.written = True
    return done


def _digest_of(path: Path) -> str | None:
    """The SHA-1 of the file at [path], or None when it cannot be read."""
    try:
        return _digest(path.read_bytes())
    except OSError:
        return None


def _digest(data: bytes) -> str:
    return hashlib.sha1(data, usedforsecurity=False).hexdigest()


def read_one(root: Path, section: str, name: str) -> dict | None:
    """The entry that [section] of the index holds for the file [name] of [root], with the SHA-1 of
    the bytes it was read from, or None when the file cannot be read."""
    try:
        data = (root / name).read_bytes()
    except OSError:
        return None
    entry = _ENTRIES[section](name, data)
    return {"sha1": _digest(data), **(_writable(entry) if _HALF.search(data) else entry)}


def _writable(entry: dict) -> dict:
    """[entry] without the names that hold half of a character, which the index cannot."""

    def is_text(value: object) -> bool:
        try:
            json.dumps(value, ensure_ascii=False).encode("utf-8")
        except UnicodeEncodeError:
            return False
        return True

    if is_text(entry):
        return entry
    held = {}
    for key, value in entry.items():
        if isinstance(value, list):
            value = [item for item in value if is_text(item)]
        elif isinstance(value, dict):
            value = {name: item for name, item in value.items() if is_text([name, item])}
        if is_text(value):
            held[key] = value
    return held


def save(path: Path, index: dict, own_folder: bool) -> None:
    """Write [index] to [path] in one step, so a reader never sees half of it.

    When the index is in its own folder, a ``.gitignore`` there keeps the folder out of git.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if own_folder:
        ignore = path.parent / ".gitignore"
        if not ignore.exists():
            ignore.write_text("# Made by atlasx: the index is rebuilt from the files.\n*\n")
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(render(index), encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def _files(root: Path, tree: Tree) -> list[str]:
    """The files under [root], relative to it: those git tracks or would add, if in git."""
    if tree.in_git:
        return sorted(tree.files)
    found: list[str] = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = [name for name in dirs if not name.startswith(".") and name not in _SKIPPED_DIRS]
        found += [Path(folder, name).relative_to(root).as_posix() for name in files]
    return sorted(found)


# Markdown files


def _doc_entry(name: str, data: bytes) -> dict:
    text = data.decode("utf-8", "replace")
    paths, names = cited(name, text)
    return {"names": names, "paths": paths}


_ENTRIES = {reader.SECTION: reader.entry for reader in READERS} | {"docs": _doc_entry}
"""What reads a file for each section."""


def cited(doc: str, text: str) -> tuple[list[list], list[list]]:
    """``[path, line]`` for each path, and ``[name, line]`` for each name, the doc [doc] cites.

    A path is written in a link or as code: a link is read from the doc's folder, or from
    the root when it starts with ``/``.  A path in code is kept as written and, when
    different, as read from the doc's folder, since either may be meant.  A name is a
    dotted Python name written as code, such as ``Tree.exists`` or ``check()``.  Fenced
    code and lines holding the ignore marker are skipped.
    """
    folder = posixpath.dirname(doc)
    paths: set[tuple[str, int]] = set()
    names: set[tuple[str, int]] = set()
    for number, line in _readable_lines(text):
        if "](" in line or "]:" in line:
            prose = _CODE.sub(lambda match: " " * len(match.group(0)), line)
            targets = [match.group(1) for match in _LINK_END.finditer(prose)]
            reference = _REFERENCE_DEF.match(prose)
            if reference:
                targets.append(reference.group(1))
            for raw in targets:
                link = _link_path(raw)
                if link is None:
                    continue
                start = "" if link.startswith("/") else folder
                resolved = _join(start, link.lstrip("/"))
                if resolved is not None:
                    paths.add((resolved, number))
        if "`" not in line:
            continue
        for match in _CODE.finditer(line):
            span = (match.group(1) or "").strip()
            as_path = _span_path(span)
            if as_path is not None:
                for candidate in _path_candidates(folder, as_path):
                    paths.add((candidate, number))
                if "/" in as_path or not as_path.endswith(OR_A_MEMBER):
                    continue
            name = _name_in(span)
            if name is not None:
                names.add((name, number))
    return (
        [list(item) for item in sorted(paths, key=lambda item: (item[1], item[0]))],
        [list(item) for item in sorted(names, key=lambda item: (item[1], item[0]))],
    )


def _readable_lines(text: str):
    """Each line of [text] with its number, outside fenced code and without the ignore marker."""
    lines = text.splitlines()
    fenced = _fenced(lines)
    for number, line in enumerate(lines, 1):
        if number not in fenced and IGNORE_MARKER not in line:
            yield number, line


def _span_path(span: str) -> str | None:
    """The path a code span holds, such as ``src/app.py:12`` or ``app.py``, or None."""
    text = _LOCATION.sub("", span)
    if "/" in text:
        return text.rstrip("/") if _PATH.match(text) else None
    if _FILE_NAME.match(text) and text.rsplit(".", 1)[1].lower() in _FILE_EXTENSIONS:
        return text
    return None


def _path_candidates(folder: str, path: str) -> list[str]:
    """[path] from the root and from [folder], or only from [folder] when it starts ``./``."""
    if path.startswith(("./", "../")):
        resolved = _join(folder, path)
        return [resolved] if resolved is not None else []
    found = [posixpath.normpath(path)]
    from_folder = _join(folder, path)
    if folder and from_folder is not None and from_folder not in found:
        found.append(from_folder)
    return found


def _join(folder: str, path: str) -> str | None:
    """[path] read from [folder], both relative to the root; None when it leaves the root."""
    joined = posixpath.normpath(posixpath.join(folder, path))
    if joined == ".." or joined.startswith("../"):
        return None
    return joined
