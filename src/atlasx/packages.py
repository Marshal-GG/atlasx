"""Which file each name comes from in Kotlin and Java, where a file belongs to a package.

The files of a package see each other's names without an import, whatever folder they are in, so a
name is looked for in a package and not in a file.
"""

from __future__ import annotations

import posixpath
import re
from collections import defaultdict
from collections.abc import Iterator

from atlasx.reader import Edge

BUILDS = frozenset({"build.gradle", "build.gradle.kts", "pom.xml"})
"""The files that make a folder a project, which is built by itself."""
_COMMON = frozenset(
    {"also", "apply", "close", "compareTo", "contains", "copy", "equals", "filter", "first"}
    | {"forEach", "get", "hashCode", "invoke", "isEmpty", "iterator", "last", "let", "map", "next"}
    | {"run", "set", "size", "toString", "use", "with"}
)
"""What a value of nearly any type may have itself."""


_BUILT = re.compile(r"(?:^|/)src/(?:main|\w+Main)/")
"""Where the code that others use is, as Gradle and Maven name it."""


def tells(path: str) -> tuple[list[str], str]:
    """The folders and the name that tell whether the file at [path] is a test.  In ``src/main``
    only the folders before it do: ``src/main/java/org/junit/RepeatedTest.java`` is no test."""
    if built := _BUILT.search(path):
        return path[: built.start()].split("/"), ""
    *folders, name = path.split("/")
    return folders, name


class Linker:
    """Which file each name comes from: by the package it is in, not by the file."""

    def __init__(self, entries: dict[str, dict], endings: tuple[str, ...]) -> None:
        builds = {posixpath.dirname(name) for name in entries if posixpath.basename(name) in BUILDS}
        self.projects = {name: self._project_of(name, builds) for name in entries}
        entries = {name: held for name, held in entries.items() if name.endswith(endings)}
        self.modules = {
            name: held.get("package") or posixpath.splitext(name)[0]
            for name, held in entries.items()
        }
        self.entries = entries
        self.packages: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        """The files of each package that define each name, less what is private to one."""
        self.members: dict[str, set[str]] = defaultdict(set)
        """What each class has, by its last word."""
        self.supers: dict[str, set[str]] = defaultdict(set)
        for name, held in entries.items():
            if "package" not in held:
                continue
            private = set(held.get("private", ()))
            package = self.packages[held["package"]]
            for qualname, _, _ in held["defines"]:
                parts = qualname.split(".")
                if len(parts) > 1:
                    self.members[parts[-2]].add(parts[-1])
                elif parts[0] not in private and name not in package[parts[0]]:
                    package[parts[0]].append(name)
            for kind, above in held["supers"].items():
                self.supers[kind].update(above)
        self._any_member = set().union(*self.members.values())

    @staticmethod
    def _project_of(name: str, builds: set[str]) -> str:
        """The folder of the project that the file [name] is in: the nearest one that is built by
        itself, or the one that holds its ``src``."""
        folder = posixpath.dirname(name)
        while folder and folder not in builds:
            folder = posixpath.dirname(folder)
        if folder:
            return folder
        above, _, _ = f"/{posixpath.dirname(name)}/".partition("/src/")
        if above == f"/{posixpath.dirname(name)}/":
            above, _, _ = above.partition("/test/")
        return above.strip("/")

    def _defined(self, user: str, package: str, name: str, asked: bool = False) -> list[str]:
        """The files that define [name] in [package], as the file [user] sees it.  What is
        internal to another project is seen only when it is [asked] for by its package."""
        files = [held for held in self.packages.get(package, {}).get(name, ()) if held != user]
        if package != self.entries[user]["package"]:
            # A Java class that is not public is its package's alone.
            files = [held for held in files if name not in self.entries[held].get("closed", ())]
        own = self.projects[user]
        near = [held for held in files if self.projects[held] == own]
        far = [
            held for held in files if asked or name not in self.entries[held].get("internal", ())
        ]
        if near or len({self.projects[held] for held in far}) == 1:
            return near or far
        # Two projects may each have one of that name, and which is meant is not said here: those
        # in one folder are built together, and else it is not known.
        beside = posixpath.dirname(own)
        far = [held for held in far if posixpath.dirname(self.projects[held]) == beside]
        return far if len({self.projects[held] for held in far}) == 1 else []

    def _inherited(self, held: dict) -> set[str]:
        """What the classes of a file have from the classes they extend, as far as is known."""
        found: set[str] = set()
        waiting = [above for all_of in held["supers"].values() for above in all_of]
        seen: set[str] = set()
        while waiting:
            name = waiting.pop()
            if name not in seen:
                seen.add(name)
                found |= self.members.get(name, set())
                waiting += self.supers.get(name, ())
        return found

    def edges(self) -> list[Edge]:
        edges: list[Edge] = []
        for name in sorted(self.entries):
            if "package" in self.entries[name]:
                edges += self._edges_of(name, self.entries[name])
        return edges

    def _edges_of(self, user: str, held: dict) -> Iterator[Edge]:
        uses = set(held["uses"])
        own = {qualname for qualname, _, _ in held["defines"] if "." not in qualname}
        taken: set[str] = set()
        stars: list[tuple[str, int]] = []
        for path, alias, line in held["imports"]:
            if alias == "*":
                if ".".join(path) in self.packages:
                    stars.append((".".join(path), line))
                    continue
            else:
                taken.add(alias)
            yield from self._from_a_path(user, path, line)
        for path, line in held["paths"]:
            yield from self._from_a_path(user, path.split("."), line)
        # What a class at the top is written to extend is not what it has from there.
        above = {name for kind in own for name in held["supers"].get(kind, ())}
        hidden = (self._inherited(held) - above) | taken | own
        reads: dict[str, tuple[int, set[str], str]] = {}
        for package, line in [(held["package"], 0), *stars]:
            for name in self._seen_in(package, uses, hidden):
                for file in self._defined(user, package, name):
                    reads.setdefault(file, (line, set(), package if line else ""))[1].add(name)
        for file, (line, names, written) in sorted(reads.items()):
            yield Edge(user, file, line, tuple(sorted(names)), written, None, ())

    def _seen_in(self, package: str, uses: set[str], hidden: set[str]) -> list[str]:
        """The names of [package] that are read in a file with these [uses] and no import."""
        held = self.packages.get(package, {})
        found = [name for name in held if name in uses and name not in hidden]
        for name in held:
            if name in uses or f".{name}" not in uses or name in hidden or name in _COMMON:
                continue
            # What stands after a dot may be a member of what stands before it.
            extended = any(name in self.entries[file].get("receivers", ()) for file in held[name])
            if extended and name not in self._any_member:
                found.append(name)
        return found

    def _from_a_path(self, user: str, path: list[str], line: int) -> Iterator[Edge]:
        """An edge to each file that defines what [path] names, whose start is a package."""
        for end in range(len(path) - 1, 0, -1):
            package = ".".join(path[:end])
            if package in self.packages:
                for file in self._defined(user, package, path[end], asked=True):
                    yield Edge(user, file, line, (path[end],), ".".join(path), None, ())
                return
