"""The atlas: one file holding what each Python file defines, imports and uses, and what each
Markdown file cites.

Each entry comes from its file's own bytes and nothing else, with the file's SHA-1, so the index
can be brought up to date by reading again only the files that changed.  What depends on other
files, such as which module a file is or whether a doc is a record, is worked out when a question
is asked (``atlasx.questions``), so a change of settings can never leave the index wrong.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import posixpath
import re
from dataclasses import dataclass, field
from pathlib import Path

from atlasx.check import (
    _CODE,
    _FENCE_CLOSE,
    _FENCE_OPEN,
    _LOCATION,
    _PATH,
    _SKIPPED_DIRS,
    IGNORE_MARKER,
    Tree,
    _link_path,
    markdown_files,
)
from atlasx.names import _dunder, _module_level, _name_in, _parse, _top_names

FORMAT = 1
"""The version of the index's layout.  An index of another version is read again from scratch."""

DEFAULT_INDEX = ".atlasx/index.json"

ABOUT = (
    "Made by `atlasx index`; ask it questions with `atlasx find`, `dependents`, `docs`, `tests` "
    "and `duplicates`, or over MCP with `atlasx mcp`. Rebuilt from the files whenever it is used."
)

COVERS = {
    "python": "*.py files: definitions, imports (also inside functions) and the names used, by ast",
    "markdown": "*.md and *.markdown files: paths and names cited in links and code spans",
    "not read": "other languages, stub files (*.pyi), notebooks, and text outside Markdown",
}

# A link's target, wherever its text began: a link whose text wraps still ends on one line.
_LINK_END = re.compile(r"\]\(\s*(<[^>\n]+>|[^)\s]+)")
_REFERENCE_DEF = re.compile(r"^ {0,3}\[(?!\^)[^\]\n]+\]:\s*(<[^>\n]+>|\S+)")
# A file name written as code, such as `check.py`, with no folder.
_FILE_NAME = re.compile(r"^[\w.@+-]+\.[A-Za-z][\w]*$")
# The extensions a dotted span ends with when it is a file name rather than a Python name.
_FILE_EXTENSIONS = frozenset(
    {"py", "pyi", "md", "markdown", "rst", "txt", "toml", "json", "yml", "yaml", "cfg", "ini"}
    | {"sh", "js", "ts", "html", "css", "lock"}
)


@dataclass(frozen=True)
class Settings:
    """What the atlas reads, and how it tells one kind of file from another."""

    exclude: tuple[str, ...] = ()
    """Markdown files left out of the atlas, as for ``atlasx check``."""
    records: tuple[str, ...] = ()
    """More docs to count as records of the past, besides changelogs, logs and archives."""
    tests: tuple[str, ...] = ()
    """More Python files to count as tests, besides the usual names and folders."""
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
    return {"about": ABOUT, "atlasx_index": FORMAT, "covers": COVERS, "docs": {}, "python": {}}


def load(path: Path) -> dict:
    """The index at [path], or an empty one when there is none or it cannot be used."""
    try:
        index = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return empty()
    if (
        not isinstance(index, dict)
        or index.get("atlasx_index") != FORMAT
        or not isinstance(index.get("python"), dict)
        or not isinstance(index.get("docs"), dict)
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
        if key in ("python", "docs") and isinstance(value, dict) and value:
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


def refresh(root: Path, settings: Settings, write: bool = True) -> Refresh:
    """Bring the index of [root] up to date with its files, and write it unless [write] is False.

    Only files whose bytes changed since the index was written are read again.
    """
    root = root.resolve()
    path = index_path(root, settings)
    old = load(path)
    tree = Tree(root)
    python_files = _python_files(root, tree)
    docs = markdown_files(root, settings.exclude, tree)

    done = Refresh(empty())
    for section, files, reader in (
        ("python", python_files, _python_entry),
        ("docs", docs, _doc_entry),
    ):
        before = old[section]
        after: dict[str, dict] = {}
        for name in files:
            try:
                data = (root / name).read_bytes()
            except OSError:
                # Listed by git and gone from the disk: not there to describe.
                continue
            digest = hashlib.sha1(data, usedforsecurity=False).hexdigest()
            entry = before.get(name)
            if isinstance(entry, dict) and entry.get("sha1") == digest:
                after[name] = entry
                done.kept += 1
                continue
            after[name] = {"sha1": digest, **reader(name, data)}
            done.read.append(name)
        done.dropped += sorted(set(before) - set(after))
        done.index[section] = dict(sorted(after.items()))

    if write and (done.changed or render(old) != render(done.index)):
        save(path, done.index, root / DEFAULT_INDEX == path)
        done.written = True
    return done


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


def _python_files(root: Path, tree: Tree) -> list[str]:
    """The Python files under [root], relative to it: those git tracks or would add, if in git."""
    if tree.in_git:
        return sorted(name for name in tree.files if name.endswith(".py"))
    found: list[str] = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = [name for name in dirs if not name.startswith(".") and name not in _SKIPPED_DIRS]
        found += [Path(folder, name).relative_to(root).as_posix() for name in files]
    return sorted(name for name in found if name.endswith(".py"))


# Python files


def _python_entry(name: str, data: bytes) -> dict:
    """What the Python file [name], whose bytes are [data], defines, imports and uses."""
    tree = _parse(data)
    if tree is None:
        return {"error": _why_unreadable(data)}
    entry = {
        "defines": definitions(tree),
        "imports": imports(tree),
        "uses": uses(tree),
    }
    listed = exports(tree)
    if listed is not None:
        entry["all"] = listed
    return entry


def _why_unreadable(data: bytes) -> str:
    try:
        ast.parse(data)
    except SyntaxError as error:
        return f"line {error.lineno}: {error.msg}"
    except Exception as error:
        return type(error).__name__
    return "cannot be read"  # pragma: no cover - _parse failed, so ast.parse fails too


def definitions(tree: ast.Module) -> list[list]:
    """``[qualified name, kind, line]`` for each function, class, method and setting.

    Kinds are ``function``, ``class``, ``method``, ``setting`` (a name bound at the top of
    the module) and ``field`` (a name bound in a class's body).  Names such as ``__init__``
    are left out, and so is what runs only as a script, under ``if __name__ == "__main__":``.
    """
    found: list[list] = []

    def visit_class(node: ast.ClassDef, outer: str) -> None:
        name = f"{outer}{node.name}"
        found.append([name, "class", node.lineno])
        for child in node.body:
            if isinstance(child, ast.ClassDef):
                visit_class(child, name + ".")
            elif isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                if not _dunder(child.name):
                    found.append([f"{name}.{child.name}", "method", child.lineno])
            else:
                for bound in _top_names(child, imports=False):
                    if not _dunder(bound):
                        found.append([f"{name}.{bound}", "field", child.lineno])

    for node in _module_level(tree.body):
        if isinstance(node, ast.ClassDef):
            visit_class(node, "")
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            if not _dunder(node.name):
                found.append([node.name, "function", node.lineno])
        else:
            for bound in _top_names(node, imports=False):
                if not _dunder(bound):
                    found.append([bound, "setting", node.lineno])
    return sorted(found, key=lambda item: (item[2], item[0]))


def imports(tree: ast.Module) -> list[list]:
    """``[module, level, names, line, bound]`` for every import, inside functions too.

    [names] holds ``[name, bound]`` for each name a ``from`` import takes, [bound] being the
    name the importing code calls it by; for a plain ``import``, the module's own [bound] is
    the last item instead.  ``import a.b`` gives ``["a.b", 0, [], line, "a.b"]``, as the
    code reaches it as ``a.b``; ``import a.b as c`` gives ``["a.b", 0, [], line, "c"]``; and
    ``from ..a import b as c`` gives ``["a", 2, [["b", "c"]], line, None]``.
    """
    found: list[list] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [
                [alias.name, 0, [], node.lineno, alias.asname or alias.name] for alias in node.names
            ]
        elif isinstance(node, ast.ImportFrom):
            names = [[alias.name, alias.asname or alias.name] for alias in node.names]
            found.append([node.module or "", node.level, names, node.lineno, None])
    return sorted(found, key=lambda item: (item[3], item[0], item[1]))


def exports(tree: ast.Module) -> list[str] | None:
    """The names ``__all__`` lists at the top of the module, or None when it lists none.

    They are what ``from module import *`` takes.  None also when ``__all__`` is not a plain
    list of names, so that nothing is left out on a guess.
    """
    listed: list[str] | None = None
    for node in _module_level(tree.body):
        if isinstance(node, ast.Assign | ast.AnnAssign):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if not any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets):
                continue
            listed = _listed(node.value)
            if listed is None:
                return None
        elif (
            isinstance(node, ast.AugAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "__all__"
        ):
            more = _listed(node.value)
            if listed is None or more is None:
                return None
            listed += more
    return sorted(set(listed)) if listed is not None else None


def _listed(value: ast.expr | None) -> list[str] | None:
    if not isinstance(value, ast.List | ast.Tuple):
        return None
    names = [
        element.value
        for element in value.elts
        if isinstance(element, ast.Constant) and isinstance(element.value, str)
    ]
    return names if len(names) == len(value.elts) else None


_BY_NAME = frozenset({"getattr", "hasattr", "setattr", "delattr"})


def uses(tree: ast.Module) -> list[str]:
    """Every name the code reads: names, attributes, dotted names, and names given as text.

    ``core.Tree.exists()`` gives ``core``, ``Tree``, ``exists``, ``core.Tree`` and
    ``core.Tree.exists``: the dotted names tell which module a name was reached through.
    Text counts only where it stands for a name: the name in ``getattr(x, "name")`` and its
    kin, and each name listed in ``__all__``.  Other text, such as test data, is not code.
    """
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Store):
            found.add(node.id)
        elif isinstance(node, ast.Attribute):
            found.add(node.attr)
            dotted = _dotted(node)
            if dotted is not None:
                found.add(dotted)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _BY_NAME
            and len(node.args) > 1
        ):
            found.update(_text_names([node.args[1]]))
        elif isinstance(node, ast.Assign | ast.AugAssign | ast.AnnAssign):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(target, ast.Name) and target.id == "__all__" for target in targets):
                value = node.value
                if isinstance(value, ast.List | ast.Tuple):
                    found.update(_text_names(value.elts))
    return sorted(found)


def _dotted(node: ast.expr) -> str | None:
    """``a.b.c`` for an attribute reached from a plain name, or None."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    parts.append(node.id)
    return ".".join(reversed(parts))


def _text_names(nodes: list[ast.expr]) -> set[str]:
    return {
        node.value
        for node in nodes
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.isidentifier()
    }


# Markdown files


def _doc_entry(name: str, data: bytes) -> dict:
    text = data.decode("utf-8", "replace")
    paths, names = cited(name, text)
    return {"names": names, "paths": paths}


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
            span = match.group(1).strip()
            as_path = _span_path(span)
            if as_path is not None:
                for candidate in _path_candidates(folder, as_path):
                    paths.add((candidate, number))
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
        if IGNORE_MARKER in line:
            continue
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
