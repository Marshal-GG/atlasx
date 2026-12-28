"""What Go files define, import and use, and which file each name comes from.

A package is a folder: its files see each other's names without an import, and what imports it
takes its names after the package's own.
"""

from __future__ import annotations

import posixpath
import re
from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

from atlasx.javascript import _generated
from atlasx.reader import HOLDS_NAMES, Edge
from atlasx.scanner import (
    END,
    NAME,
    SIGN,
    TEXT,
    VALUE,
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

_RAW = re.compile(r"`[^`]*`")


def _raw(tokens: Tokens, at: int) -> int:
    """Read the text between back quotes at [at]."""
    found = _RAW.match(tokens.text, at)
    if found is None:
        raise tokens.unreadable(at, "a quote is never closed")
    tokens.add(TEXT, found.group(), at, found.end())
    return found.end()


_SYNTAX = syntax(
    names=r"(?!\d)\w+",
    signs=r":=|<-|\.\.\.|&&|\|\||\+\+|--|[-+*/%&|^=!<>]=|[^\w\s'\"`\\]",
    texts=r"\"(?:[^\"\\\n]|\\[^\n])*+\"|'(?:[^'\\\n]|\\[^\n][^'\n]*)'",
    quotes="`",
    text=_raw,
    values=r"0[xXbBoO][\w.]+(?:(?<=[pP])[-+]\w+)?|\.?\d[\w.]*(?:(?<=[eE])[-+]\d\w*)?",
    nested=False,
)

_KEYWORDS = frozenset(
    {"break", "case", "chan", "const", "continue", "default", "defer", "else", "fallthrough"}
    | {"for", "func", "go", "goto", "if", "import", "interface", "map", "package", "range"}
    | {"return", "select", "struct", "switch", "type", "var", "_"}
)
_HEADS = frozenset({"for", "if", "select", "switch"})
_ENDS_A_LINE = frozenset({")", "]", "}", "++", "--"})
_GOES_ON = _KEYWORDS - {"break", "continue", "fallthrough", "return", "_"}
_TESTED = re.compile(r"(?:Test(?!Main$)|Fuzz|Example)(?![a-z])\w*")


class _File(Reading):
    """What one Go file defines, imports and uses."""

    def __init__(self, tokens: Tokens, tested: bool = False, uses: bool = True) -> None:
        super().__init__(tokens)
        self.tested = tested
        self.package = ""
        self.imports: list[tuple[str, str, int]] = []
        """``(path, name here, line)``: no name when the code gives none."""
        self.tests = 0
        self.keys: set[tuple[str, str]] = set()
        """``(type, name)`` for each name before a colon in a value of that type: a field of a
        struct, or the key of a map."""
        self._blocks: dict[int, int] = {}
        """Where the names that the head of each block declares hold to, by its ``{``."""
        self._heads: dict[int, int] = {}
        """The block of each ``if``, ``for``, ``select`` and ``switch``."""
        self._cases: dict[int, tuple[int, int]] = {}
        """The colon of each ``case``, and where the next one starts."""
        self._held: dict[int, tuple[int, str] | None] = {}
        """What the value at each ``{`` is, as _type_of says it."""
        self._aside: set[int] = set()
        self._signatures: list[int] = []
        """The name of each method of an interface: what it takes has names and no body."""
        self._ends_at = self._find_ends()
        self._items()
        if not uses:
            return
        self._around_each = self.around()
        self._find_blocks()
        self._locals()
        self._reads()

    # Declarations

    def _ends(self, token: int) -> bool:
        """Whether a statement ends before [token], as one does at the end of most lines."""
        if self.kinds[token] == END or self.sign(token, ";"):
            return True
        if not self.tokens.fresh(token) or not token:
            return False
        before = token - 1
        if self.kinds[before] == NAME:
            return self.words[before] not in _GOES_ON
        return self.kinds[before] in (TEXT, VALUE) or self.sign(before, *_ENDS_A_LINE)

    def _find_ends(self) -> list[int]:
        """The end of the statement that each token is in.  Found from the last token back, so
        that a long statement is not read once for each token of it."""
        ends = [0] * (self.tokens.count + 1)
        for token in range(self.tokens.count - 1, -1, -1):
            after = self.tokens.after(token)
            if after in self.tokens.opening or self._ends(after):
                ends[token] = after
            else:
                ends[token] = ends[after]
        return ends

    def _over(self, token: int, end: int) -> int:
        """The end of the statement that [token] is in, or [end] if that comes first."""
        return end if token >= end else min(self._ends_at[token], end)

    def _items(self) -> None:
        token, end = 0, self.tokens.count
        while token < end:
            if self.sign(token, ";"):
                token += 1
                continue
            if self.kinds[token] != NAME:
                raise self.not_read(token)
            word, after = self.words[token], token + 1
            if word == "package":
                self.package = self.words[after]
                self._aside.add(after)
                token = after + 1
            elif word == "func":
                token = self._function(after, end)
            elif word in ("import", "type", "var", "const"):
                token = self._group(word, after, end)
            else:
                raise self.not_read(token)
            if token < end and not self._ends(token):
                raise self.not_read(token)

    def _group(self, word: str, token: int, end: int) -> int:
        """Read what a word declares at [token], or each in the brackets there."""
        read = {"import": self._import, "type": self._type}.get(word, self._values)
        if not self.sign(token, "("):
            return read(token, end, word)
        closes = self.tokens.closing[token]
        at = token + 1
        while at < closes:
            at = read(at, closes, word)
            at += self.sign(at, ";")
        return closes + 1

    def _name(self, token: int, kind: str, owner: str = "") -> str:
        if self.kinds[token] != NAME:
            raise self.not_read(token)
        self.declared.add(token)
        name = f"{owner}.{self.words[token]}" if owner else self.words[token]
        if self.words[token] != "_":
            self.define(name, kind, token)
        return name

    def _import(self, token: int, end: int, word: str) -> int:
        name = ""
        if self.kinds[token] == NAME or self.sign(token, "."):
            name = self.words[token]
            self._aside.add(token)
            token += 1
        if self.kinds[token] != TEXT:
            raise self.not_read(token)
        self.imports.append((self.words[token][1:-1], name, self.tokens.line_of(token)))
        return token + 1

    def _values(self, token: int, end: int, word: str) -> int:
        at = token
        while True:
            self._name(at, "constant" if word == "const" else "variable")
            if not self.sign(at + 1, ","):
                break
            at += 2
        return self._over(at, end)

    def _type(self, token: int, end: int, word: str) -> int:
        at = token + 1
        if self._takes_types(at):
            at = self.tokens.after(at)
        at += self.sign(at, "=")
        kind = self.words[at] if self.is_name(at, "struct", "interface") else "type"
        name = self._name(token, kind)
        if kind != "type" and self.sign(at + 1, "{"):
            self._members(at + 1, name, kind == "struct")
        return self._over(at, end)

    def _takes_types(self, token: int) -> bool:
        """Whether the bracket at [token] says which types a declaration takes, and is not the
        length of an array."""
        if not self.sign(token, "[") or self.kinds[token + 1] != NAME:
            return False
        after = token + 2
        if self.sign(after, "*", "("):
            # [T *int] takes a type; [n * 2] and [f(x)] do not.
            return self.sign(self.tokens.closing[token] - 1, ",") or self.is_name(
                after + 1, "interface", "struct"
            )
        return self.kinds[after] == NAME or self.sign(after, ",", "[", "~")

    def _members(self, opens: int, owner: str, fields: bool) -> None:
        """Read the fields of a struct, or the methods of an interface."""
        at, closes = opens + 1, self.tokens.closing[opens]
        while at < closes:
            if self.sign(at, ";"):
                at += 1
                continue
            start, stop = at, self._over(at, closes)
            if not fields:
                if self.kinds[at] == NAME and self.sign(at + 1, "("):
                    self._name(at, "method", owner)
                    self._signatures.append(at)
            elif self._embedded(at, stop):
                while self.sign(at, "*", "(") or self.sign(at + 1, "."):
                    at += 1 + self.sign(at + 1, ".")
                self.define(f"{owner}.{self.words[at]}", "field", at)
                self.declared.discard(at)
            else:
                while True:
                    self._name(at, "field", owner)
                    if not self.sign(at + 1, ","):
                        break
                    at += 2
            at = max(stop, start + 1)

    def _embedded(self, at: int, stop: int) -> bool:
        """Whether the field from [at] to [stop] is a type alone, which gives it its name."""
        if self.sign(at, "*", "("):
            return True
        if self.sign(at + 1, "."):
            return True
        after = at + 1
        if self.sign(after, "["):
            after = self.tokens.after(after)
        return after >= stop or self.kinds[after] == TEXT

    def _function(self, token: int, end: int) -> int:
        """Read the function whose receiver, or name, is at [token]."""
        owner = ""
        if self.sign(token, "("):
            closes = self.tokens.closing[token]
            at = closes - 1
            while self.sign(at, ",", ")"):
                at -= 1
            if self.sign(at, "]"):
                at = self.tokens.opening[at] - 1
            if self.kinds[at] != NAME:
                raise self.not_read(at)
            owner = self.words[at]
            token = closes + 1
        word = self.words[token]
        if not owner and word == "init":
            # A file may have any number of these, and nothing can call one.
            self.declared.add(token)
        else:
            self._name(token, "method" if owner else "function", owner)
        self.tests += self.tested and not owner and bool(_TESTED.fullmatch(word))
        at = token + 1
        if self.sign(at, "["):
            at = self.tokens.after(at)
        if not self.sign(at, "("):
            raise self.not_read(at)
        at = self._body(self.tokens.after(at), end)
        return self.tokens.after(at) if self.sign(at, "{") else at

    def _body(self, at: int, end: int) -> int:
        """The ``{`` of the function whose results start at [at], or the end of its line."""
        while at < end and not self.sign(at, "{", ")", ",", "]", "}") and not self._ends(at):
            if self.is_name(at, "struct", "interface") and self.sign(at + 1, "{"):
                at += 1
            at = self.tokens.after(at)
        return at

    # Names that a function declares for itself

    def _find_blocks(self) -> None:
        """Note each ``{`` that opens statements, and where the names in its head hold to."""
        for token in self._signatures:
            self._function_head(token - 1)
        for token in range(self.tokens.count):
            if self.is_name(token, "func"):
                self._function_head(token)
            elif self.is_name(token, "struct", "interface") and self.sign(token + 1, "{"):
                self._nameless(token + 1, self.words[token] == "struct")
        # From the last back, so that the block after each head, and each else, is known by then.
        opens = [0] * (self.tokens.count + 1)
        """The next block among the tokens around each token, or what stops it."""
        colon, cases = list(opens), list(opens)
        kinds, words, opening = self.kinds, self.words, self.tokens.opening
        # Most tokens are none of what is looked for, so that is asked first.
        for token in range(self.tokens.count - 1, -1, -1):
            word = words[token]
            after = self.tokens.after(token)
            opens[token], colon[token], cases[token] = opens[after], colon[after], cases[after]
            if token in opening:
                opens[token] = colon[token] = cases[token] = token
                continue
            if kinds[token] == SIGN:
                if word == "{" and self._is_block(token):
                    opens[token] = token
                elif word == ":":
                    colon[token] = token
                continue
            if kinds[token] != NAME or word not in _KEYWORDS:
                continue
            if word in ("case", "default"):
                cases[token] = token
            if word in _HEADS and not self.sign(token - 1, "."):
                found = opens[token + 1]
                if self.sign(found, "{"):
                    self._blocks[found] = self._after_else(found)
                    self._heads[token] = found
            elif self.is_name(token, "else") and self.sign(token + 1, "{"):
                self._blocks[token + 1] = self.tokens.closing[token + 1]
            elif self.is_name(token, "case"):
                self._cases[token] = colon[token], cases[after]

    def _is_block(self, opens: int) -> bool:
        """Whether the ``{`` at [opens], in the head of a statement, opens what the statement
        does, and not a value such as ``[]int{1}`` or a function."""
        at = opens - 1
        if self.sign(at, "}"):
            # struct{ a int }{1}, or []int{1} {
            return not self.is_name(self.tokens.opening[at] - 1, "struct", "interface")
        if opens in self._blocks or self.is_name(at, "struct", "interface"):
            return False
        if self.kinds[at] != NAME:
            return True
        if self.sign(at - 1, "."):
            at -= 2
        while self.sign(at - 1, "*"):
            at -= 1
        return not self.sign(at - 1, "]")

    def _nameless(self, opens: int, fields: bool) -> None:
        """Note the fields of a struct that has no name, or not one that others see: nothing is
        called so by itself."""
        at, closes = opens + 1, self.tokens.closing[opens]
        while at < closes:
            at += self.sign(at, ";")
            stop = max(self._over(at, closes), at + 1)
            if self.kinds[at] == NAME and at not in self.declared:
                if fields and not self._embedded(at, stop):
                    self.declared.add(at)
                    while self.sign(at + 1, ","):
                        at += 2
                        self.declared.add(at)
                elif not fields and self.sign(at + 1, "("):
                    self.declared.add(at)
                    self._function_head(at - 1)
            at = stop

    def _after_else(self, opens: int) -> int:
        """The end of the block at [opens], and of each ``else`` after it."""
        closes = self.tokens.closing[opens]
        if not self.is_name(closes + 1, "else"):
            return closes
        held = self._heads.get(closes + 2, closes + 2)
        return self._blocks.get(held, closes)

    def _function_head(self, token: int) -> None:
        """Note what the function at [token] takes and gives by name."""
        at = token + 1
        heads = []
        if self.sign(at, "(") and self.kinds[self.tokens.after(at)] == NAME:
            named = self.tokens.after(at)
            if named in self.declared:
                heads.append(at)
                at = named
        if self.kinds[at] == NAME:
            at += 1
        types = at if self._takes_types(at) else None
        if types is not None:
            at = self.tokens.after(at)
        if not self.sign(at, "("):
            return
        heads.append(at)
        at = self.tokens.after(at)
        if self.sign(at, "("):
            heads.append(at)
        opens = self._body(at, self.tokens.count)
        last = self.tokens.closing[opens] if self.sign(opens, "{") else opens
        if self.sign(opens, "{"):
            self._blocks[opens] = last
        if types is not None:
            self._declare_all(types, last)
        for head in heads:
            self._declare_all(head, last)

    def _declare(self, token: int, first: int, last: int) -> None:
        if token not in self.declared:
            self.declared.add(token)
            self.scopes.add(self.words[token], first, last)

    def _declare_all(self, opens: int, last: int) -> None:
        """Note the names in the bracket at [opens], as in ``(a, b int, c ...string)``, unless it
        holds types alone."""
        parts, at, closes = [], opens + 1, self.tokens.closing[opens]
        while at < closes:
            start = at
            while at < closes and not self.sign(at, ","):
                at = self.tokens.after(at)
            parts.append((start, at))
            at += 1
        single = [start for start, stop in parts if stop == start + 1]
        named = [start for start, stop in parts if self._is_named(start, stop)]
        for start in (*named, *(single if named else ())):
            if self.kinds[start] == NAME and self.words[start] not in _KEYWORDS:
                self._declare(start, opens, last)

    def _is_named(self, start: int, stop: int) -> bool:
        """Whether what is between is a name and its type: ``a []int``, and not ``List[int]``."""
        if self.kinds[start] != NAME or stop == start + 1 or self.sign(start + 1, "."):
            return False
        if self.words[start] in _KEYWORDS and self.words[start] != "_":
            return False
        return not (self.sign(start + 1, "[") and self.tokens.after(start + 1) == stop)

    def _locals(self) -> None:
        for token in range(self.tokens.count):
            if self.sign(token, ":="):
                self._assigned(token)
            elif self.is_name(token, "var", "const", "type") and self._around_each[token] in (
                self._blocks
            ):
                last = self.tokens.closing[self._around_each[token]]
                self._local(token, token + 1, last)

    def _assigned(self, token: int) -> None:
        """Note the names before the ``:=`` at [token], and how far they hold."""
        around = self._around_each[token]
        if around is None:
            return
        last = self.tokens.closing[around]
        first = token
        names = []
        while self.kinds[first - 1] == NAME:
            names.append(first - 1)
            first -= 2
            if not self.sign(first, ","):
                break
        # What the value reads by the same name is another's, so each holds after the statement.
        at = self._ends_at[token]
        if first in self._heads:
            # if found := look(); found > 1 { ... } else { ... }
            at = min(at, self._heads[first])
            last = self._blocks[self._heads[first]]
        elif first in self._cases:
            # case found := <-waiting:
            at, last = self._cases[first]
        for name in names:
            self._declare(name, at, last)

    def _local(self, token: int, at: int, last: int) -> None:
        """Note what the ``var``, ``const`` or ``type`` at [token], in a function, declares."""
        starts = [at]
        if self.sign(at, "("):
            starts, inner, closes = [], at + 1, self.tokens.closing[at]
            while inner < closes:
                starts.append(inner)
                inner = self._over(inner, closes)
                inner += self.sign(inner, ";")
        for start in starts:
            held, name = self._over(start, last), start
            while self.kinds[name] == NAME:
                self._declare(name, start if self.is_name(token, "type") else held, last)
                if not self.sign(name + 1, ","):
                    break
                name += 2

    # Uses

    def _reads(self) -> None:
        """Read every token: the names used, one of a package after the package's name."""
        for token in range(self.tokens.count):
            if self.kinds[token] != NAME or token in self._aside or token in self.declared:
                continue
            word = self.words[token]
            if self.sign(token - 1, ".") and not self.sign(token - 1, "..."):
                self.uses.add(f".{word}")
                continue
            if word in _KEYWORDS or self.is_name(token - 1, "goto", "break", "continue"):
                continue
            if self.sign(token + 1, ":") and self._is_key(token):
                continue
            if self.scopes.of(word, token) is not None:
                continue
            self.uses.add(word)
            if self.sign(token + 1, ".") and self.kinds[token + 2] == NAME:
                self.uses.add(f"{word}.{self.words[token + 2]}")

    def _is_key(self, token: int) -> bool:
        """Whether the name before a colon at [token] is a label, or stands in a value of a
        struct or of a type that this file does not tell; what it is there is noted."""
        around = self._around_each[token]
        if around is None or not self.sign(around, "{"):
            return False
        if around in self._blocks:
            return self.tokens.fresh(token) and not self.sign(token - 1, ",")
        held = self._type_of(around)
        if held is not None and held[0] > 0:
            return False
        self.uses.add(f".{self.words[token]}")
        if held is not None and not held[0] and held[1]:
            self.keys.add((held[1], self.words[token]))
        return True

    def _type_of(self, opens: int | None) -> tuple[int, str] | None:
        """Of the value at [opens], how many lists or maps deep its type is and the name of what
        those hold: ``(1, "Page")`` for ``[]Page{}``, and an empty name for a type without one.
        None when it cannot be told."""
        way = []
        while opens is not None and opens not in self._held:
            if not self.sign(opens, "{") or opens in self._blocks:
                self._held[opens] = None
            elif not self.sign(opens - 1, "{", ",", ":"):
                self._held[opens] = self._type_before(opens)
            else:
                # A value within a list may leave out its type, which the list says.
                way.append(opens)
                opens = self._around_each[opens]
        held = self._held.get(opens)
        for inner in reversed(way):
            held = (held[0] - 1, held[1]) if held is not None else None
            self._held[inner] = held
        return held

    def _type_before(self, opens: int) -> tuple[int, str]:
        """The type written before the value at [opens], as _type_of says it."""
        at = opens - 1
        named = ""
        if self.sign(at, "]") and self.kinds[self.tokens.opening[at] - 1] == NAME:
            at = self.tokens.opening[at] - 1
        if self.sign(at, "}"):
            at = self.tokens.opening[at] - 1
        elif self.kinds[at] == NAME:
            named = self.words[at]
            if self.sign(at - 1, ".") and self.kinds[at - 2] == NAME:
                at -= 2
                named = f"{self.words[at]}.{named}"
        deep = 0
        while self.sign(at - 1, "*", "]"):
            at -= 1
            if self.sign(at, "]"):
                at = self.tokens.opening[at]
                at -= self.is_name(at - 1, "map")
                deep += 1
        return deep, named


# The language

SECTION = "go"
LANGUAGES = {"Go": (".go",)}
ENDINGS = (".go",)
SEPARATOR = "/"
UNSEEN = (
    "In Go, a file that uses a method or a field without naming the type is not seen, nor is a "
    "type that serves as an interface it does not name."
)
UNIMPORTED = "without an import"
CAUTIOUS = True
SIGNS = (".", "#", "::")
TWICE = frozenset({"function", "interface", "struct", "type"})
FOLLOWED = True
_WORD = re.compile(r"\w+")
_NOT_BUILT = frozenset({"testdata", "vendor"})
"""The folders that the go command does not build as code of the repository."""


def _is_built(path: str) -> bool:
    return _NOT_BUILT.isdisjoint(path.split("/")[:-1])


def read(path: str, source: bytes, uses: bool = True) -> _File:
    """What the file [path], whose bytes are [source], holds, the names it [uses] too or not.
    Raises Unreadable or LeftOut."""
    if not _is_built(path):
        raise LeftOut("vendored")
    text = decoded(source)
    tokens = Tokens(text, _SYNTAX)
    if _generated(text[: tokens.starts[0]]):
        raise LeftOut("generated")
    try:
        return _File(tokens, path.endswith("_test.go"), uses)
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


GIVING = r"^//go:generate "
"""What a line holds that may define a name which no file has: a command that writes code."""
_GENERATE = re.compile(r"^//go:generate ([^\n]*)", re.MULTILINE)


def given_on(text: str) -> set[str]:
    """The commands in [text] that write code, each with the words it is given."""
    return {
        f"@generate {word}"
        for command in _GENERATE.findall(text)
        for word in _WORD.findall(command.partition(" ")[2])
        if len(word) > 2
    }


def prefixes(path: str) -> frozenset[str]:
    """What can come before a name defined in the file at [path]: the folders it is in, as a
    package is mostly called as its folder."""
    return tails(path.split("/")[:-1])


_PACKAGE = re.compile(r"^package[ \t]+(\w+)", re.MULTILINE)


def called(root: Path, path: str, source: bytes) -> frozenset[str]:
    """What else can come before a name of the file at [path]: the name that [source] says its
    package has, which may be another than its folder's."""
    found = _PACKAGE.search(source.decode("utf-8", "replace"))
    return frozenset({found.group(1).removesuffix("_test")}) if found else frozenset()


# The atlas: one file


def indexed(path: str) -> bool:
    return (path.endswith(ENDINGS) or posixpath.basename(path) == "go.mod") and _is_built(path)


_MODULE = re.compile(r"^\s*module\s+\"?([^\s\"]+)", re.MULTILINE)


def entry(path: str, source: bytes) -> dict:
    """What the file [path], whose bytes are [source], defines, imports and uses; of a
    ``go.mod``, the path of its module."""
    if not path.endswith(ENDINGS):
        module = _MODULE.search(source.decode("utf-8", "replace"))
        return {"module": module.group(1)} if module else {}
    try:
        file = read(path, source)
    except LeftOut as why:
        return {"left out": str(why)}
    except Unreadable as error:
        return {"error": str(error)}
    return {
        "defines": sorted([list(found) for found in file.defines], key=lambda item: item[2]),
        "imports": [list(found) for found in file.imports],
        "package": file.package,
        "keys": sorted(list(key) for key in file.keys),
        "tests": file.tests,
        "uses": sorted(file.uses),
    }


# The atlas: the files together


def link(entries: dict[str, dict], settings: Settings) -> tuple[dict[str, str], list[Edge]]:
    """The path by which the package of each file is imported, and each name that a file takes
    from another."""
    linker = _Linker(entries)
    return linker.modules, linker.edges()


class _Linker:
    """Which file each name comes from: a package is all the files of its folder."""

    def __init__(self, entries: dict[str, dict]) -> None:
        self.entries = {name: held for name, held in entries.items() if name.endswith(ENDINGS)}
        self.roots = {
            posixpath.dirname(name): held["module"]
            for name, held in entries.items()
            if "module" in held
        }
        self.modules: dict[str, str] = {}
        self.folders: dict[str, list[str]] = defaultdict(list)
        """The folders of each package, by the path that imports it: one, but where two modules
        have the same name, as examples may."""
        self.packages: dict[tuple[str, str], _Package] = defaultdict(_Package)
        """What each package gives, by its folder and the name it has there."""
        called: dict[str, Counter[str]] = defaultdict(Counter)
        for name, held in sorted(self.entries.items()):
            folder = posixpath.dirname(name)
            path = self._import_path(folder)
            self.modules[name] = path or folder or name.removesuffix(".go")
            if "package" not in held:
                continue
            self.packages[folder, held["package"]].add(name, held)
            if path and not name.endswith("_test.go"):
                called[folder][held["package"]] += 1
                if folder not in self.folders[path]:
                    self.folders[path].append(folder)
        self.names = {
            # A folder may also hold a program that writes some of the package's files.
            folder: max(names, key=lambda name: (name != "main", names[name], name))
            for folder, names in called.items()
        }
        """What the package in each folder calls itself."""

    def _root_of(self, folder: str) -> str | None:
        """The nearest folder above [folder], or it, that has a ``go.mod``."""
        while folder not in self.roots:
            if not folder:
                return None
            folder = posixpath.dirname(folder)
        return folder

    def _import_path(self, folder: str) -> str:
        """The path that imports the package in [folder], or nothing outside every module."""
        root = self._root_of(folder)
        if root is None:
            return ""
        inside = folder.removeprefix(root).strip("/")
        return f"{self.roots[root]}/{inside}" if inside else self.roots[root]

    def _folder_of(self, path: str, user: str) -> str | None:
        """The folder of the package that the file [user] imports as [path]."""
        folders = self.folders.get(path, ())
        if len(folders) > 1:
            root = self._root_of(posixpath.dirname(user))
            folders = [folder for folder in folders if self._root_of(folder) == root]
        return folders[0] if folders else None

    def edges(self) -> list[Edge]:
        edges: list[Edge] = []
        for name, held in sorted(self.entries.items()):
            if "package" in held:
                edges += self._edges_of(name, held)
        return edges

    def _edges_of(self, user: str, held: dict) -> Iterator[Edge]:
        uses = set(held["uses"])
        keys: dict[str, set[str]] = defaultdict(set)
        for name, key in held["keys"]:
            keys[name].add(key)
        own = self.packages[posixpath.dirname(user), held["package"]]
        plain = {name for name in uses if "." not in name}
        for name, found in keys.items():
            if own.holds_a_map(name):
                plain |= found
        for path, alias, line in held["imports"]:
            folder = self._folder_of(path, user)
            if folder is None:
                continue
            package = self.packages[folder, self.names[folder]]
            if alias == ".":
                for name, found in keys.items():
                    if name not in own.files and package.holds_a_map(name):
                        plain |= found
                names = {name for name in plain - set(own.files) if name[0].isupper()}
            else:
                before = f"{alias or self.names[folder]}."
                names = {name for name in package.files if before + name in uses}
                for name, found in keys.items():
                    if name.startswith(before) and package.holds_a_map(name.removeprefix(before)):
                        plain |= found
            yield from self._taken(user, package, names, uses, line, path)
        yield from self._taken(user, own, plain, uses, 0, "")

    def _taken(
        self,
        user: str,
        package: _Package,
        names: set[str],
        uses: set[str],
        line: int,
        written: str,
    ) -> Iterator[Edge]:
        """The edges from [user] to each file of [package] that defines one of [names], or a
        method of one that [user] calls."""
        reads: dict[str, set[str]] = defaultdict(set)
        folder = posixpath.dirname(user) if user.endswith("_test.go") else None
        for name in names:
            files = set(package.files.get(name, ()))
            for file, methods in package.methods.get(name, {}).items():
                if not methods.isdisjoint(uses):
                    files.add(file)
            for file in files:
                # What a test defines is seen by the tests of its own folder alone.
                seen = not file.endswith("_test.go") or posixpath.dirname(file) == folder
                if file != user and seen:
                    reads[file].add(name)
        for file, found in sorted(reads.items()):
            yield Edge(user, file, line, tuple(sorted(found)), written, None, ())


class _Package:
    """What the files of one folder define together."""

    def __init__(self) -> None:
        self.files: dict[str, list[str]] = defaultdict(list)
        """The files that define each name."""
        self.methods: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        """The methods of each type, with a dot before them, by the file that defines them."""
        self.kinds: dict[str, str] = {}

    def add(self, name: str, held: dict) -> None:
        for qualname, kind, _ in held["defines"]:
            owner, _, last = qualname.rpartition(".")
            if owner:
                self.methods[owner][name].add(f".{last}")
            else:
                self.files[last].append(name)
                self.kinds[last] = kind

    def holds_a_map(self, name: str) -> bool:
        """Whether [name] is a type whose values may have values for keys, as a map has."""
        return self.kinds.get(name) == "type"


def given(entry: dict, name: str) -> list[str]:
    return [name]


def in_star(entry: dict, name: str) -> bool:
    return False


def is_test(path: str) -> bool:
    return path.endswith("_test.go")


def test_count(entry: dict) -> int:
    """How many functions ``go test`` runs as a test: ``TestX``, ``FuzzX`` and ``ExampleX``."""
    return entry.get("tests", 0)
