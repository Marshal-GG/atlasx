"""What Python files define, import and use, read with ``ast``."""

from __future__ import annotations

import ast
import posixpath
import sys
import warnings
from pathlib import Path
from typing import TYPE_CHECKING

from atlasx.reader import Edge

if TYPE_CHECKING:
    from atlasx.atlas import Settings

SECTION = "python"
LANGUAGES = {"Python": (".py", ".pyi")}
ENDINGS = LANGUAGES["Python"]
SEPARATOR = "."
UNSEEN = "An import made at run time, by importlib or __import__, is not seen."
UNIMPORTED = "without an import"
CAUTIOUS = False
SIGNS = (".",)
TWICE = frozenset({"class", "function"})
FOLLOWED = False
GIVING = ""
# `type Alias = ...`, from Python 3.12; an empty tuple matches nothing on 3.11.
_TYPE_ALIAS = getattr(ast, "TypeAlias", ())
_STANDARD_LIBRARY = frozenset(sys.stdlib_module_names)

# Names, with --since


def definitions(path: str, source: bytes) -> dict[tuple[str, ...], bool] | None:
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


def bindings(path: str, source: bytes) -> set[tuple[str, ...]] | None:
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


def given_on(text: str) -> set[str]:
    """None: bindings already says that a file with ``from package import *`` can hold any name."""
    return set()


def prefixes(path: str) -> frozenset[str]:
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


def called(root: Path, path: str, source: bytes) -> frozenset[str]:
    return frozenset()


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


# The atlas: one file


def indexed(path: str) -> bool:
    return path.endswith(".py")


def entry(path: str, source: bytes) -> dict:
    """What the Python file [path], whose bytes are [source], defines, imports and uses."""
    tree = _parse(source)
    if tree is None:
        return {"error": _why_unreadable(source)}
    read = {
        "defines": _defines(tree),
        "imports": _imports(tree),
        "uses": _uses(tree),
    }
    listed = _exports(tree)
    if listed is not None:
        read["all"] = listed
    return read


def _why_unreadable(data: bytes) -> str:
    try:
        ast.parse(data)
    except SyntaxError as error:
        return f"line {error.lineno}: {error.msg}"
    except Exception as error:
        return type(error).__name__
    return "cannot be read"  # pragma: no cover - _parse failed, so ast.parse fails too


def _defines(tree: ast.Module) -> list[list]:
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


def _imports(tree: ast.Module) -> list[list]:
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


def _exports(tree: ast.Module) -> list[str] | None:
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


def _uses(tree: ast.Module) -> list[str]:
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


# The atlas: the files together


def link(entries: dict[str, dict], settings: Settings) -> tuple[dict[str, str], list[Edge]]:
    """The dotted name of the module each file is, and each import that reaches a file."""
    linker = _Linker(entries, settings)
    return linker.modules, linker.edges()


class _Linker:
    """Which module each file is, and which file each import reaches."""

    def __init__(self, entries: dict[str, dict], settings: Settings) -> None:
        self.entries = entries
        self.settings = settings
        self.files = set(entries)
        self.packages = {
            posixpath.dirname(name)
            for name in self.files
            if posixpath.basename(name) == "__init__.py"
        }
        self.roots = {name: self._root(name) for name in self.files}
        self.modules = {name: self._module(name) for name in self.files}
        self._all_roots = sorted(set(self.roots.values()))
        self._elsewhere: dict[str, str | None] = {}

    def _root(self, name: str) -> str:
        """The folder [name]'s imports start from: one of ``python-roots`` that holds it, or the
        first folder above it that is not a package."""
        held = [root for root in self.settings.python_roots if name.startswith(root + "/")]
        if held:
            return max(held, key=len)
        folder = posixpath.dirname(name)
        while folder and folder in self.packages:
            folder = posixpath.dirname(folder)
        return folder

    def _module(self, name: str) -> str:
        root = self.roots[name]
        relative = name[len(root) + 1 :] if root else name
        parts = relative.removesuffix(".py").split("/")
        if parts[-1] == "__init__":
            parts = parts[:-1]
        return ".".join(parts)

    def _file(self, dotted: str, folder: str) -> str | None:
        """The file of the module [dotted], imported from [folder], if the repository has it."""
        base = posixpath.join(folder, *dotted.split(".")) if dotted else folder
        for candidate in (base + ".py", posixpath.join(base, "__init__.py")):
            candidate = posixpath.normpath(candidate)
            if candidate in self.files:
                return candidate
        return None

    def _absolute(self, importer: str, dotted: str) -> str | None:
        """The file an absolute import of [dotted] in [importer] reaches, or None.

        The importer's own import folder is tried first.  Then every other import folder,
        but only when exactly one of them has the module: an import two files could satisfy
        is left out, as a wrong edge is worse than a missing one.  A module of the standard
        library is looked for only in the importer's own folder, which is where Python
        would find a file that shadows it.
        """
        own = self._file(dotted, self.roots[importer])
        if own is not None or dotted.split(".")[0] in _STANDARD_LIBRARY:
            return own
        if dotted not in self._elsewhere:
            found = {self._file(dotted, root) for root in self._all_roots} - {None}
            self._elsewhere[dotted] = found.pop() if len(found) == 1 else None
        return self._elsewhere[dotted]

    def edges(self) -> list[Edge]:
        edges: list[Edge] = []
        for importer, entry in sorted(self.entries.items()):
            for module, level, names, line, bound in entry.get("imports", ()):
                written = "." * level + module
                reached = self._targets(importer, module, level, names, bound)
                for target, imported, reached_as in reached:
                    if target != importer:
                        taken = tuple(imported)
                        passes = tuple((name, name) for name in imported if name != "*")
                        edges.append(
                            Edge(importer, target, line, taken, written, reached_as, passes)
                        )
        return edges

    def _targets(
        self, importer: str, module: str, level: int, names: list[list[str]], bound: str | None
    ) -> list[tuple[str, list[str], str | None]]:
        """The files one import reaches, each with the names imported from it and what the
        code calls the module, when it is the module that is imported.

        ``from pkg import core`` reaches ``pkg/__init__.py`` and, when ``core`` is a module,
        ``pkg/core.py``: it imports both.
        """
        if level:
            folder = posixpath.dirname(importer)
            for _ in range(level - 1):
                folder = posixpath.dirname(folder)
            package = self._file(module, folder)
            base = posixpath.join(folder, *module.split(".")) if module else folder

            def find(dotted: str) -> str | None:
                return self._file(dotted, base)

        else:
            if not names:
                found = self._absolute(importer, module)
                return [(found, [], bound)] if found else []
            package = self._absolute(importer, module)
            if package is not None and package.endswith("/__init__.py"):
                base = posixpath.dirname(package)

                def find(dotted: str) -> str | None:
                    return self._file(dotted, base)

            else:

                def find(dotted: str) -> str | None:
                    return self._absolute(importer, f"{module}.{dotted}")

        reached: list[tuple[str, list[str], str | None]] = []
        plain: list[str] = []
        for name, called in names:
            submodule = find(name) if name != "*" else None
            if submodule is not None:
                reached.append((submodule, [], called))
            else:
                plain.append(name)
        if package is not None:
            reached.insert(0, (package, plain, None))
        return reached


def given(entry: dict, name: str) -> list[str]:
    return [name]


def in_star(entry: dict, name: str) -> bool:
    """Whether ``from module import *`` takes [name] from the module of [entry]."""
    listed = entry.get("all")
    return name in listed if listed is not None else not name.startswith("_")


def is_test(path: str) -> bool:
    parts = path.split("/")
    leaf = parts[-1]
    return (
        any(part in ("test", "tests") for part in parts[:-1])
        or leaf.startswith("test_")
        or leaf.endswith("_test.py")
        or leaf == "conftest.py"
    )


def test_count(entry: dict) -> int:
    """How many functions, and methods, are named ``test...``."""
    return sum(
        1
        for qualname, kind, _ in entry.get("defines", ())
        if kind in ("function", "method") and qualname.rsplit(".", 1)[-1].startswith("test")
    )
