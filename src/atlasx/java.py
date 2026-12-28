"""What Java files define, import and use.  Which file each name comes from is worked out in
``atlasx.packages``, as for Kotlin."""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

from atlasx.javascript import _generated
from atlasx.packages import BUILDS, Linker, tells
from atlasx.reader import HOLDS_NAMES, Edge
from atlasx.scanner import (
    END,
    NAME,
    TEXT,
    LeftOut,
    Reading,
    Tokens,
    Unreadable,
    decoded,
    syntax,
    tails,
)

if TYPE_CHECKING:
    from atlasx.atlas import Settings

_BLOCK = re.compile(r"\"\"\"(?:[^\\\"]|\\.|\"(?!\"\"))*+\"\"\"", re.DOTALL)


def _block(tokens: Tokens, at: int) -> int:
    """Read the text of several lines at [at]."""
    found = _BLOCK.match(tokens.text, at)
    if found is None:
        raise tokens.unreadable(at, "a quote is never closed")
    tokens.add(TEXT, found.group(), at, found.end())
    return found.end()


_SYNTAX = syntax(
    names=r"(?!\d)[\w$]+",
    signs=r"->|::|\.\.\.|&&|\|\||\+\+|--|[-+*/%&|^=!]=|<=|[^\w\s'\"`\\#]",
    texts=r"\"(?!\"\")(?:[^\"\\\n]|\\[^\n])*+\"|\"\"(?!\")|'(?:[^'\\\n]|\\[^\n][^'\n]*)'",
    quotes=r"\"\"\"",
    text=_block,
    values=r"0[xX][\w.]+(?:(?<=[pP])[-+]\w+)?|\.?\d[\w.]*(?:(?<=[eE])[-+]\d\w*)?",
    nested=False,
)

_MODIFIERS = frozenset(
    {"abstract", "default", "final", "native", "private", "protected", "public", "sealed"}
    | {"static", "strictfp", "synchronized", "transient", "volatile"}
)
_KEYWORDS = _MODIFIERS - {"sealed"} | frozenset(
    {"_", "assert", "boolean", "break", "byte", "case", "catch", "char", "class", "const"}
    | {"continue", "do", "double", "else", "enum", "extends", "false", "finally", "float", "for"}
    | {"goto", "if", "implements", "import", "instanceof", "int", "interface", "long", "new"}
    | {"null", "package", "return", "short", "super", "switch", "this", "throw", "throws", "true"}
    | {"try", "void", "while"}
)
"""The words that can name nothing."""
_GIVEN = frozenset({"boolean", "byte", "char", "double", "float", "int", "long", "short", "void"})
"""The words that a name may follow where it is declared."""
_NEVER_IN_A_TYPE = frozenset(
    {";", "=", "==", "!=", "&&", "||", "+", "-", "*", "/", "{", "(", "->", "<=", "%", "|", ":"}
)
_TESTS = frozenset(
    {"Test", "ParameterizedTest", "RepeatedTest", "TestFactory", "TestTemplate", "Theory"}
)
_AFTER_A_LOCAL = ("=", ";", ":", ",", ")", "->", "&&", "||", "?", "[", "(")
"""What may stand after a name where a function declares it, or a class without a name
does, with its type before it."""


class _File(Reading):
    """What one Java file defines, imports and uses."""

    def __init__(self, tokens: Tokens, tested: bool, uses: bool = True) -> None:
        super().__init__(tokens)
        self.tested = tested
        self.package = ""
        self.imports: list[tuple[list[str], str, int]] = []
        """``(path, name here, line)``; the name is ``*`` when all of it is taken."""
        self.closed: set[str] = set()
        """The types that only their own package sees, as they are not ``public``."""
        self.supers: dict[str, list[str]] = {}
        """What each type is written to extend, by the last words of their names."""
        self.paths: dict[str, int] = {}
        """The line of each name written with its package, such as ``shop.money.Ledger``."""
        self.tests = 0
        self._aside: set[int] = set()
        self._types_taken: list[tuple[int, int, int]] = []
        """Where a declaration takes types, from ``<`` to after ``>``, and where they hold to."""
        self._items(0, tokens.count, "", "")
        if not uses:
            return
        self._around_each = self.around()
        self._locals()
        self._reads()

    def _after_annotation(self, token: int) -> int:
        """The token after the annotation at [token]."""
        token += 1
        while self.kinds[token] == NAME and self.sign(token + 1, "."):
            token += 2
        token += 1
        return self.tokens.after(token) if self.sign(token, "(") else token

    def _after_modifiers(self, token: int) -> tuple[int, set[str]]:
        """The token after the annotations and modifiers at [token], and the words of them."""
        found: set[str] = set()
        while True:
            if self.sign(token, "@") and not self.is_name(token + 1, "interface"):
                after = self._after_annotation(token)
                name = after - 1 if not self.sign(after - 1, ")") else self._opens(after - 1) - 1
                if self.kinds[name] == NAME:
                    found.add(f"@{self.words[name]}")
                token = after
            elif self.is_name(token, "non") and self.sign(token + 1, "-"):
                self._aside.update((token, token + 2))
                token += 3
            elif self.is_name(token, *_MODIFIERS) and not self.sign(token + 1, "=", ";", "(", "."):
                found.add(self.words[token])
                token += 1
            else:
                return token, found

    def _opens(self, token: int) -> int:
        return self.tokens.opening[token]

    # Declarations

    def _items(self, token: int, end: int, owner: str, kind: str) -> None:
        """Read the declarations from [token] to [end], members when there is an [owner]."""
        while token < end:
            if self.sign(token, ";"):
                token += 1
                continue
            start = token
            token, modifiers = self._after_modifiers(token)
            if token >= end:
                raise self.not_read(start)
            word, after = self.words[token], token + 1
            if not owner and word in ("package", "import") and self.kinds[token] == NAME:
                token = self._heading(token)
            elif not owner and self.is_name(token, "module", "open") and self.kinds[after] == NAME:
                # module-info.java says what a module needs and gives, and defines no name.
                while not self.sign(token, "{"):
                    if self.kinds[token] == END or self.sign(token, ";", "="):
                        raise self.not_read(token)
                    token += 1
                self._aside.update(range(start, self.tokens.after(token)))
                token = self.tokens.after(token)
            elif self._is_type(token):
                token = self._type(token, end, owner, kind, modifiers)
            elif self.sign(token, "{") and owner:
                token = self.tokens.after(token)
            else:
                token = self._member(token, end, owner, modifiers)

    def _is_type(self, token: int) -> bool:
        """Whether a class, or the like, is declared at [token]."""
        after = token + 1
        if self.sign(token, "@"):
            return self.is_name(after, "interface")
        if self.is_name(token, "class", "interface", "enum"):
            return self.kinds[after] == NAME
        return self.is_name(token, "record") and (
            self.kinds[after] == NAME and self.sign(after + 1, "(", "<")
        )

    def _name(self, owner: str, token: int, kind: str) -> str:
        """Note what is declared at [token]; its qualified name."""
        if self.kinds[token] != NAME or self.words[token] in _KEYWORDS - {"_"}:
            raise self.not_read(token)
        self.declared.add(token)
        word = self.words[token]
        name = f"{owner}.{word}" if owner else word
        if word != "_":
            self.define(name, kind, token)
        return name

    def _heading(self, token: int) -> int:
        """Read the ``package`` or ``import`` at [token]."""
        line, at, path = self.tokens.line_of(token), token + 1, []
        at += self.is_name(at, "static")
        whole = self.is_name(at, "module") and self.kinds[at + 1] == NAME
        at += whole
        while self.kinds[at] == NAME:
            path.append(self.words[at])
            at += 1
            if not self.sign(at, "."):
                break
            at += 1
        everything = self.sign(at, "*")
        at += everything
        if not self.sign(at, ";") or not path:
            raise self.not_read(at)
        if self.words[token] == "package":
            self.package = ".".join(path)
        elif not whole:
            self.imports.append((path, "*" if everything else path[-1], line))
            if not everything:
                self.uses.add(f".{path[-1]}")
        self._aside.update(range(token, at))
        return at + 1

    def _takes_types(self, token: int) -> int:
        """Note the types that a declaration takes at [token]; the token after them."""
        if not self.sign(token, "<"):
            return token
        closed = self.angles(token, _NEVER_IN_A_TYPE)
        if closed is None:
            raise self.not_read(token)
        self._types_taken.append((token, closed, closed))
        return closed

    def _hold_types_to(self, first: int, last: int) -> None:
        """Say that the types taken since the [first] of them hold to [last]."""
        for number in range(first, len(self._types_taken)):
            opens, closes, held = self._types_taken[number]
            if held == closes:
                self._types_taken[number] = (opens, closes, last)

    def _type(self, token: int, end: int, owner: str, within: str, modifiers: set[str]) -> int:
        """Read the class, or the like, at [token]."""
        kind = "annotation" if self.sign(token, "@") else self.words[token]
        at = token + (2 if kind == "annotation" else 1)
        name = self._name(owner, at, kind)
        if not owner and "public" not in modifiers:
            self.closed.add(name)
        started, taken = at + 1, len(self._types_taken)
        at = self._takes_types(started)
        if kind == "record":
            if not self.sign(at, "("):
                raise self.not_read(at)
            for part in self._parameters(at):
                self._name(name, part, "component")
            at = self.tokens.after(at)
        supers = self.supers.setdefault(self.words[started - 1], [])
        while at < end and not self.sign(at, "{"):
            if self.kinds[at] == NAME:
                if self.words[at] not in _KEYWORDS and not self.sign(at + 1, "."):
                    supers.append(self.words[at])
            elif not self.sign(at, ".", ",", "<", "@", "&"):
                raise self.not_read(at)
            closed = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
            at = closed or (self._after_annotation(at) if self.sign(at, "@") else at + 1)
        if not self.sign(at, "{"):
            raise self.not_read(at)
        opens, last = at, self.tokens.closing[at]
        self._hold_types_to(taken, last)
        before = len(self.defines)
        inside = self._constants(at + 1, last, name) if kind == "enum" else at + 1
        self._items(inside, last, name, kind)
        depth = name.count(".") + 1
        parts = [token for token, _, _ in self.defines[before:]]
        if kind == "record":
            parts += [held for held, _, _ in self.defines[:before] if held.startswith(f"{name}.")]
        for held in parts:
            words = held.split(".")
            if len(words) == depth + 1:
                # Not in what it extends, which is read outside it.
                self.scopes.add(words[-1], opens, last, True)
        return last + 1

    def _constants(self, at: int, end: int, owner: str) -> int:
        """Read the constants of an enum; the token where its members start."""
        while at < end and not self.sign(at, ";"):
            while self.sign(at, "@"):
                at = self._after_annotation(at)
            self._name(owner, at, "constant")
            at += 1
            if self.sign(at, "("):
                at = self.tokens.after(at)
            if self.sign(at, "{"):
                self._nameless(at)
                at = self.tokens.after(at)
            if self.sign(at, ","):
                at += 1
            elif at < end and not self.sign(at, ";"):
                raise self.not_read(at)
        return at

    def _nameless(self, opens: int) -> None:
        """Read the body, at [opens], of what has no name that a doc could write."""
        before, seen, tests = len(self.defines), set(self._seen), self.tests
        self._items(opens + 1, self.tokens.closing[opens], "_", "class")
        del self.defines[before:]
        self._seen, self.tests = seen, tests

    def _member(self, token: int, end: int, owner: str, modifiers: set[str]) -> int:
        """Read the field, the method or the constructor at [token]."""
        taken = len(self._types_taken)
        at = self._takes_types(token)
        while self.sign(at, "@"):
            at = self._after_annotation(at)
        started = at
        while not self.sign(at, "(", "=", ";", ",", "{"):
            if self.kinds[at] == NAME or self.sign(at, ".", "[", "?", "&", "..."):
                at = self.tokens.after(at)
            elif self.sign(at, "@"):
                at = self._after_annotation(at)
            else:
                closed = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
                if closed is None:
                    raise self.not_read(at)
                at = closed
        name = at - 1
        while self.sign(name, "]"):
            name = self._opens(name) - 1
        if self.sign(at, "(", "{"):
            return self._method(at, name, started, owner, modifiers, taken)
        if name <= started:
            raise self.not_read(started)
        while True:
            self._name(owner, name, "field")
            while at < end and not self.sign(at, ",", ";"):
                closed = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
                at = closed or self.tokens.after(at)
            if self.sign(at, ";"):
                return at + 1
            name = at + 1
            if not self.sign(at, ",") or self.kinds[name] != NAME:
                raise self.not_read(at)
            at = name + 1

    def _method(
        self, at: int, name: int, started: int, owner: str, modifiers: set[str], taken: int
    ) -> int:
        """Read what the method, or the constructor, whose name is at [name] takes and does."""
        takes = at if self.sign(at, "(") else None
        if name > started:
            if takes is None:
                raise self.not_read(at)
            self._name(owner, name, "method" if owner else "function")
            plain = self.tested and "public" in modifiers and self.words[name].startswith("test")
            marked = any(f"@{word}" in modifiers for word in _TESTS)
            self.tests += marked or (plain and self.sign(takes + 1, ")"))
        elif self.kinds[name] != NAME or self.words[name] != owner.rpartition(".")[2]:
            if owner != "_":
                raise self.not_read(started)
        else:
            self._aside.add(name)
        if takes is not None:
            at = self.tokens.after(takes)
        while not self.sign(at, "{", ";"):
            if self.kinds[at] == END or at in self.tokens.opening:
                raise self.not_read(at)
            at = self.tokens.after(at)
        last = self.tokens.closing[at] if self.sign(at, "{") else at
        if takes is not None:
            for part in self._parameters(takes):
                self.declared.add(part)
                self.scopes.add(self.words[part], takes, last)
        self._hold_types_to(taken, last)
        return last + 1

    def _parameters(self, opens: int) -> Iterator[int]:
        """The names that what is in the bracket at [opens] takes, each after its type."""
        at, closes = opens + 1, self.tokens.closing[opens]
        while at < closes:
            name = None
            while at < closes and not self.sign(at, ","):
                if self.kinds[at] == NAME:
                    name = at
                closed = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
                at = closed or (
                    self._after_annotation(at) if self.sign(at, "@") else self.tokens.after(at)
                )
            if name is not None and self.words[name] != "this":
                yield name
            at += 1

    # Names that a function declares for itself

    def _locals(self) -> None:
        for opens, closes, last in self._types_taken:
            at, fresh = opens + 1, True
            while at < closes - 1:
                if self.sign(at, "@"):
                    at = self._after_annotation(at)
                    continue
                if fresh and self.kinds[at] == NAME:
                    self.declared.add(at)
                    self.scopes.add(self.words[at], opens, last)
                fresh = self.sign(at, ",")
                closed = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
                at = closed or self.tokens.after(at)
        blocks: list[int] = []
        """The end of each block that a token is in."""
        for token in range(self.tokens.count):
            if self.sign(token, "{"):
                blocks.append(self.tokens.closing[token])
            elif self.sign(token, "}"):
                blocks.pop()
            elif not blocks or self.kinds[token] != NAME or token in self.declared:
                continue
            elif self._is_type(token):
                self._aside.add(token)
                if token + 1 not in self.declared:
                    self.declared.add(token + 1)
                    self.scopes.add(self.words[token + 1], token, blocks[-1])
            elif self._is_local(token):
                self.declared.add(token)
                self.scopes.add(self.words[token], token, blocks[-1])

    def _is_local(self, token: int) -> bool:
        """Whether a name is declared at [token], in a function: after its type, or as what a
        lambda takes."""
        if self.words[token] in _KEYWORDS or token in self._aside:
            return False
        before, after = token - 1, token + 1
        if self.sign(after, "->"):
            return not self.is_name(before, "case") and not self.sign(before, ".")
        if self.sign(before, "(", ",") and self.sign(after, ",", ")"):
            # (a, b) -> ...
            around = self._around_each[token]
            return (
                around is not None
                and self.sign(around, "(")
                and self.sign(self.tokens.after(around), "->")
            )
        if not self.sign(after, *_AFTER_A_LOCAL) and not self.is_name(after, "when"):
            return False
        if self.kinds[before] == NAME:
            start = before
            while self.sign(start - 1, "."):
                start -= 2
            if self.sign(start - 1, "@"):
                # @Nullable Page[] pages
                return False
            return self.words[before] not in _KEYWORDS or self.words[before] in _GIVEN
        if self.sign(before, ">"):
            return before in self._type_ends()
        return self.sign(before, "...") or (
            self.sign(before, "]") and self._opens(before) == before - 1
        )

    def _type_ends(self) -> set[int]:
        """Each ``>`` that closes the types which a type is given."""
        if self._closers is None:
            self._closers = {
                closed - 1
                for token in range(self.tokens.count)
                if self.sign(token, "<")
                and (closed := self.angles(token, _NEVER_IN_A_TYPE)) is not None
            }
        return self._closers

    _closers: set[int] | None = None

    # Uses

    def _reads(self) -> None:
        """Read every token: the names used."""
        for token in range(self.tokens.count):
            if self.kinds[token] != NAME or token in self._aside or token in self.declared:
                continue
            word = self.words[token]
            if self.sign(token - 1, ".", "::"):
                self.uses.add(f".{word}")
                continue
            if word in _KEYWORDS or self.is_name(token - 1, "break", "continue"):
                continue
            if word == "when" and (token - 1 in self.declared or self.sign(token - 1, ")")):
                # case Page page when page.open -> ...
                continue
            if self.sign(token + 1, ":") and self.sign(token - 1, ";", "{", "}", ")"):
                # A label.
                continue
            if self.sign(token + 1, "=") and self._in_an_annotation(token):
                self.uses.add(f".{word}")
                continue
            local = self.scopes.of(word, token)
            if local is not None:
                if local:
                    self.uses.add(f".{word}")
                continue
            self.uses.add(word)
            if self.sign(token + 1, ".") and self.kinds[token + 2] == NAME:
                self.uses.add(f"{word}.{self.words[token + 2]}")
                if word[0].islower():
                    self._path(token)

    def _in_an_annotation(self, token: int) -> bool:
        """Whether the name at [token] says which value an annotation is given: ``@A(b = 1)``."""
        around = self._around_each[token]
        if around is None or not self.sign(around, "(") or not self.sign(token - 1, "(", ","):
            return False
        at = around - 1
        while self.sign(at - 1, "."):
            at -= 2
        return self.sign(at - 1, "@")

    def _path(self, token: int) -> None:
        """Note the name at [token] when it may be written with its package."""
        parts, at = [self.words[token]], token
        while self.sign(at + 1, ".") and self.kinds[at + 2] == NAME and parts[-1][0].islower():
            at += 2
            parts.append(self.words[at])
        if len(parts) > 1 and parts[-1][0].isupper():
            self.paths.setdefault(".".join(parts), self.tokens.line_of(token))


# The language

SECTION = "java"
LANGUAGES = {"Java": (".java",)}
ENDINGS = (".java",)
SEPARATOR = "."
UNSEEN = (
    "In Java, a file that uses a member of a class without naming the class is not seen, nor is "
    "what Kotlin code or generated code uses."
)
UNIMPORTED = "without an import"
CAUTIOUS = True
SIGNS = (".", "#", "::")
TWICE = frozenset({"annotation", "class", "enum", "interface", "record"})
FOLLOWED = True
_WORD = re.compile(r"[\w$]+")


def read(path: str, source: bytes, uses: bool = True) -> _File:
    """What the file [path], whose bytes are [source], holds, the names it [uses] too or not.
    Raises Unreadable or LeftOut."""
    text = decoded(source)
    tokens = Tokens(text, _SYNTAX)
    if _generated(text[: tokens.starts[0]]):
        raise LeftOut("generated")
    try:
        return _File(tokens, is_test(path), uses)
    except RecursionError:
        raise Unreadable("line 1: nested too deeply") from None


# Names, with --since


def definitions(path: str, source: bytes) -> dict[tuple[str, ...], bool] | None:
    """The names [source] defines, each with whether it holds names of its own."""
    try:
        file = read(path, source, uses=False)
    except LeftOut:
        return {}
    except Unreadable:
        return None
    return {tuple(name.split(".")): kind in HOLDS_NAMES for name, kind, _ in file.defines}


def bindings(path: str, source: bytes) -> set[tuple[str, ...]] | None:
    """The names [source] defines, and every word in it outside its comments: a scanner cannot
    tell every way in which a name is made."""
    try:
        return read(path, source, uses=False).every_word(_WORD)
    except (LeftOut, Unreadable):
        return None


GIVING = r"^[[:space:]]*@[A-Za-z]"
"""What a line holds that may define a name which no file has: an annotation, from which a build
makes code."""
_ANNOTATION = re.compile(r"^\s*@([\w.]+)([^\n]*(?:\n(?!--)[^\n]*){0,3})", re.MULTILINE)
_MARKED = re.compile(r"\b(?:class|interface|enum|record)\s+(\w+)|(\w+)\s*(?:\(|=|;)")
_MAKES_NOTHING = frozenset(
    {"After", "AfterAll", "AfterClass", "AfterEach", "Autowired", "Bean", "Before", "BeforeAll"}
    | {"BeforeClass", "BeforeEach", "Beta", "CanIgnoreReturnValue", "CheckReturnValue"}
    | {"Component", "Conditional", "Configuration", "Controller", "Deprecated", "Disabled"}
    | {"DisplayName", "Documented", "FunctionalInterface", "GuardedBy", "GwtCompatible"}
    | {"GwtIncompatible", "Ignore", "Inherited", "Inject", "J2ktIncompatible", "NonNull"}
    | {"Nonnull", "NotNull", "NullMarked", "Nullable", "Order", "Override", "ParameterizedTest"}
    | {"RepeatedTest", "RestController", "Retention", "RunWith", "SafeVarargs", "Service"}
    | {"SuppressWarnings", "Tag", "Target", "Test", "TestFactory", "Timeout", "Transactional"}
    | {"ValueSource", "VisibleForTesting", "interface"}
)
"""The annotations that no build makes code from."""


def given_on(text: str) -> set[str]:
    """The annotations in [text], lines of code, from which a build may make code, each with the
    name of what it marks."""
    return {
        f"@{mark} {first or second}"
        for mark, after in _ANNOTATION.findall(text)
        if mark.rpartition(".")[2] not in _MAKES_NOTHING
        for first, second in _MARKED.findall(after)[:1]
    }


def prefixes(path: str) -> frozenset[str]:
    """What can come before a name defined in the file at [path]: the folders it is in, as a
    package is mostly in folders of its name."""
    return tails(path.split("/")[:-1])


_PACKAGE = re.compile(r"^[ \t]*package[ \t]+([\w.]+)", re.MULTILINE)


def called(root: Path, path: str, source: bytes) -> frozenset[str]:
    """What else can come before a name of the file at [path]: the package that [source] says."""
    found = _PACKAGE.search(source.decode("utf-8", "replace"))
    return tails(found.group(1).split(".")) if found else frozenset()


# The atlas


def indexed(path: str) -> bool:
    return path.endswith(ENDINGS) or posixpath.basename(path) in BUILDS


def entry(path: str, source: bytes) -> dict:
    """What the file [path], whose bytes are [source], defines, imports and uses."""
    if not path.endswith(ENDINGS):
        return {}
    try:
        file = read(path, source)
    except LeftOut as why:
        return {"left out": str(why)}
    except Unreadable as error:
        return {"error": str(error)}
    return {
        "closed": sorted(file.closed),
        "defines": sorted([list(found) for found in file.defines], key=lambda item: item[2]),
        "imports": [list(found) for found in file.imports],
        "package": file.package,
        "paths": sorted([path, line] for path, line in file.paths.items()),
        "supers": file.supers,
        "tests": file.tests,
        "uses": sorted(file.uses),
    }


def link(entries: dict[str, dict], settings: Settings) -> tuple[dict[str, str], list[Edge]]:
    """The package of each file, and each name that a file takes from another."""
    linker = Linker(entries, ENDINGS)
    return linker.modules, linker.edges()


def given(entry: dict, name: str) -> list[str]:
    return [name]


def in_star(entry: dict, name: str) -> bool:
    return False


_TEST_FOLDER = re.compile(r"(?:java)?tests?|[a-z]\w*Test")
_TEST_FILE = re.compile(r"Test[A-Z]\w*\.java|\w*(?:Tests?|TestCase|IT)\.java")


def is_test(path: str) -> bool:
    folders, name = tells(path)
    return any(map(_TEST_FOLDER.fullmatch, folders)) or bool(_TEST_FILE.fullmatch(name))


def test_count(entry: dict) -> int:
    """How many methods are marked as a test, as ``@Test`` does, or are named as one in a class of
    tests: ``public void testAdds()``."""
    return entry.get("tests", 0)
