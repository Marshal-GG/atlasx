"""What atlasx asks of the module that reads a programming language.

A language is one module that offers what Reader lists, and is named in ``atlasx.languages``.
Everything else, which is how names are compared, how the index is kept and how questions are
answered, is the same for every language.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from atlasx.atlas import Settings


HOLDS_NAMES = frozenset(
    {"actor", "class", "enum", "extension", "interface", "mixin", "module", "namespace", "object"}
    | {"protocol", "struct", "trait", "type", "union"}
)
"""The kinds of definition that hold names of their own, written after them with a dot."""


@dataclass(frozen=True)
class Edge:
    """An import in [importer], at [line], that reaches the file [target]."""

    importer: str
    target: str
    line: int
    """Where it is taken, or 0 when it is seen without an import, as in Kotlin's packages."""
    names: tuple[str, ...]
    """The names imported from [target], such as ``Tree`` in ``from pkg.core import Tree``;
    empty when the module itself is imported."""
    written: str
    """The import as written, such as ``pkg.core`` or ``..core``."""
    reached_as: str | None
    """What the importing code calls the module, when it imports the module itself:
    ``core`` for ``from pkg import core``, ``pkg.core`` for ``import pkg.core``."""
    passes: tuple[tuple[str, str], ...]
    """``(name in [target], name in [importer])`` for each name that a file importing [importer]
    can take from it in turn, as from a package's ``__init__.py``."""
    by_tests: bool = False
    """Whether only the tests that a file of code holds take it, as Rust's often do."""


class Reader(Protocol):
    """A language: what its files define, import and use."""

    SECTION: str
    """Its key in the index, such as ``python``."""
    LANGUAGES: dict[str, tuple[str, ...]]
    """What a person calls the languages it reads, such as ``Python``, each with what the names
    of its files end with."""
    ENDINGS: tuple[str, ...]
    """What the names of all its files end with."""
    SEPARATOR: str
    """What stands between the parts of a module's name: ``.`` in ``pkg.core``."""
    UNSEEN: str
    """What the reader cannot see of who imports what, said beside an answer."""
    UNIMPORTED: str
    """How a file is said to take a name when no import in it names that name's file."""
    SIGNS: tuple[str, ...]
    """What a doc may write between a name and what belongs to it, the language's own sign first:
    ``::`` in ``Ledger::post``."""
    TWICE: frozenset[str]
    """The kinds of definition that are worth a look when two files have one of the same name."""
    GIVING: str
    """What a line holds, as a pattern of ``git grep``, that may define names which no file of the
    repository has.  Asked only of a reader that is CAUTIOUS."""
    FOLLOWED: bool
    """Whether what takes a file's names from another file, which gives them on, depends on the
    file too.  It is so where a package is imported by one file that gives on all the others."""
    CAUTIOUS: bool
    """Whether a name that went counts as still there while its word is anywhere in the
    repository but its docs.  It is for a reader that cannot see each way a name is made."""

    # Names, with --since

    def definitions(self, path: str, source: bytes) -> dict[tuple[str, ...], bool] | None:
        """The names the file [path] defines that a doc may cite, each by its qualified name,
        with whether it is a class.  None when [source] cannot be read."""

    def bindings(self, path: str, source: bytes) -> set[tuple[str, ...]] | None:
        """Every qualified name the file [path] may supply, for telling what is still there.
        None when that cannot be told: it cannot be read, or can supply any name."""

    def given_on(self, text: str) -> set[str]:
        """What in [text], the lines that GIVING finds and the three after each, may define names
        which no file has: each package given on whole, and each mark from which a build makes
        code, with a space and the name of what it marks.
        Asked only of a reader that is CAUTIOUS."""

    def prefixes(self, path: str) -> frozenset[str]:
        """What a doc can write, with a dot, before a name the file [path] defines.  Where a
        language has another sign than a dot, it is a dot here all the same."""

    def called(self, root: Path, path: str, source: bytes) -> frozenset[str]:
        """What else can come before a name of the file [path] under [root], whose bytes are
        [source], when it is not in the path: the name of a package, as [source] or the package's
        own file says it."""

    # The atlas

    def indexed(self, path: str) -> bool:
        """Whether the atlas holds an entry for the file [path]."""

    def entry(self, path: str, source: bytes) -> dict:
        """What the index holds of the file [path], from its own bytes alone.

        ``defines`` lists ``[qualified name, kind, line]`` and ``uses`` the names the code
        reads.  ``error`` is there instead, with the reason, when it cannot be read, and
        ``left out`` when nobody wrote it by hand.  ``declares`` says that what it defines is
        defined by code elsewhere, as a file of types does.
        """

    def link(self, entries: dict[str, dict], settings: Settings) -> tuple[dict[str, str], list]:
        """The name of the module each file is, and an Edge for each import that reaches a file."""

    def given(self, entry: dict, name: str) -> list[str]:
        """The names under which other files can import what the file of [entry] calls [name]."""

    def in_star(self, entry: dict, name: str) -> bool:
        """Whether importing everything from the file of [entry] takes [name]."""

    def is_test(self, path: str) -> bool:
        """Whether the file [path] is a test, by its name or its folder."""

    def test_count(self, entry: dict) -> int:
        """How many tests the file of [entry] holds."""
