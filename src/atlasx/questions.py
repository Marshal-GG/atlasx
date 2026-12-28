"""The questions the atlas answers: does a name exist, what depends on it, which docs mention
it, which tests cover it, and what is defined twice.

Everything here is worked out from the index when a question is asked: which module each file
is, which file each import reaches, and which files are tests or records.  So the index holds
only what each file says about itself.
"""

from __future__ import annotations

import difflib
import posixpath
from collections import defaultdict
from dataclasses import dataclass, field

from atlasx.atlas import OR_A_MEMBER, Settings
from atlasx.check import DEFAULT_EXCLUDES, _excluded
from atlasx.languages import READERS, language_of, spoken
from atlasx.names import about_the_past, named_by, parts_of, without_pointer
from atlasx.reader import HOLDS_NAMES, Edge, Reader
from atlasx.scanner import tails


@dataclass(frozen=True)
class Definition:
    file: str
    qualname: str
    kind: str
    line: int

    @property
    def parts(self) -> tuple[str, ...]:
        return tuple(self.qualname.split("."))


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


_FILES = (*(ending for reader in READERS for ending in reader.ENDINGS), ".md", ".markdown")
"""What a file's name ends with, when it is one the atlas can hold."""


def _used(member: str, uses: set[str]) -> bool:
    """Whether [member], of a class, is among the names used: by itself, or after a dot."""
    return member in uses or f".{member}" in uses


def _row(file: str, line: int | None, what: str) -> dict:
    return {"file": file, "line": line, "what": what}


class Atlas:
    """The index, with what can be worked out from it about the repository as a whole."""

    def __init__(self, index: dict, settings: Settings | None = None) -> None:
        self.settings = settings or Settings()
        self.docs: dict[str, dict] = index["docs"]
        self.code: dict[str, dict] = {}
        """The entry of each file of code, whatever its language."""
        self.readers: dict[str, Reader] = {}
        self.modules: dict[str, str] = {}
        self.edges: list[Edge] = []
        for reader in READERS:
            entries = index[reader.SECTION]
            modules, edges = reader.link(entries, self.settings)
            self.modules.update(modules)
            self.edges += edges
            for name in modules:
                self.code[name] = entries[name]
                self.readers[name] = reader
        self.files = set(self.code)
        self.definitions = [
            Definition(name, qualname, kind, line)
            for name, entry in sorted(self.code.items())
            for qualname, kind, line in entry.get("defines", ())
        ]
        self.into: dict[str, list[Edge]] = defaultdict(list)
        for edge in self.edges:
            self.into[edge.target].append(edge)

    # What a file is

    def is_test(self, name: str) -> bool:
        return self.readers[name].is_test(name) or _excluded(name, self.settings.tests)

    def is_record(self, doc: str) -> bool:
        return (
            _excluded(doc, DEFAULT_EXCLUDES)
            or _excluded(doc, self.settings.records)
            or about_the_past(doc)
        )

    def test_count(self, name: str) -> int:
        """How many tests the file [name] holds."""
        return self.readers[name].test_count(self.code[name])

    def marked(self, mark: str) -> dict[str, list[str]]:
        """The files whose entry holds [mark], ``error`` or ``left out``, by their language."""
        found: dict[str, list[str]] = defaultdict(list)
        for name, entry in self.code.items():
            if mark in entry:
                found[language_of(name)].append(name)
        return found

    def languages(self) -> str:
        """The languages the repository has code in: ``Python``, or ``Python or JavaScript``."""
        names = {language_of(name) for name in self.files}
        there = [name for reader in READERS for name in reader.LANGUAGES if name in names]
        return spoken(there, "or") or "Python"

    # What a question is about

    def subject(self, text: str) -> tuple[list[str], list[Definition]]:
        """The files, and the definitions, that [text] names.

        A path names a file: ``src/app.py``, or the files whose path ends with it, such as
        ``app.py`` or ``pkg/app.py``.
        A dotted name names the modules it is the name of, or ends the name of, and the
        definitions it ends: ``exists`` names ``Tree.exists``.  A dotted name longer than a
        definition must start with the definition's module: ``pkg.core.Tree``.
        """
        text = without_pointer(text.strip().removeprefix("@"))
        if text.endswith(")") and "(" in text:
            text = text[: text.index("(")]
        everything = self.files | set(self.docs)
        if "/" in text or text.endswith(_FILES):
            path = posixpath.normpath(text.removeprefix("./"))
            if path in everything:
                return [path], []
            matching = [name for name in everything if name.endswith("/" + path)]
            files = sorted(matching or self._called(path))
            if files or "/" in text or not text.endswith(OR_A_MEMBER):
                return files, []

        files = self._called(text)
        written = {reader.SECTION: parts_of(text, reader) for reader in READERS}
        found = []
        for definition in self.definitions:
            qualname = definition.parts
            parts = written[self.readers[definition.file].SECTION]
            if not parts:
                continue
            if len(parts) <= len(qualname):
                if named_by(parts, qualname[-len(parts) :]):
                    found.append(definition)
            elif named_by(parts[-len(qualname) :], qualname) and self._in_module(
                parts[: -len(qualname)], definition.file, definition
            ):
                found.append(definition)
        if found:
            # Where a module is called by its path, a file is often called what it defines, as
            # Button.tsx is for Button: a bare name is then the definition's.
            files = [name for name in files if self.readers[name].SEPARATOR == "."]
        return files, found

    def _called(self, text: str) -> list[str]:
        """The files whose module is called [text], or has a name that ends with it."""
        return sorted(
            name
            for name, module in self.modules.items()
            if module and (module == text or module.endswith(self.readers[name].SEPARATOR + text))
        )

    def shown(self, definition: Definition) -> str:
        """The name of [definition] as its language writes it: ``Ledger::post`` in Rust."""
        return definition.qualname.replace(".", self.readers[definition.file].SIGNS[0])

    def _in_module(self, prefix: tuple[str, ...], file: str, definition: Definition) -> bool:
        """Whether [prefix] can come before the name of [definition], in [file]: its module, or
        what it extends, as ``List`` does before ``sum`` of ``fun List<Int>.sum()``."""
        reader = self.readers[file]
        written = ".".join(prefix)
        if written in self.code[file].get("receivers", {}).get(definition.qualname, ()):
            return True
        if not prefix or written in reader.prefixes(file):
            return True
        # The names of a namespace may be in one file and in none of its folders.
        space = self.code[file].get("spaces", {}).get(definition.parts[0], "")
        if written in tails(space.split("::")):
            return True
        # The name of a crate or a package is in no path.
        module = self.modules[file].split(reader.SEPARATOR) if reader.FOLLOWED else ()
        return written in tails(module)

    def close_names(self, text: str) -> list[str]:
        """Names in the atlas spelt like [text], for when it names nothing."""
        known = {definition.parts[-1] for definition in self.definitions}
        known |= {definition.qualname for definition in self.definitions}
        known |= {module for module in self.modules.values() if module}
        return difflib.get_close_matches(text, sorted(known), n=5, cutoff=0.75)

    # Who depends on what

    def importers(self, file: str) -> list[Edge]:
        return sorted(self.into.get(file, ()), key=lambda edge: (edge.importer, edge.line))

    def users(self, definition: Definition) -> list[tuple[str, int | None, str, bool]]:
        """``(file, line, how, whether only its tests do)`` for each file that depends on
        [definition].

        A file depends on it when it imports it from its module, or from a module that
        imports it in turn (a package's ``__init__.py`` often does), or imports one of those
        modules and uses the name.  For a method or a field, the file must also use its own
        name: ``exists`` for ``Tree.exists``.
        """
        owner = definition.parts[0]
        last = definition.parts[-1]
        reader = self.readers[definition.file]
        # Each file that can be asked for it, with the name it gives it: a file may pass
        # "Button" on as "default", or the other way round.
        providers = dict.fromkeys(
            (definition.file, name) for name in reader.given(self.code[definition.file], owner)
        )
        queue = list(providers)

        def in_star(edge: Edge, name: str) -> bool:
            """Whether [edge] takes everything from a module, [name] with it."""
            return "*" in edge.names and reader.in_star(self.code[edge.target], name)

        while queue:
            provider, name = queue.pop()
            for edge in self.into.get(provider, ()):
                onward = [given for taken, given in edge.passes if taken == name]
                if not onward and in_star(edge, name):
                    onward = [name]
                for given in onward:
                    if (edge.importer, given) not in providers:
                        providers[edge.importer, given] = None
                        queue.append((edge.importer, given))

        found: dict[str, tuple[str, int | None, str, bool]] = {}
        for provider, name in providers:
            module = self.modules[provider]
            for edge in self.importers(provider):
                if edge.importer == definition.file:
                    continue
                if edge.importer in found and (edge.by_tests or not found[edge.importer][3]):
                    continue
                uses = set(self.code[edge.importer].get("uses", ()))
                if edge.by_tests:
                    uses.update(self.code[edge.importer].get("tests use", ()))
                if name in edge.names:
                    how = f"imports {owner} from {module or edge.written}"
                    if not edge.line:
                        how = f"uses {owner} {self.readers[definition.file].UNIMPORTED}"
                elif in_star(edge, name):
                    how = f"imports * from {module or edge.written}, {owner} with it"
                elif edge.reached_as and f"{edge.reached_as}.{name}" in uses:
                    how = f"imports {module or edge.written} and uses {owner}"
                else:
                    continue
                if len(definition.parts) > 1 and not _used(last, uses):
                    continue
                if provider != definition.file:
                    how += f" (which has it from {self.modules[definition.file]})"
                how += " in its tests" if edge.by_tests else ""
                found[edge.importer] = (edge.importer, edge.line or None, how, edge.by_tests)
        own = set(self.code[definition.file].get("uses", ()))
        if last in own or (len(definition.parts) > 1 and _used(last, own)):
            how = "uses it in its own file"
            found.setdefault(definition.file, (definition.file, None, how, False))
        elif self._used_by_its_tests(definition):
            how = "uses it in its own tests"
            found.setdefault(definition.file, (definition.file, None, how, True))
        return sorted(found.values(), key=lambda item: item[0])

    def users_of_its_names(self, name: str) -> list[tuple[str, int | None, str, bool]]:
        """What takes one of the names of the file [name] from any file, where the language's
        imports are followed that far, and the file itself when its own tests use one."""
        if not self.readers[name].FOLLOWED:
            return []
        found: dict[str, tuple[str, int | None, str, bool]] = {}
        for definition in self.definitions:
            if definition.file != name or len(definition.parts) > 1:
                continue
            for user in self.users(definition):
                if user[0] != name or user[3]:
                    found.setdefault(user[0], user)
        return sorted(found.values())

    def may_use(self, definition: Definition) -> list[str]:
        """The files that use a member called as [definition] is, such as ``.post``, and do not name
        its class: nothing tells what it is a member of, but nothing else here is called so.  A file
        that names a class called so, and does not take it from here, means another's."""
        *_, owner, member = ("", *definition.parts)
        same = [other for other in self.definitions if other.parts[-1] == member]
        if len(definition.parts) == 1 or any(other.parts != definition.parts for other in same):
            return []
        reader = self.readers[definition.file]
        known = {definition.file, *(row[0] for row in self.users(definition))}
        return [
            name
            for name, entry in sorted(self.code.items())
            if name not in known
            and self.readers[name] is reader
            and owner not in entry.get("uses", ())
            and any(used.endswith(f".{member}") for used in entry.get("uses", ()))
        ]

    def _used_by_its_tests(self, definition: Definition) -> bool:
        """Whether the tests in the file of [definition], beside the code, use it."""
        read = set(self.code[definition.file].get("tests use", ()))
        last = definition.parts[-1]
        return last in read or (len(definition.parts) > 1 and _used(last, read))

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
                    self._cites(name, definition) for definition in definitions
                ):
                    found[doc].add(line)
        return {doc: sorted(lines) for doc, lines in sorted(found.items())}

    def _cites(self, name: str, definition: Definition) -> bool:
        """Whether [name], as a doc writes it, names [definition].

        The definition must be written whole, ``Tree.exists`` for a method; before it there
        may be its module, and after it, when it is a class or the like, what belongs to it.
        """
        parts = parts_of(name, self.readers[definition.file])
        qualname = definition.parts
        size = len(qualname)
        for start in range(len(parts) - size + 1):
            if not named_by(parts[start : start + size], qualname):
                continue
            if start + size < len(parts) and definition.kind not in HOLDS_NAMES:
                continue
            if self._in_module(parts[:start], definition.file, definition):
                return True
        return False


# The questions


def _unreadable_note(atlas: Atlas) -> str | None:
    return _unseen(atlas.marked("error"), "could not be read")


def _left_out_note(atlas: Atlas) -> str | None:
    return _unseen(atlas.marked("left out"), "are minified or generated")


def _unseen(files: dict[str, list[str]], why: str) -> str | None:
    """One line for each language that says which [files] hold what no answer can."""
    lines = []
    for language, names in files.items():
        shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
        lines.append(f"{len(names)} {language} file(s) {why}, so nothing in them is seen: {shown}.")
    return "\n".join(lines) if lines else None


def _join_notes(*notes: str | None) -> str | None:
    kept = [note for note in notes if note]
    return "\n".join(kept) if kept else None


def _unknown(atlas: Atlas, question: str, text: str) -> Answer:
    close = atlas.close_names(text)
    hint = f" Did you mean {', '.join(close)}?" if close else ""
    return Answer(
        question,
        text,
        f"{text} is not a file, module or name in the {atlas.languages()} code or the docs.{hint}",
        note=_join_notes(_unreadable_note(atlas), _left_out_note(atlas)),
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
        _row(definition.file, definition.line, f"{definition.kind} {atlas.shown(definition)}")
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
    files = [name for name in files if name in atlas.code]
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
            of_tests = edge.by_tests or atlas.is_test(edge.importer)
            if edge.importer in seen or (tests_only and not of_tests):
                continue
            seen.add(edge.importer)
            what = f"imports {atlas.modules[name] or edge.written}"
            if not edge.line:
                what = f"uses {spoken(edge.names[:3], 'and')} {atlas.readers[name].UNIMPORTED}"
            if tests_only:
                what = f"{_plural(atlas.test_count(edge.importer), 'test')}; {what}"
            rows.append(_row(edge.importer, edge.line or None, about + what))
        for importer, line, how, by_tests in atlas.users_of_its_names(name):
            if importer in seen or (tests_only and not (by_tests or atlas.is_test(importer))):
                continue
            seen.add(importer)
            what = how
            if tests_only:
                what = f"{_plural(atlas.test_count(importer), 'test')}; {what}"
            rows.append(_row(importer, line, about + what))
        users |= seen
    for definition in definitions:
        about = f"{definition.kind} {atlas.shown(definition)}: " if several else ""
        for importer, line, how, by_tests in atlas.users(definition):
            if tests_only and not (by_tests or atlas.is_test(importer)):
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
        named = {*files, *(definition.file for definition in definitions)}
        limits = "Only direct dependents: ask again about each for what depends on them. "
        limits += " ".join(
            reader.UNSEEN
            for reader in READERS
            if any(atlas.readers[name] is reader for name in named)
        )
    if len(definitions) == 1 and not files:
        limits += _others_note(atlas, definitions[0], tests_only)
    if several:
        summary += f" (it names {_plural(len(files) + len(definitions), 'thing')}: see find)"
    return Answer(question, text, summary, rows, _join_notes(limits, _unreadable_note(atlas)))


_NAMED = 5
"""How many of the files that may use a member are named."""


def _others_note(atlas: Atlas, definition: Definition, tests_only: bool) -> str:
    """Which files may use [definition], a member of a class that they do not name."""
    found = [name for name in atlas.may_use(definition) if atlas.is_test(name) or not tests_only]
    if not found:
        return ""
    member, of = definition.parts[-1], definition.parts[-2]
    more = f"{len(found)} more {'test ' if tests_only else ''}file{'' if len(found) == 1 else 's'}"
    listed = found[:_NAMED]
    if len(found) > _NAMED:
        listed.append(f"{len(found) - _NAMED} more")
    verb = "uses" if len(found) == 1 else "use"
    return (
        f"\n{more} {verb} a .{member} without naming {of}, and may mean this one: "
        f"{spoken(listed, 'and')}."
    )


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
    # By language too: code in one cannot use the other's, so neither is a copy to do away with.
    places: dict[tuple[str, str], list[Definition]] = defaultdict(list)
    for definition in atlas.definitions:
        if len(definition.parts) > 1 or definition.kind not in atlas.readers[definition.file].TWICE:
            continue
        name = definition.qualname
        if atlas.is_test(definition.file) or len(name.strip("_$")) < 2:
            continue
        if name == "main" and len(atlas.readers[definition.file].SIGNS) > 1:
            # Where a program starts, which each has to call so.
            continue
        if wanted and wanted not in name.casefold():
            continue
        if not atlas.code[definition.file].get("declares"):
            places[name, atlas.readers[definition.file].SECTION].append(definition)
    twice = {
        name: found
        for name, found in places.items()
        if len({definition.file for definition in found}) > 1
    }
    order = sorted(twice, key=lambda name: (-len({d.file for d in twice[name]}), name))
    rows = []
    for name, language in order:
        # One row for each file, at its first definition: overloads in one file are one name.
        first: dict[str, Definition] = {}
        for definition in twice[name, language]:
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
