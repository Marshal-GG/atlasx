"""The questions the atlas answers: does a name exist, what depends on it, which docs mention
it, which tests cover it, and what is defined twice.

Everything here is worked out from the index when a question is asked: which module each file
is, which file each import reaches, and which files are tests or records.  So the index holds
only what each file says about itself.
"""

from __future__ import annotations

import difflib
import posixpath
import sys
from collections import defaultdict
from dataclasses import dataclass, field

from atlasx.atlas import Settings
from atlasx.check import DEFAULT_EXCLUDES, _excluded
from atlasx.names import _module_names, about_the_past

_STANDARD_LIBRARY = frozenset(sys.stdlib_module_names)


@dataclass(frozen=True)
class Definition:
    file: str
    qualname: str
    kind: str
    line: int

    @property
    def parts(self) -> tuple[str, ...]:
        return tuple(self.qualname.split("."))


@dataclass(frozen=True)
class Edge:
    """An import in [importer], at [line], that reaches the Python file [target]."""

    importer: str
    target: str
    line: int
    names: tuple[str, ...]
    """The names imported from [target], such as ``Tree`` in ``from pkg.core import Tree``;
    empty when the module itself is imported."""
    written: str
    """The import as written, such as ``pkg.core`` or ``..core``."""
    reached_as: str | None
    """What the importing code calls the module, when it imports the module itself:
    ``core`` for ``from pkg import core``, ``pkg.core`` for ``import pkg.core``."""


@dataclass
class Answer:
    """The answer to one question, for a person or for JSON."""

    question: str
    subject: str
    summary: str
    rows: list[dict] = field(default_factory=list)
    """``{"file", "line", "what"}`` for each place; ``line`` is None for a whole file."""
    note: str | None = None
    known: bool = True
    """False when the subject is nowhere in the atlas, so the answer cannot mean "none"."""

    def as_dict(self) -> dict:
        return {
            "question": self.question,
            "subject": self.subject,
            "summary": self.summary,
            "rows": self.rows,
            "note": self.note,
            "known": self.known,
        }

    def text(self) -> str:
        lines = [self.summary]
        for row in self.rows:
            place = row["file"] if row["line"] is None else f"{row['file']}:{row['line']}"
            lines.append(f"  {place}  {row['what']}" if row["what"] else f"  {place}")
        if self.note:
            lines.append(self.note)
        return "\n".join(lines)


def _row(file: str, line: int | None, what: str) -> dict:
    return {"file": file, "line": line, "what": what}


class Atlas:
    """The index, with what can be worked out from it about the repository as a whole."""

    def __init__(self, index: dict, settings: Settings | None = None) -> None:
        self.settings = settings or Settings()
        self.python: dict[str, dict] = index["python"]
        self.docs: dict[str, dict] = index["docs"]
        self.files = set(self.python)
        self.packages = {
            posixpath.dirname(name)
            for name in self.files
            if posixpath.basename(name) == "__init__.py"
        }
        self.roots = {name: self._root(name) for name in self.files}
        self.modules = {name: self._module(name) for name in self.files}
        self._all_roots = sorted(set(self.roots.values()))
        self._elsewhere: dict[str, str | None] = {}
        self.definitions = [
            Definition(name, qualname, kind, line)
            for name, entry in sorted(self.python.items())
            for qualname, kind, line in entry.get("defines", ())
        ]
        self.edges = self._edges()
        self.into: dict[str, list[Edge]] = defaultdict(list)
        for edge in self.edges:
            self.into[edge.target].append(edge)

    # Which module each file is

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

    def _edges(self) -> list[Edge]:
        edges: list[Edge] = []
        for importer, entry in sorted(self.python.items()):
            for module, level, names, line, bound in entry.get("imports", ()):
                written = "." * level + module
                reached = self._targets(importer, module, level, names, bound)
                for target, imported, reached_as in reached:
                    if target != importer:
                        edges.append(
                            Edge(importer, target, line, tuple(imported), written, reached_as)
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

    # What a file is

    def is_test(self, name: str) -> bool:
        parts = name.split("/")
        leaf = parts[-1]
        return (
            any(part in ("test", "tests") for part in parts[:-1])
            or leaf.startswith("test_")
            or leaf.endswith("_test.py")
            or leaf == "conftest.py"
            or _excluded(name, self.settings.tests)
        )

    def is_record(self, doc: str) -> bool:
        return (
            _excluded(doc, DEFAULT_EXCLUDES)
            or _excluded(doc, self.settings.records)
            or about_the_past(doc)
        )

    def test_count(self, name: str) -> int:
        """How many tests the file [name] holds: functions, and methods, named ``test...``."""
        return sum(
            1
            for qualname, kind, _ in self.python[name].get("defines", ())
            if kind in ("function", "method") and qualname.rsplit(".", 1)[-1].startswith("test")
        )

    def unreadable(self) -> list[str]:
        return sorted(name for name, entry in self.python.items() if "error" in entry)

    # What a question is about

    def subject(self, text: str) -> tuple[list[str], list[Definition]]:
        """The files, and the definitions, that [text] names.

        A path names a file: ``src/app.py``, or the files whose path ends with it, such as
        ``app.py`` or ``pkg/app.py``.
        A dotted name names the modules it is the name of, or ends the name of, and the
        definitions it ends: ``exists`` names ``Tree.exists``.  A dotted name longer than a
        definition must start with the definition's module: ``pkg.core.Tree``.
        """
        text = text.strip().removeprefix("@")
        if text.endswith(")") and "(" in text:
            text = text[: text.index("(")]
        everything = self.files | set(self.docs)
        if "/" in text or text.endswith((".py", ".md", ".markdown")):
            path = posixpath.normpath(text.removeprefix("./"))
            if path in everything:
                return [path], []
            matching = [name for name in everything if name.endswith("/" + path)]
            return sorted(matching), []

        files = sorted(
            name
            for name, module in self.modules.items()
            if module and (module == text or module.endswith("." + text))
        )
        parts = tuple(text.split("."))
        found = []
        for definition in self.definitions:
            qualname = definition.parts
            if len(parts) <= len(qualname):
                if qualname[-len(parts) :] == parts:
                    found.append(definition)
            elif parts[-len(qualname) :] == qualname and self._in_module(
                parts[: -len(qualname)], definition.file
            ):
                found.append(definition)
        return files, found

    def _in_module(self, prefix: tuple[str, ...], file: str) -> bool:
        return not prefix or ".".join(prefix) in _module_names(file)

    def close_names(self, text: str) -> list[str]:
        """Names in the atlas spelt like [text], for when it names nothing."""
        known = {definition.parts[-1] for definition in self.definitions}
        known |= {definition.qualname for definition in self.definitions}
        known |= {module for module in self.modules.values() if module}
        return difflib.get_close_matches(text, sorted(known), n=5, cutoff=0.75)

    # Who depends on what

    def importers(self, file: str) -> list[Edge]:
        return sorted(self.into.get(file, ()), key=lambda edge: (edge.importer, edge.line))

    def users(self, definition: Definition) -> list[tuple[str, int | None, str]]:
        """``(file, line, how)`` for each file that depends on [definition].

        A file depends on it when it imports it from its module, or from a module that
        imports it in turn (a package's ``__init__.py`` often does), or imports one of those
        modules and uses the name.  For a method or a field, the file must also use its own
        name: ``exists`` for ``Tree.exists``.
        """
        owner = definition.parts[0]
        last = definition.parts[-1]
        providers = {definition.file: self.modules[definition.file]}
        queue = [definition.file]

        def takes(edge: Edge, provider: str) -> bool:
            """Whether [edge] imports [owner] by name, or with ``*`` from a module giving it."""
            if owner in edge.names:
                return True
            if "*" not in edge.names:
                return False
            listed = self.python[provider].get("all")
            return owner in listed if listed is not None else not owner.startswith("_")

        while queue:
            provider = queue.pop()
            for edge in self.into.get(provider, ()):
                if takes(edge, provider) and edge.importer not in providers:
                    providers[edge.importer] = self.modules[edge.importer]
                    queue.append(edge.importer)

        found: dict[str, tuple[str, int | None, str]] = {}
        for provider, module in providers.items():
            for edge in self.importers(provider):
                if edge.importer == definition.file or edge.importer in found:
                    continue
                uses = set(self.python[edge.importer].get("uses", ()))
                if owner in edge.names:
                    how = f"imports {owner} from {module or edge.written}"
                elif takes(edge, provider):
                    how = f"imports * from {module or edge.written}, {owner} with it"
                elif edge.reached_as and f"{edge.reached_as}.{owner}" in uses:
                    how = f"imports {module or edge.written} and uses {owner}"
                else:
                    continue
                if len(definition.parts) > 1 and last not in uses:
                    continue
                if provider != definition.file:
                    how += f" (which has it from {self.modules[definition.file]})"
                found[edge.importer] = (edge.importer, edge.line, how)
        own = set(self.python[definition.file].get("uses", ()))
        if last in own:
            found.setdefault(definition.file, (definition.file, None, "uses it in its own file"))
        return sorted(found.values(), key=lambda item: item[0])

    # Which docs cite what

    def doc_mentions(self, files: list[str], definitions: list[Definition]) -> dict[str, list]:
        """For each doc that cites one of [files] or [definitions], the lines that do."""
        everything = sorted(self.files | set(self.docs))
        basenames: dict[str, int] = defaultdict(int)
        for name in everything:
            basenames[posixpath.basename(name)] += 1
        wanted_paths = set(files)
        wanted_bare = {
            posixpath.basename(name) for name in files if basenames[posixpath.basename(name)] == 1
        }
        modules = {self.modules[name] for name in files if name in self.modules}
        modules.discard("")

        found: dict[str, set[int]] = defaultdict(set)
        for doc, entry in self.docs.items():
            for path, line in entry.get("paths", ()):
                if path != doc and (path in wanted_paths or path in wanted_bare):
                    found[doc].add(line)
            for name, line in entry.get("names", ()):
                if name in modules or any(
                    self._cites(tuple(name.split(".")), definition) for definition in definitions
                ):
                    found[doc].add(line)
        return {doc: sorted(lines) for doc, lines in sorted(found.items())}

    def _cites(self, parts: tuple[str, ...], definition: Definition) -> bool:
        """Whether a doc's dotted name [parts] names [definition].

        The definition must be written whole, ``Tree.exists`` for a method; before it there
        may be its module, and after it, when it is a class, what belongs to the class.
        """
        qualname = definition.parts
        size = len(qualname)
        for start in range(len(parts) - size + 1):
            if parts[start : start + size] != qualname:
                continue
            if start + size < len(parts) and definition.kind != "class":
                continue
            if self._in_module(parts[:start], definition.file):
                return True
        return False


# The questions


def _unreadable_note(atlas: Atlas) -> str | None:
    unreadable = atlas.unreadable()
    if not unreadable:
        return None
    shown = ", ".join(unreadable[:3]) + (
        f" and {len(unreadable) - 3} more" if len(unreadable) > 3 else ""
    )
    return (
        f"{len(unreadable)} Python file(s) could not be read, so nothing in them is seen: {shown}."
    )


def _join_notes(*notes: str | None) -> str | None:
    kept = [note for note in notes if note]
    return "\n".join(kept) if kept else None


def _unknown(atlas: Atlas, question: str, text: str) -> Answer:
    close = atlas.close_names(text)
    hint = f" Did you mean {', '.join(close)}?" if close else ""
    return Answer(
        question,
        text,
        f"{text} is not a file, module or name in the Python code or the docs.{hint}",
        note=_unreadable_note(atlas),
        known=False,
    )


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _says(count: int, word: str, verb: str) -> str:
    """``1 file depends`` or ``2 files depend``: [verb] is written for more than one."""
    return f"{_plural(count, word)} {verb + 's' if count == 1 else verb}"


def find(atlas: Atlas, text: str) -> Answer:
    """Does a name exist, and where?"""
    files, definitions = atlas.subject(text)
    if not files and not definitions:
        return _unknown(atlas, "find", text)
    rows = [
        _row(name, None, f"module {atlas.modules[name]}" if name in atlas.modules else "doc")
        for name in files
    ]
    rows += [
        _row(definition.file, definition.line, f"{definition.kind} {definition.qualname}")
        for definition in definitions
    ]
    places = len({definition.file for definition in definitions})
    parts = []
    modules = [name for name in files if name in atlas.modules]
    if modules:
        parts.append(_plural(len(modules), "module"))
    if len(files) > len(modules):
        parts.append(_plural(len(files) - len(modules), "doc"))
    if definitions:
        parts.append(f"{_plural(len(definitions), 'definition')} in {_plural(places, 'file')}")
    summary = f"{text}: {' and '.join(parts)}"
    note = None
    named = {definition.parts[-1] for definition in definitions}
    if len(named) == 1 and places > 1:
        note = f"{definitions[0].parts[-1]} is defined in more than one file: see which you need."
    return Answer("find", text, summary, rows, _join_notes(note, _unreadable_note(atlas)))


def _label(atlas: Atlas, file: str) -> str:
    return f"module {atlas.modules[file]}" if atlas.modules.get(file) else file


def dependents(atlas: Atlas, text: str, tests_only: bool = False) -> Answer:
    """What depends on a file, a module or a name?"""
    question = "tests" if tests_only else "dependents"
    files, definitions = atlas.subject(text)
    files = [name for name in files if name in atlas.python]
    if not files and not definitions:
        return _unknown(atlas, question, text)
    # When the text names more than one thing, each row says which it is about.
    several = len(files) + len(definitions) > 1
    rows: list[dict] = []
    users: set[str] = set()
    for name in files:
        about = f"{_label(atlas, name)}: " if several else ""
        seen: set[str] = set()
        for edge in atlas.importers(name):
            if edge.importer in seen or (tests_only and not atlas.is_test(edge.importer)):
                continue
            seen.add(edge.importer)
            what = f"imports {atlas.modules[name] or edge.written}"
            if tests_only:
                what = f"{_plural(atlas.test_count(edge.importer), 'test')}; {what}"
            rows.append(_row(edge.importer, edge.line, about + what))
        users |= seen
    for definition in definitions:
        about = f"{definition.kind} {definition.qualname}: " if several else ""
        for importer, line, how in atlas.users(definition):
            if tests_only and not atlas.is_test(importer):
                continue
            what = how
            if tests_only:
                what = f"{_plural(atlas.test_count(importer), 'test')}; {what}"
            rows.append(_row(importer, line, about + what))
            users.add(importer)
    if tests_only:
        summary = f"{text}: {_says(len(users), 'test file', 'cover')} it"
        limits = (
            "Only tests that import it, or its package, are seen: a test that reaches it "
            "through other code or a fixture is not."
        )
    else:
        summary = f"{text}: {_says(len(users), 'file', 'depend')} on it"
        limits = (
            "Only direct dependents: ask again about each for what depends on them. An import "
            "made at run time, by importlib or __import__, is not seen."
        )
    if several:
        summary += f" (it names {_plural(len(files) + len(definitions), 'thing')}: see find)"
    return Answer(question, text, summary, rows, _join_notes(limits, _unreadable_note(atlas)))


def tests(atlas: Atlas, text: str) -> Answer:
    """Which tests cover a file, a module or a name?"""
    return dependents(atlas, text, tests_only=True)


def docs(atlas: Atlas, text: str) -> Answer:
    """Which docs mention a file, a module or a name?"""
    files, definitions = atlas.subject(text)
    if not files and not definitions:
        return _unknown(atlas, "docs", text)
    mentions = atlas.doc_mentions(files, definitions)
    live = {doc: lines for doc, lines in mentions.items() if not atlas.is_record(doc)}
    records = {doc: lines for doc, lines in mentions.items() if atlas.is_record(doc)}
    rows = [
        _row(doc, lines[0], "line " + ", ".join(map(str, lines)) if len(lines) > 1 else "")
        for doc, lines in live.items()
    ]
    rows += [
        _row(doc, lines[0], "record of the past, not to edit") for doc, lines in records.items()
    ]
    summary = f"{text}: {_says(len(live), 'live doc', 'mention')} it" + (
        f", and {_plural(len(records), 'record')} of the past" if records else ""
    )
    limits = "Only paths, and names written as code, are read: a name in plain prose is not seen."
    return Answer("docs", text, summary, rows, _join_notes(limits, _unreadable_note(atlas)))


def duplicates(atlas: Atlas, text: str = "") -> Answer:
    """Which functions and classes are defined in more than one file that is not a test?"""
    wanted = text.casefold()
    places: dict[str, list[Definition]] = defaultdict(list)
    for definition in atlas.definitions:
        if definition.kind not in ("function", "class") or len(definition.parts) > 1:
            continue
        name = definition.qualname
        if atlas.is_test(definition.file) or len(name.lstrip("_")) < 2:
            continue
        if wanted and wanted not in name.casefold():
            continue
        places[name].append(definition)
    twice = {
        name: found
        for name, found in places.items()
        if len({definition.file for definition in found}) > 1
    }
    order = sorted(twice, key=lambda name: (-len({d.file for d in twice[name]}), name))
    rows = []
    for name in order:
        # One row for each file, at its first definition: overloads in one file are one name.
        first: dict[str, Definition] = {}
        for definition in twice[name]:
            first.setdefault(definition.file, definition)
        for definition in first.values():
            rows.append(
                _row(
                    definition.file,
                    definition.line,
                    f"{definition.kind} {name} ({len(first)} files)",
                )
            )
    scope = f" matching {text}" if text else ""
    summary = f"{_plural(len(twice), 'name')}{scope} defined in more than one file"
    note = (
        "A name defined twice is a question, not a fault: two layers may each need one. "
        "Tests are left out."
    )
    return Answer("duplicates", text, summary, rows, _join_notes(note, _unreadable_note(atlas)))


QUESTIONS = {
    "find": find,
    "dependents": dependents,
    "docs": docs,
    "tests": tests,
}
