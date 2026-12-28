"""What Rust files define, import and use, and which file each path reaches.

A file says which others are its modules, and a name is reached through them, from the crate's own
top or from another crate of the repository, so the files are read together as the compiler finds
them: from each crate's first file on.
"""

from __future__ import annotations

import posixpath
import re
import tomllib
from collections import defaultdict
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from atlasx.javascript import _generated
from atlasx.reader import HOLDS_NAMES, Edge
from atlasx.scanner import (
    END,
    NAME,
    TEXT,
    VALUE,
    LeftOut,
    Reading,
    Tokens,
    Unreadable,
    decoded,
    syntax,
)

if TYPE_CHECKING:
    from atlasx.atlas import Settings

_TEXTS = r"[bc]?\"(?:[^\"\\]|\\[\s\S])*+\"|b?'(?:[^'\\\n]|\\[^\n][^'\n]*)'"
_RAW = re.compile(r"[bc]?r(#*)\"")


def _raw(tokens: Tokens, at: int) -> int:
    """Read the text that starts at [at] and ends with as many ``#`` as it starts with."""
    opens = _RAW.match(tokens.text, at)
    end = tokens.text.find('"' + opens.group(1), opens.end())
    if end < 0:
        raise tokens.unreadable(at, "a quote is never closed")
    end += 1 + len(opens.group(1))
    tokens.add(TEXT, tokens.text[at:end], at, end)
    return end


_SYNTAX = syntax(
    names=r"(?:r\#)?(?!\d)\w+",
    signs=r"::|->|=>|\.\.[.=]?|&&|\|\||<=|==|!=|[-+*/%^&|]=|[^\w\s'\"\\`]",
    texts=_TEXTS,
    quotes=r"[bc]?r\#*\"",
    text=_raw,
    values=r"'(?:r\#)?(?!\d)\w+|\d\w*(?:\.\d\w*)?(?:(?<=[eE])[-+]\d\w*)?",
)

_KEYWORDS = frozenset(
    {"as", "async", "await", "break", "const", "continue", "crate", "dyn", "else", "enum"}
    | {"extern", "false", "fn", "for", "if", "impl", "in", "let", "loop", "match", "mod", "move"}
    | {"mut", "pub", "ref", "return", "self", "Self", "static", "struct", "super", "trait"}
    | {"true", "type", "unsafe", "use", "where", "while", "_"}
)
_NEVER_IN_A_TYPE = frozenset({";", "=>"})
_BEFORE_AN_ITEM = frozenset(
    {"async", "auto", "const", "default", "extern", "gen", "safe", "unsafe"}
)
_HOLDERS = frozenset({"enum", "fn", "impl", "struct", "trait", "type", "union"})
_KINDS = {"fn": "function", "const": "constant", "static": "static", "type": "type"}
_MEMBERS = {"fn": "method", "const": "constant", "static": "static", "type": "type"}
_TESTS = frozenset(
    {"test", "rstest", "test_case", "quickcheck", "wasm_bindgen_test", "googletest", "gtest"}
)
"""The last word of a mark that makes a function a test, as ``#[tokio::test]`` does."""
_SAY_NOTHING = frozenset({"cfg", "cfg_attr", "doc", "deprecated", "must_use", "expect", "allow"})
"""The marks whose texts name nothing in the code."""
_PATH_IN_TEXT = re.compile(r"\"((?:::)?(?:\w+::)*\w+)\"")
_BEFORE_A_CLOSURE = frozenset({"move", "return", "async", "static", "else", "in", "break"})


class _Import(NamedTuple):
    """One name that a ``use`` takes, or everything when the path ends with ``*``."""

    scope: str
    """The inline module it stands in, such as ``imp.unix``; empty at the top of the file."""
    path: list[str]
    alias: str
    line: int
    public: bool
    by_tests: bool


class _File(Reading):
    """What one Rust file defines, imports and uses."""

    def __init__(self, tokens: Tokens, uses: bool = True) -> None:
        super().__init__(tokens)
        self.modules: list[str] = []
        """The modules whose code stands in this file."""
        self.mods: list[tuple[str, str, int, str | None, bool]] = []
        """``(inline module, name, line, path, whether only tests have it)`` of each ``mod x;``."""
        self.imports: list[_Import] = []
        self.paths: dict[tuple[str, str, bool], int] = {}
        """The line where each path that code reads, such as ``money::refund``, stands first, by
        the inline module, the path and whether it stands in a test."""
        self.exported: list[str] = []
        """The macros that the whole crate gives."""
        self.tests = 0
        self.test_uses: set[str] = set()
        self._impls: list[tuple[list[str], str, int]] = []
        self._ranges: list[tuple[int, int, str]] = []
        self._aside: set[int] = set()
        """The tokens of each ``use`` and of what is left out of a mark: no uses of a name."""
        self._items(0, tokens.count, [], False)
        while self._impls:
            waiting, self._impls = self._impls, []
            for owner, name, opens in waiting:
                held = [*owner, name] if ".".join([*owner, name]) in self._seen else [name]
                self._items(opens + 1, tokens.closing[opens], held, True)
        if not uses:
            return
        self._around_each = self.around()
        self._firsts: dict[tuple[tuple[str, ...], str], dict[int, int]] = {}
        self._scope_of_each = [""] * tokens.count
        for first, last, scope in self._ranges:
            self._scope_of_each[first:last] = [scope] * (last - first)
        self._in_tests = [False] * tokens.count
        self._marks()
        self._elsewhere()
        self._locals()
        self._reads()

    def word(self, token: int) -> str:
        """The name at [token], without what lets it be a word of the language: ``r#type``."""
        return self.words[token].removeprefix("r#")

    # Declarations

    def _items(self, token: int, end: int, owner: list[str] | None, member: bool) -> None:
        """Read the declarations from [token] to [end], each a [member] of its [owner] or not.
        When the [owner] is None, nothing can name them."""
        while token < end:
            if self.sign(token, ";"):
                token += 1
                continue
            marks: list[int] = []
            while self.sign(token, "#"):
                opens = token + 2 if self.sign(token + 1, "!") else token + 1
                if not self.sign(opens, "["):
                    raise self.not_read(token)
                marks.append(opens)
                token = self.tokens.after(opens)
            if token < end:
                token = self._item(token, owner, member, marks)

    def _name(self, owner: list[str] | None, token: int, kind: str, mark: str = "") -> list[str]:
        """Note what is declared at [token]; its name with its owner's."""
        if self.kinds[token] != NAME:
            raise self.not_read(token)
        self.declared.add(token)
        name = [*(owner or ()), self.word(token) + mark]
        if owner is not None and self.words[token] != "_":
            self.define(".".join(name), kind, token)
        return name

    def _item(self, token: int, owner: list[str] | None, member: bool, marks: list[int]) -> int:
        """Read the declaration at [token]; the token after it."""
        if self.is_name(token, "pub"):
            token += 1
            if self.sign(token, "(") and self.is_name(token + 1, "crate", "self", "super", "in"):
                token = self.tokens.after(token)
        while self.is_name(token, *_BEFORE_AN_ITEM):
            word = self.words[token]
            after = token + 1
            if word == "extern":
                after += self.kinds[after] == TEXT
                if self.sign(after, "{"):
                    self._items(after + 1, self.tokens.closing[after], owner, member)
                    return self.tokens.after(after)
                if self.is_name(after, "crate"):
                    return self._until(after, ";") + 1
            if self.kinds[after] != NAME or self.sign(after + 1, "!", "::"):
                break
            if word == "const" and not self.is_name(after, "fn", "impl", "trait", *_BEFORE_AN_ITEM):
                break
            token = after
        word = self.words[token] if self.kinds[token] == NAME else ""
        after = token + 1
        if word == "impl":
            return self._impl(after, owner)
        if self.kinds[after] == NAME:
            if word in _KINDS:
                return self._value(token, owner, member, marks)
            if word in ("struct", "union", "enum"):
                return self._type(token, owner)
            if word == "trait":
                name = self._name(owner, after, "trait")
                opens = self._head(after + 1)
                if self.sign(opens, "{"):
                    held = name if owner is not None else None
                    self._items(opens + 1, self.tokens.closing[opens], held, True)
                return self.tokens.after(opens)
            if word == "mod":
                if self.sign(after + 1, ";"):
                    self.declared.add(after)
                    return after + 2
                opens = after + 1
                if not self.sign(opens, "{"):
                    raise self.not_read(opens)
                name = self._name(owner, after, "module")
                ends = self.tokens.closing[opens]
                if owner is not None:
                    self.modules.append(".".join(name))
                    self._ranges.append((opens, ends, ".".join(name)))
                self._items(opens + 1, ends, name if owner is not None else None, False)
                return ends + 1
            if word == "use":
                return self._until(after, ";") + 1
            if word == "macro":
                self._name(owner, after, "macro", "!")
                opens = after + 1
                if self.sign(opens, "("):
                    opens = self.tokens.after(opens)
                if not self.sign(opens, "{"):
                    raise self.not_read(opens)
                return self.tokens.after(opens)
        elif word == "use":
            return self._until(after, ";") + 1
        return self._macro(token, owner, member, marks)

    def _macro(self, token: int, owner: list[str] | None, member: bool, marks: list[int]) -> int:
        """Read a macro, declared or called, at [token]; the token after it."""
        called = token
        while self.sign(token, "::") or (self.kinds[token] == NAME and self.sign(token + 1, "::")):
            token += 1
        if self.kinds[token] != NAME or not self.sign(token + 1, "!"):
            raise self.not_read(called)
        opens = token + 2
        if self.kinds[opens] == NAME:
            if self.is_name(token, "macro_rules"):
                self._name(owner, opens, "macro", "!")
                if any(self.is_name(mark + 1, "macro_export") for mark in marks):
                    self.exported.append(self.word(opens) + "!")
            opens += 1
        if not self.sign(opens, "(", "[", "{"):
            raise self.not_read(opens)
        if self.sign(opens, "{"):
            self._held_by_a_macro(opens, owner, member)
        return self.tokens.after(opens)

    def _held_by_a_macro(self, opens: int, owner: list[str] | None, member: bool) -> None:
        """Read what a macro is given when it is declarations, as ``cfg_unix! { fn open() {} }``
        is.  What it is not is a language of the macro's own, and says nothing."""
        lists = (self.defines, self.modules, self.exported, self._impls, self._ranges)
        sizes = [len(held) for held in lists]
        seen, declared = set(self._seen), set(self.declared)
        try:
            token, ends = opens + 1, self.tokens.closing[opens]
            while self.is_name(token, "if") and self.sign(token + 1, "#"):
                # cfg_if! { if #[cfg(unix)] { ... } else if #[cfg(windows)] { ... } else { ... } }
                token = self.tokens.after(token + 2)
                while self.sign(token, "{"):
                    self._items(token + 1, self.tokens.closing[token], owner, member)
                    token = self.tokens.after(token)
                    token += self.is_name(token, "else")
            self._items(token, ends, owner, member)
        except Unreadable:
            for held, size in zip(lists, sizes, strict=True):
                del held[size:]
            self._seen, self.declared = seen, declared

    def _until(self, token: int, sign: str) -> int:
        """The next [sign] from [token] on, all that a bracket encloses stepped over."""
        while not self.sign(token, sign):
            if self.kinds[token] == END or token in self.tokens.opening:
                raise self.not_read(token)
            token = self.tokens.after(token)
        return token

    def _head(self, token: int) -> int:
        """The ``{`` or ``;`` that ends the head of a declaration."""
        while not self.sign(token, "{", ";"):
            if self.kinds[token] == END or token in self.tokens.opening:
                raise self.not_read(token)
            closed = self.angles(token, _NEVER_IN_A_TYPE) if self.sign(token, "<") else None
            token = closed or self.tokens.after(token)
        return token

    def _value(self, token: int, owner: list[str] | None, member: bool, marks: list[int]) -> int:
        """Read the function, constant, static or type at [token]."""
        word, name = self.words[token], token + 1
        if word == "static" and self.is_name(name, "mut", "ref") and self.kinds[name + 1] == NAME:
            name += 1
        kind = (_MEMBERS if member else _KINDS)[word]
        mark = ""
        for opens in marks if word == "fn" else ():
            if self.is_name(opens + 1, "proc_macro"):
                kind, mark = "macro", "!"
            elif self.is_name(opens + 1, "proc_macro_attribute"):
                kind = "macro"
            elif self.is_name(opens + 1, "proc_macro_derive") and self.sign(opens + 2, "("):
                self._name(owner, opens + 3, "macro")
        self._name(owner, name, kind, mark)
        if word == "fn":
            return self.tokens.after(self._head(name + 1))
        return self._until(name + 1, ";") + 1

    def _type(self, token: int, owner: list[str] | None) -> int:
        """Read the struct, union or enum at [token], with its fields or variants."""
        word = self.words[token]
        name = self._name(owner, token + 1, word)
        held = name if owner is not None else None
        opens = self._head(token + 2)
        if self.sign(opens, ";"):
            return opens + 1
        ends = self.tokens.closing[opens]
        if word != "enum":
            self._fields(opens, held)
            return ends + 1
        at = opens + 1
        while at < ends:
            at = self._after_marks(at)
            if at >= ends:
                break
            if self.is_name(at, "pub"):
                at += 1
            variant = self._name(held, at, "variant")
            if self.sign(at + 1, "{"):
                self._fields(at + 1, variant if held is not None else None)
            at = self._after_comma(at + 1, ends)
        return ends + 1

    def _after_marks(self, token: int) -> int:
        while self.sign(token, "#") and self.sign(token + 1, "["):
            token = self.tokens.after(token + 1)
        return token

    def _after_comma(self, token: int, end: int) -> int:
        """The token after the next comma before [end], or [end]."""
        while token < end and not self.sign(token, ","):
            closed = self.angles(token, _NEVER_IN_A_TYPE) if self.sign(token, "<") else None
            token = closed or self.tokens.after(token)
        return min(token + 1, end)

    def _fields(self, opens: int, owner: list[str] | None) -> None:
        at, ends = opens + 1, self.tokens.closing[opens]
        while at < ends:
            at = self._after_marks(at)
            if at >= ends:
                break
            if self.is_name(at, "pub"):
                at += 1
                if self.sign(at, "("):
                    at = self.tokens.after(at)
            if not self.sign(at + 1, ":"):
                raise self.not_read(at)
            self._name(owner, at, "field")
            at = self._after_comma(at + 1, ends)

    def _impl(self, token: int, owner: list[str] | None) -> int:
        """Read what is implemented, from after ``impl``."""
        generic: set[str] = set()
        if self.sign(token, "<"):
            closed = self.angles(token, _NEVER_IN_A_TYPE)
            if closed is None:
                raise self.not_read(token)
            if not self.sign(closed, "::"):
                generic = {self.word(at) for at in self._parameters(token)}
                token = closed
        opens = self._head(token)
        if not self.sign(opens, "{"):
            raise self.not_read(opens)
        at = start = token
        while at < opens and not self.is_name(at, "where"):
            if self.is_name(at, "for") and not self.sign(at + 1, "<"):
                start = at + 1
            closed = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
            at = closed or self.tokens.after(at)
        name = self._type_named(start, generic)
        if owner is None or name is None:
            self._items(opens + 1, self.tokens.closing[opens], None, True)
        else:
            self._impls.append((owner, name, opens))
        return self.tokens.after(opens)

    def _type_named(self, token: int, generic: set[str]) -> str | None:
        """The name of the type at [token], if it has one that a doc would write."""
        while self.sign(token, "&", "&&", "*") or self.is_name(token, "mut", "dyn", "const"):
            token += 1
            if self.is_name(token, "for") and self.sign(token + 1, "<"):
                token = self.angles(token + 1, _NEVER_IN_A_TYPE) or token
            token += self.kinds[token] == VALUE
        token += self.sign(token, "::")
        plain = True
        while self.kinds[token] == NAME and self.sign(token + 1, "::"):
            token, plain = token + 2, False
        word = self.word(token)
        if self.kinds[token] != NAME or word in _KEYWORDS or self.sign(token + 1, "!", "("):
            return None
        return None if plain and word in generic else word

    def _parameters(self, opens: int) -> Iterator[int]:
        """The names that the ``<`` at [opens] declares: types and constants."""
        closed = self.angles(opens, _NEVER_IN_A_TYPE)
        at = opens + 1
        while closed is not None and at < closed - 1:
            at = self._after_marks(at)
            at += self.is_name(at, "const")
            if self.kinds[at] == NAME:
                yield at
            at = self._after_comma(at, closed - 1)

    # What stands anywhere: marks, modules in files of their own, imports

    def _marks(self) -> None:
        """Note which code is there for the tests alone, and count the tests."""
        for token in range(self.tokens.count):
            if not self.sign(token, "#"):
                continue
            inner = self.sign(token + 1, "!")
            opens = token + 1 + inner
            if not self.sign(opens, "["):
                continue
            ends = self.tokens.closing[opens]
            last = opens + 1
            while self.sign(last + 1, "::"):
                last += 2
            words = range(opens + 1, ends)
            if self.is_name(last, *_TESTS):
                self.tests += 1
            elif not (
                self.is_name(last, "cfg")
                and any(
                    self.is_name(at, "test") and not self.is_name(at - 2, "not") for at in words
                )
            ):
                continue
            if inner:
                around = self._around_each[token]
                first = 0 if around is None else around
                stop = self.tokens.count if around is None else self.tokens.closing[around]
            else:
                first, stop = token, self._end_of_item(ends + 1)
            self._in_tests[first:stop] = [True] * (stop - first)

    def _end_of_item(self, token: int) -> int:
        """The end of the declaration or statement at [token], which a mark stands before."""
        token = self._after_marks(token)
        while token < self.tokens.count and token not in self.tokens.opening:
            if self.sign(token, ";", ","):
                return token
            if self.sign(token, "{"):
                return self.tokens.closing[token]
            token = self.tokens.after(token)
        return min(token, self.tokens.count)

    def _elsewhere(self) -> None:
        """Note each ``mod x;`` and each ``use``, those in a function or a macro too."""
        for token in range(self.tokens.count):
            if self.kinds[token] != NAME or token in self.declared:
                continue
            word = self.words[token]
            if self.sign(token - 1, ".", "$", "::"):
                continue
            if word == "mod" and self.kinds[token + 1] == NAME and self.sign(token + 2, ";"):
                self.declared.add(token + 1)
                scope = self._scope_of_each[token]
                line = self.tokens.line_of(token)
                path = self._path_marked(token)
                name = self.word(token + 1)
                self.mods.append((scope, name, line, path, self._in_tests[token]))
            elif word == "use":
                self._use(token)
            elif word == "extern" and self.is_name(token + 1, "crate"):
                self._extern_crate(token)

    def _path_marked(self, token: int) -> str | None:
        """What ``#[path = "..."]`` before the ``mod`` at [token] says."""
        token -= 1
        while token >= 0 and not self.sign(token, ";", "{", "}"):
            if self.sign(token, "]") and self.is_name(self.tokens.opening[token] + 1, "path"):
                return self.words[token - 1].strip('"') if self.kinds[token - 1] == TEXT else None
            token = self.tokens.opening.get(token, token) - 1
        return None

    def _public(self, token: int) -> bool:
        before = token - 1
        if self.sign(before, ")"):
            before = self.tokens.opening[before] - 1
        return self.is_name(before, "pub")

    def _extern_crate(self, token: int) -> None:
        name = token + 2
        path = ["crate"] if self.is_name(name, "self") else ["", self.word(name)]
        alias = self.word(name + 2) if self.is_name(name + 1, "as") else self.word(name)
        self._aside.update(range(token, name + 3 if self.is_name(name + 1, "as") else name + 1))
        self._took(token, path, alias, self._public(token))

    def _took(self, token: int, path: list[str], alias: str, public: bool) -> None:
        scope = self._scope_of_each[token]
        line = self.tokens.line_of(token)
        if alias != "*":
            self._read(token, f".{path[-1]}")
        self.imports.append(_Import(scope, path, alias, line, public, self._in_tests[token]))

    def _use(self, token: int) -> None:
        """Read the ``use`` at [token].  In a macro it may be of what the macro is given: then it
        says nothing."""
        public = self._public(token)
        found: list[tuple[int, list[str], str]] = []
        waiting: list[tuple[int, list[str]]] = [(token + 1, [])]
        end = token
        while waiting:
            at, path = waiting.pop()
            path = list(path)
            if self.sign(at, "::"):
                path = path or [""]
                at += 1
            while self.kinds[at] == NAME and self.sign(at + 1, "::"):
                path.append(self.word(at))
                at += 2
            if self.sign(at, "{"):
                part, closes = at + 1, self.tokens.closing[at]
                while part < closes:
                    waiting.append((part, path))
                    while part < closes and not self.sign(part, ","):
                        part = self.tokens.after(part)
                    part += 1
                at = closes + 1
            elif self.sign(at, "*"):
                found.append((at, [*path, "*"], "*"))
                at += 1
            elif self.kinds[at] == NAME:
                name = self.word(at)
                if name != "self" or not path:
                    path.append(name)
                alias = self.word(at + 2) if self.is_name(at + 1, "as") else path[-1]
                found.append((at, path, alias))
                at += 3 if self.is_name(at + 1, "as") else 1
            if not self.sign(at, ";", ",", "}"):
                return
            end = max(end, at)
        self._aside.update(range(token, end))
        for at, path, alias in sorted(found):
            self._took(at, path, alias, public)

    # Names that a function declares for itself

    def _locals(self) -> None:
        for token in range(self.tokens.count):
            if self.sign(token, "|"):
                self._closure(token)
            if self.kinds[token] != NAME or self.sign(token - 1, ".", "::"):
                continue
            word = self.words[token]
            if word == "let":
                self._let(token)
            elif word == "for" and not self.sign(token + 1, "<"):
                at = self._first(token + 1, "{", ";", name="in")
                if self.is_name(at, "in"):
                    self._bind(token + 1, at, at, self._end_around(token))
            elif word == "match":
                self._match(token)
            elif word in _HOLDERS:
                self._takes(token)

    def _first(self, at: int, *signs: str, name: str = "") -> int:
        """The first of [signs], or [name], from [at] on, or where the bracket around it closes."""
        found = self._firsts.setdefault((signs, name), {})
        run = []
        while at not in found:
            run.append(at)
            if (
                self.kinds[at] == END
                or at in self.tokens.opening
                or self.sign(at, *signs)
                or self.is_name(at, name)
            ):
                found[at] = at
                break
            at = self.tokens.after(at)
        # What was passed on the way has the same answer: a long row is read once.
        found.update(dict.fromkeys(run, found[at]))
        return found[at]

    def _end_around(self, token: int) -> int:
        """Where the bracket that [token] is in closes."""
        around = self._around_each[token]
        return self.tokens.count if around is None else self.tokens.closing[around]

    def _bind(self, start: int, stop: int, first: int, last: int) -> None:
        """Note the names that the pattern from [start] to [stop] declares, which hold from
        [first] to [last]."""
        for token in range(start, stop):
            if self.kinds[token] != NAME or token in self.declared:
                continue
            word = self.word(token)
            if word in _KEYWORDS or not (word[0].islower() or word[0] == "_"):
                continue
            if self.sign(token + 1, "(", "::", "{", "!", ":", ".") or self.sign(token - 1, "::"):
                continue
            self.scopes.add(word, first, last)
            if self.sign(token - 1, "{", ",") and self.sign(token + 1, ",", "}"):
                # Ledger { total } takes the field of that name.
                self._read(token, f".{word}")
            self.declared.add(token)

    def _let(self, token: int) -> None:
        stop = self._first(token + 1, "=", ";", ":")
        if not self.sign(stop, "=", ";", ":"):
            return
        at = self._first(stop, ";", "{")
        self._bind(token + 1, stop, at, self._end_around(token))

    def _match(self, token: int) -> None:
        at = token + 1
        while not self.sign(at, "{"):
            if self.kinds[at] == END or at in self.tokens.opening or self.sign(at, ";"):
                return
            at = self.tokens.after(at)
        ends = self.tokens.closing[at]
        at += 1
        while at < ends:
            start = at
            stop = None
            while at < ends and not self.sign(at, "=>"):
                if stop is None and self.is_name(at, "if"):
                    stop = at
                at = self.tokens.after(at)
            body = at + 1
            at = body
            if self.sign(body, "{"):
                at = self.tokens.after(body)
                at += self.sign(at, ",")
            else:
                while at < ends and not self.sign(at, ","):
                    at = self.tokens.after(at)
                at += 1
            self._bind(start, body - 1 if stop is None else stop, start, min(at, ends))

    def _closure(self, token: int) -> None:
        """Note what the closure that starts at [token], if one does, takes."""
        before = token - 1
        if self.kinds[before] in (VALUE, TEXT) or self.sign(before, ")", "]", "?", "|"):
            return
        if self.kinds[before] == NAME and self.words[before] not in _BEFORE_A_CLOSURE:
            return
        start = token + 1
        at = self._first(start, "|", ";", "=>")
        if self.sign(at, "|"):
            self._arguments(start, at, self._first(at + 1, ",", ";"))

    def _arguments(self, start: int, stop: int, last: int) -> None:
        """Note what is taken between [start] and [stop]: patterns, each with its type or not."""
        while start < stop:
            at = colon = start
            while at < stop and not self.sign(at, ","):
                if colon == start and self.sign(at, ":"):
                    colon = at
                closed = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
                at = closed or self.tokens.after(at)
            pattern = min(at, stop) if colon == start else colon
            for name in range(start, pattern):
                # The whole of what is taken may be one name before its colon.
                if self.kinds[name] == NAME and name + 1 == pattern and self._lower(name):
                    self.scopes.add(self.word(name), start, last)
                    self.declared.add(name)
            self._bind(start, pattern, start, last)
            start = at + 1

    def _lower(self, token: int) -> bool:
        word = self.word(token)
        return word not in _KEYWORDS and (word[0].islower() or word[0] == "_")

    def _takes(self, token: int) -> None:
        """Note the types that the declaration at [token] takes, and what a function does."""
        named = self.words[token] != "impl"
        at = token + 1 + named
        if named and self.kinds[token + 1] != NAME:
            return
        if self.sign(at, "<"):
            closed = self.angles(at, _NEVER_IN_A_TYPE)
            if closed is None:
                return
            last = self._end_of_item(closed)
            for name in self._parameters(at):
                self.scopes.add(self.word(name), token, last)
                self.declared.add(name)
            at = closed
        if self.words[token] == "fn" and self.sign(at, "("):
            self._arguments(at + 1, self.tokens.closing[at], self._end_of_item(at))

    # Uses

    def _read(self, token: int, name: str) -> None:
        (self.test_uses if self._in_tests[token] else self.uses).add(name)

    def _reads(self) -> None:
        """Read every token: the names used, and the paths that lead to one."""
        self._texts_of_marks()
        for token in range(self.tokens.count):
            if self.kinds[token] != NAME or token in self._aside:
                continue
            word = self.word(token)
            if (self.sign(token + 1, "::") and not self.sign(token - 1, "::")) or (
                self.sign(token - 1, "::")
                and not (self.kinds[token - 2] == NAME or self.sign(token - 2, ">"))
            ):
                self._path(token)
            if token in self.declared or self.words[token] in _KEYWORDS:
                continue
            if self.sign(token - 1, ".", "::"):
                self._read(token, f".{word}")
                if self.is_name(token - 2, "self", "super", "crate") and not self.sign(
                    token - 1, "."
                ):
                    self._read(token, word)
                if self.sign(token + 1, "!") and self.sign(token - 1, "::"):
                    self._read(token, f"{word}!")
                continue
            if self.sign(token - 1, "$"):
                continue
            key = self.sign(token - 1, "{", ",")
            if key and self.sign(token + 1, ":", ",", "}"):
                self._read(token, f".{word}")
                if self.sign(token + 1, ":"):
                    continue
            if self.scopes.of(word, token) is not None:
                continue
            if self.sign(token + 1, "!") and self.sign(token + 2, "(", "[", "{"):
                self._read(token, f"{word}!")
                self._note(token, f"{word}!")
                continue
            self._read(token, word)

    def _note(self, token: int, path: str) -> None:
        key = (self._scope_of_each[token], path, self._in_tests[token])
        self.paths.setdefault(key, self.tokens.line_of(token))

    def _path(self, token: int) -> None:
        """Note the path that starts at [token]."""
        parts = [""] if self.sign(token - 1, "::") else []
        at = token
        while True:
            parts.append(self.word(at))
            if not self.sign(at + 1, "::") or self.kinds[at + 2] != NAME:
                break
            at += 2
        if self.sign(at + 1, "!") and self.sign(at + 2, "(", "[", "{"):
            parts[-1] += "!"
        if len(parts) > 1 and self.scopes.of(parts[0], token) is None:
            self._note(token, "::".join(parts))

    def _texts_of_marks(self) -> None:
        """Read what a mark names in a text, as ``#[serde(default = "no_limit")]`` does, and leave
        out the words that are the mark's own."""
        for token in range(self.tokens.count):
            opens = token + 2 if self.sign(token + 1, "!") else token + 1
            if not self.sign(token, "#") or not self.sign(opens, "["):
                continue
            ends = self.tokens.closing[opens]
            silent = self.is_name(opens + 1, *_SAY_NOTHING)
            derives = self.is_name(opens + 1, "derive")
            at = opens + 1
            while self.sign(at + 1, "::"):
                at += 2
            for inner in range(at + 1, ends):
                if self.kinds[inner] == TEXT and not silent:
                    path = _PATH_IN_TEXT.fullmatch(self.words[inner])
                    if path is None or self.is_name(inner - 2, "feature", "rename", "name"):
                        continue
                    parts = path.group(1).split("::")
                    if len(parts) > 1:
                        self._note(inner, path.group(1))
                        self._read(inner, f".{parts[-1]}")
                    else:
                        self._read(inner, parts[0])
                elif (
                    self.kinds[inner] == NAME
                    and not derives
                    and self._lower(inner)
                    and not self.sign(inner + 1, "::")
                    and not self.sign(inner - 1, "::", ".")
                ):
                    self._aside.add(inner)


# The language

SECTION = "rust"
LANGUAGES = {"Rust": (".rs",)}
ENDINGS = (".rs",)
SEPARATOR = "::"
UNSEEN = (
    "In Rust, a file that uses a method or a field without naming the type is not seen, nor is "
    "what a macro makes."
)
UNIMPORTED = "without an import"
CAUTIOUS = True
SIGNS = ("::", ".", "#")
TWICE = frozenset({"enum", "function", "macro", "struct", "trait", "type", "union"})
FOLLOWED = True
_WORD = re.compile(r"\w+")
_ABOUT_THE_MODULE = re.compile(r"^\s*//![^\n]*|/\*!(?:[^*]|\*(?!/))*+\*/", re.MULTILINE)
"""The comments that say what a module does, which may well be to generate something."""


def read(path: str, source: bytes, uses: bool = True) -> _File:
    """What the file [path], whose bytes are [source], holds, the names it [uses] too or not.
    Raises Unreadable or LeftOut."""
    text = decoded(source)
    tokens = Tokens(text, _SYNTAX)
    if _generated(_ABOUT_THE_MODULE.sub("", text[: tokens.starts[0]])):
        raise LeftOut("generated")
    try:
        return _File(tokens, uses)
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


GIVING = (
    r"^[[:space:]]*(pub.* use .*\*|pub use .*\*|#\[|include!"
    r"|([[:alnum:]_]+::)*[[:alnum:]_]+![[:space:]]*[[:alnum:]_]*[[:space:]]*[({[])"
)
"""What a line holds that may define a name which no file has: all of another crate given on, a
mark, or a macro."""
_GIVEN_ON = re.compile(
    r"^\s*pub(?:\([^)]*\))?\s+use\s+(?!(?:crate|self|super)\b)([\w:]+)::\*", re.MULTILINE
)
_INCLUDED = re.compile(r"^\s*(include!\s*\([^\n]*)", re.MULTILINE)
_MARK = re.compile(r"^\s*#\[([\w:]+)([^\n]*(?:\n(?!--)[^\n]*){0,3})", re.MULTILINE)
_CALL = re.compile(r"^ {0,4}(?:\w+::)*(\w+)!\s*[({\[]([^\n]*(?:\n(?!--)[^\n]*){0,3})", re.MULTILINE)
_MARKED = re.compile(r"\b(?:enum|fn|mod|static|struct|trait|type|union)\s+(?:r#)?(\w+)")
_DERIVED = re.compile(r"\w+(?=\s*[,)])")
_MAKES_NOTHING = frozenset(
    {"allow", "automatically_derived", "bench", "cfg", "cfg_attr", "cold", "deny", "deprecated"}
    | {"doc", "expect", "export_name", "forbid", "global_allocator", "ignore", "inline", "link"}
    | {"link_name", "link_section", "macro_export", "macro_use", "must_use", "no_mangle"}
    | {"non_exhaustive", "panic_handler", "path", "proc_macro", "proc_macro_attribute"}
    | {"proc_macro_derive", "repr", "rustfmt::skip", "should_panic", "target_feature", "test"}
    | {"track_caller", "used", "warn", "serde", "default", "tokio::test", "tokio::main"}
    | {"unsafe", "clippy::msrv", "diagnostic::on_unimplemented", "feature", "rstest"}
)
"""The marks from which nothing makes code that other code can name."""
_DERIVES_NOTHING = frozenset(
    {"Clone", "Copy", "Debug", "Default", "Eq", "Hash", "Ord", "PartialEq", "PartialOrd"}
    | {"Deserialize", "Serialize"}
)
_CALLS_NOTHING = frozenset(
    {
        "assert",
        "assert_eq",
        "assert_ne",
        "compile_error",
        "dbg",
        "debug",
        "debug_assert",
        "eprintln",
    }
    | {"error", "format", "info", "macro_rules", "panic", "println", "todo", "trace"}
    | {"unimplemented", "unreachable", "vec", "warn", "write", "writeln"}
)


def given_on(text: str) -> set[str]:
    """The crates that [text], lines of code, gives on the whole of, and the marks and macros in it
    that may make code, each with the names it is given."""
    made: set[str] = set(_GIVEN_ON.findall(text))
    made.update("".join(found.split()) for found in _INCLUDED.findall(text))
    for mark, after in _MARK.findall(text):
        if mark == "derive":
            derived = after.partition("]")[0]
            if _DERIVES_NOTHING.issuperset(_DERIVED.findall(derived)):
                continue
        elif mark in _MAKES_NOTHING:
            continue
        made.update(f"@{mark} {name}" for name in _MARKED.findall(after)[:1])
    for macro, after in _CALL.findall(text):
        if macro not in _CALLS_NOTHING:
            words = (word for word in _WORD.findall(after) if len(word) > 2)
            made.update(f"@{macro}! {word}" for word in words if word not in _KEYWORDS)
    return made


_ENTRY = frozenset({"lib", "main", "mod"})
"""The files that are called as the folder they are in."""


@lru_cache(maxsize=4096)
def _parts_of_path(path: str) -> tuple[str, ...]:
    *folders, name = path.removesuffix(".rs").split("/")
    parts = [part.replace("-", "_") for part in folders if part != "src"]
    return tuple(parts if name in _ENTRY else [*parts, name.replace("-", "_")])


def _runs(parts: tuple[str, ...]) -> set[str]:
    """Every run of [parts], with dots."""
    return {
        ".".join(parts[start:end])
        for start in range(len(parts))
        for end in range(start + 1, len(parts) + 1)
    }


@lru_cache(maxsize=4096)
def prefixes(path: str) -> frozenset[str]:
    """What can come before a name defined in the file at [path]: any run of the folders it is in
    and its own name, as a name is often given on by a module above, and ``crate`` before one."""
    runs = _runs(_parts_of_path(path))
    return frozenset(runs | {"crate"} | {f"crate.{run}" for run in runs})


def called(root: Path, path: str, source: bytes) -> frozenset[str]:
    """What else can come before a name of the file at [path] under [root]: the name that its
    ``Cargo.toml`` gives the crate, and the modules in it."""
    folder = posixpath.dirname(path)
    while not (root / folder / "Cargo.toml").is_file():
        if not folder:
            return frozenset()
        folder = posixpath.dirname(folder)
    try:
        crate = _crate((root / folder / "Cargo.toml").read_bytes()).get("crate")
    except OSError:
        crate = None
    if crate is None:
        return frozenset()
    parts = _parts_of_path(posixpath.relpath(path, folder or "."))
    runs = _runs(parts)
    return frozenset({crate} | {f"{crate}.{run}" for run in runs})


# The atlas: one file


def indexed(path: str) -> bool:
    return path.endswith(ENDINGS) or posixpath.basename(path) == "Cargo.toml"


def entry(path: str, source: bytes) -> dict:
    """What the file [path], whose bytes are [source], defines, imports and uses; of a
    ``Cargo.toml``, the crate it is of and those it needs."""
    if not path.endswith(ENDINGS):
        return _crate(source)
    try:
        file = read(path, source)
    except LeftOut as why:
        return {"left out": str(why)}
    except Unreadable as error:
        return {"error": str(error)}
    return {
        "defines": sorted([list(found) for found in file.defines], key=lambda item: item[2]),
        "exported": file.exported,
        "imports": [list(found) for found in file.imports],
        "modules": file.modules,
        "mods": [list(found) for found in file.mods],
        "paths": sorted([*key, line] for key, line in file.paths.items()),
        "tests": file.tests,
        "tests use": sorted(file.test_uses),
        "uses": sorted(file.uses),
    }


def _table(held: object, *keys: str) -> dict:
    """The table at [keys] in what a ``Cargo.toml`` holds, or an empty one."""
    for key in keys:
        held = held.get(key) if isinstance(held, dict) else None
    return held if isinstance(held, dict) else {}


_NEEDS = ("dependencies", "dev-dependencies", "build-dependencies")
_TARGETS = {"bin": "bins", "test": "tests", "example": "examples", "bench": "benches"}


def _crate(source: bytes) -> dict:
    try:
        held = tomllib.loads(source.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError, RecursionError):
        return {}

    def needed(table: dict) -> dict[str, str]:
        """Where each crate that a table lists is: a path, or ``*`` when the workspace says."""
        found = {}
        for name, how in table.items():
            if isinstance(how, dict):
                if isinstance(how.get("path"), str):
                    found[_ident(name)] = how["path"]
                elif how.get("workspace") is True:
                    found[_ident(name)] = "*"
        return found

    needs: dict[str, str] = {}
    listed: set[str] = set()
    for tables in (held, *_table(held, "target").values()):
        for key in _NEEDS:
            needs.update(needed(_table(tables, key)))
            listed.update(map(_ident, _table(tables, key)))
    for key in ("crates-io",):
        patched = needed(_table(held, "patch", key))
        needs.update({name: path for name, path in patched.items() if name not in needs})
    found: dict = {"needs": needs, "listed": sorted(listed)}
    name = _table(held, "package").get("name")
    library = _table(held, "lib")
    if isinstance(name, str):
        given_name = library.get("name")
        found["crate"] = _ident(given_name if isinstance(given_name, str) else name)
        found["package"] = _ident(name)
    if isinstance(library.get("path"), str):
        found["library"] = library["path"]
    roots = []
    for key, folder in _TARGETS.items():
        targets = held.get(key)
        for target in targets if isinstance(targets, list) else ():
            if isinstance(target, dict) and isinstance(target.get("path"), str):
                roots.append([folder, str(target.get("name", "")), target["path"]])
    found["roots"] = roots
    if isinstance(held.get("workspace"), dict):
        found["workspace"] = needed(_table(held, "workspace", "dependencies"))
    return found


def _ident(name: str) -> str:
    """The name of a crate as code writes it."""
    return name.replace("-", "_")


# The atlas: the files together


def link(entries: dict[str, dict], settings: Settings) -> tuple[dict[str, str], list[Edge]]:
    """The path of each file as a module of its crate, and each path that reaches a file."""
    linker = _Linker(entries)
    return linker.names(), linker.edges()


_Module = tuple[int, tuple[str, ...]]
"""A module: the number of its crate, and its path in it."""


class _Root(NamedTuple):
    """The first file of a crate."""

    file: str
    folder: str
    """That of its ``Cargo.toml``."""
    name: str
    """What a person calls it: ``tokio``, or ``tokio::tests::io`` for one of its tests."""
    library: bool


class _Linker:
    """Which module each path of a file leads to, and what it takes there."""

    def __init__(self, entries: dict[str, dict]) -> None:
        self.entries = {name: held for name, held in entries.items() if name.endswith(ENDINGS)}
        self.cargo = {
            posixpath.dirname(name): held
            for name, held in entries.items()
            if name not in self.entries
        }
        self.roots: list[_Root] = []
        self.modules: dict[_Module, tuple[str, str]] = {}
        """The file that each module is in, and the inline module that it is of the file's."""
        self.places: dict[str, list[_Module]] = defaultdict(list)
        """The modules that each file is, one for each crate that has it."""
        self.libraries: dict[str, _Module] = {}
        """The first module of the library in each folder with a ``Cargo.toml``."""
        self._find_crates()
        self._read_names()

    # The crates, and the modules of each

    def _find_crates(self) -> None:
        inside: dict[str, list[str]] = defaultdict(list)
        for name in self.entries:
            inside[self._folder_of(name)].append(name)
        for folder in sorted(self.cargo):
            for root in self._roots_in(folder, inside.get(folder, ())):
                self._walk(root)
        for name in sorted(self.entries, key=lambda name: (name.count("/"), name)):
            if name not in self.places:
                self._place(name)

    def _place(self, name: str) -> None:
        """Give the file [name], which no ``mod x;`` leads to, its place: where its path says, as
        a macro may have written the ``mod``, or by itself."""
        folder = self._folder_of(name)
        library = self.libraries.get(folder)
        within = posixpath.relpath(name, folder or ".")
        if library is not None and within.startswith("src/"):
            path = tuple(within.removeprefix("src/").removesuffix(".rs").split("/"))
            path = path[:-1] if path[-1] == "mod" else path
            if (library[0], path) not in self.modules:
                self._follow(library[0], name, path, False)
                return
        self._walk(_Root(name, folder, "", False))

    def _folder_of(self, name: str) -> str:
        """The folder of the ``Cargo.toml`` that the file [name] is under."""
        folder = posixpath.dirname(name)
        while folder and folder not in self.cargo:
            folder = posixpath.dirname(folder)
        return folder

    def _roots_in(self, folder: str, files: list[str] | tuple) -> Iterator[_Root]:
        held = self.cargo[folder]
        crate = held.get("crate", "")
        library = posixpath.normpath(posixpath.join(folder, held.get("library", "src/lib.rs")))
        has_library = library in self.entries
        if has_library:
            yield _Root(library, folder, crate, True)
        listed = {
            posixpath.normpath(posixpath.join(folder, path)): (kind, name)
            for kind, name, path in held.get("roots", ())
        }
        own = held.get("package", crate)
        programs = [name for name, (kind, _) in listed.items() if kind == "bins"]
        alone = programs if len(programs) == 1 and not has_library else []
        for name in sorted({*files, *(path for path in listed if path in self.entries)}):
            within = posixpath.relpath(name, folder or ".")
            if name in listed and name not in alone:
                kind, called = listed[name]
                called = called or posixpath.basename(name).removesuffix(".rs")
                yield _Root(name, folder, f"{own}::{kind}::{_ident(called)}", False)
            elif within == "src/main.rs" or name in alone:
                yield _Root(name, folder, f"{own}::main" if has_library else own, False)
            elif within == "build.rs":
                yield _Root(name, folder, f"{own}::build", False)
            else:
                found = _OF_ITS_OWN.fullmatch(within)
                if found:
                    kind = found["kind"].removeprefix("src/bin") or "bins"
                    called = found["folder"] or found["file"]
                    yield _Root(name, folder, f"{own}::{kind}::{_ident(called)}", False)

    def _walk(self, root: _Root) -> None:
        """Follow each ``mod x;`` from the file of [root] on."""
        number = len(self.roots)
        self.roots.append(root)
        if root.library:
            self.libraries[root.folder] = (number, ())
        self._follow(number, root.file, (), True)

    def _follow(self, number: int, name: str, path: tuple[str, ...], heads: bool) -> None:
        """Note that the file [name] is the module [path] of the crate [number], and so on for
        the files it names.  One that [heads] a folder has them beside it."""
        waiting: list[tuple[str, tuple[str, ...], bool, tuple[str, ...]]] = [
            (name, path, heads, ())
        ]
        while waiting:
            name, path, heads, above = waiting.pop()
            if (number, path) in self.modules or name in above:
                continue
            held = self.entries[name]
            self.modules[number, path] = (name, "")
            self.places[name].append((number, path))
            for scope in held.get("modules", ()):
                self.modules.setdefault((number, (*path, *scope.split("."))), (name, scope))
            folder = posixpath.dirname(name)
            below = folder if heads or name.endswith("/mod.rs") else name.removesuffix(".rs")
            for scope, called, _, written, _ in held.get("mods", ()):
                inline = scope.split(".") if scope else []
                if written is not None:
                    start = posixpath.join(below, *inline) if inline else folder
                    options = [posixpath.join(start, written)]
                else:
                    start = posixpath.join(below, *inline)
                    options = [
                        posixpath.join(start, f"{called}.rs"),
                        posixpath.join(start, called, "mod.rs"),
                    ]
                for option in map(posixpath.normpath, options):
                    if option in self.entries:
                        inner = (*path, *inline, called)
                        waiting.append((option, inner, written is not None, (*above, name)))
                        break

    def names(self) -> dict[str, str]:
        found = {}
        for name in self.entries:
            number, path = self.places[name][0]
            root = self.roots[number]
            crate = root.name or name.removesuffix(".rs")
            found[name] = "::".join((crate, *path))
        return found

    # What each module gives

    def _read_names(self) -> None:
        self.own: dict[_Module, set[str]] = defaultdict(set)
        """What each module defines itself."""
        self.named: dict[_Module, dict[str, tuple[list[str], bool]]] = defaultdict(dict)
        """What each module takes by name: the path, by what the module calls it."""
        self.stars: dict[_Module, list[list[str]]] = defaultdict(list)
        self.exported: dict[tuple[_Module, str], _Module] = {}
        """The module that each macro which a crate gives at its top is written in."""
        self.macros: dict[int, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        """The files that define each macro of a crate."""
        by_file: dict[str, dict[str, set[str]]] = {}
        for name, held in self.entries.items():
            by_file[name] = scopes = defaultdict(set)
            for qualname, kind, _ in held.get("defines", ()):
                if kind in _IN_A_TYPE:
                    continue
                scope, _, last = qualname.rpartition(".")
                scopes[scope].add(last)
        for module, (name, scope) in self.modules.items():
            self.own[module] |= by_file[name].get(scope, set())
            for held_name in by_file[name].get(scope, ()):
                if held_name.endswith("!"):
                    self.macros[module[0]][held_name].add(name)
            if not scope:
                root = (module[0], ())
                for macro in self.entries[name].get("exported", ()):
                    self.own[root].add(macro)
                    self.exported.setdefault((root, macro), module)
                for scope_of, path, alias, _, _, _ in self.entries[name].get("imports", ()):
                    inner = (module[0], (*module[1], *(scope_of.split(".") if scope_of else ())))
                    if alias == "*":
                        self.stars[inner].append(path[:-1])
                    elif alias != "_":
                        self.named[inner].setdefault(alias, (path, True))
        self._asked: dict[tuple, object] = {}
        self._gives_of = self._given()

    def _given(self) -> dict[_Module, set[str]]:
        """The names that can be taken from each module, those it takes itself included."""
        gives = {module: self.own[module] | set(self.named[module]) for module in self.modules}
        self._gives_of = gives
        givers: dict[_Module, set[_Module]] = defaultdict(set)
        targets: dict[_Module, list[_Module]] = {}
        for module, stars in self.stars.items():
            if module not in gives:
                continue
            found = (self.module_at(module, path) for path in stars)
            targets[module] = [held for held in found if held is not None and held != module]
            for target in targets[module]:
                givers[target].add(module)
        self.star_targets = targets
        waiting = list(targets)
        while waiting:
            module = waiting.pop()
            before = len(gives[module])
            for target in targets[module]:
                gives[module] |= gives[target]
            if len(gives[module]) > before:
                waiting += givers[module]
        self._asked.clear()
        return gives

    # Where a path leads

    def module_at(self, start: _Module, path: list[str]) -> _Module | None:
        """The module that [path], written in the module [start], is, if it is one."""
        key = (start, *path)
        if key not in self._asked:
            self._asked[key] = None  # What leads back to itself leads nowhere.
            self._asked[key] = self._find_module(start, path)
        return self._asked[key]

    def _find_module(self, start: _Module, path: list[str]) -> _Module | None:
        module, rest = self._first(start, path)
        for part in rest:
            if module is None:
                return None
            module = self._module_in(module, part)
        # What a type holds may start its paths from the type, which is no module.
        return module if module in self.modules else None

    def _first(self, start: _Module, path: list[str]) -> tuple[_Module | None, list[str]]:
        """Where [path] starts, and what is left of it."""
        number, inside = start
        if not path:
            # `use *;` names nothing to take from.
            return None, []
        word, rest = path[0], path[1:]
        if word == "crate":
            return (number, ()), rest
        if word in ("self", "super"):
            path = list(path)
            while path and path[0] in ("self", "super"):
                if path[0] == "super":
                    if not inside:
                        return None, []
                    inside = inside[:-1]
                path = path[1:]
            return (number, inside), path
        if word == "":
            return self._crate_called(number, rest[0]) if rest else None, rest[1:]
        found = self._module_in(start, word)
        if found is None:
            found = self._crate_called(number, word)
        if found is None and inside:
            # The first edition of the language starts each `use` from the top of the crate.
            found = self._module_in((number, ()), word)
        return found, rest

    def _module_in(self, module: _Module, name: str) -> _Module | None:
        """The module that [module] calls [name]: its own, or one it takes."""
        inner = (module[0], (*module[1], name))
        if inner in self.modules:
            return inner
        taken = self.named[module].get(name) if module in self.named else None
        if taken is not None:
            if taken[0] == [name]:
                # `use serde;` takes the crate of that name.
                return self._crate_called(module[0], name)
            return self.module_at(module, taken[0])
        for path in self.stars.get(module, ()):
            target = self.module_at(module, path)
            if target is not None and target != module:
                key = ("in", target, name)
                if key not in self._asked:
                    self._asked[key] = None
                    self._asked[key] = self._module_in(target, name)
                if self._asked[key] is not None:
                    return self._asked[key]
        return None

    def _crate_called(self, number: int, name: str) -> _Module | None:
        """The library that the crate [number] knows as [name], when this repository has it."""
        root = self.roots[number]
        held = self.cargo.get(root.folder, {})
        if not root.library and name == held.get("crate"):
            return self.libraries.get(root.folder)
        where = held.get("needs", {}).get(name)
        folder = root.folder
        if where is None and name in held.get("listed", ()):
            # A workspace may say to take a crate from a folder in place of the one published.
            folder = self._workspace(root.folder)
            patched = self.cargo.get(folder, {}) if folder is not None else {}
            where = patched.get("needs", {}).get(name)
        elif where == "*":
            folder = self._workspace(root.folder)
            where = self.cargo[folder]["workspace"].get(name) if folder is not None else None
        if where is None or folder is None:
            return None
        return self.libraries.get(_folder(posixpath.join(folder, where)))

    def _workspace(self, folder: str) -> str | None:
        """The folder of the workspace that the crate in [folder] is in."""
        while True:
            if "workspace" in self.cargo.get(folder, {}):
                return folder
            if not folder:
                return None
            folder = posixpath.dirname(folder)

    def taken(self, start: _Module, path: list[str]) -> list[tuple[_Module, str | None]]:
        """What [path], written in the module [start], leads to: a module, a name in one, or both,
        as a module and a function may have the same name."""
        found: list[tuple[_Module, str | None]] = []
        module, rest = self._first(start, path)
        if module is None:
            return found
        for at, part in enumerate(rest):
            inner = self._module_in(module, part)
            last = at == len(rest) - 1
            if last or inner is None:
                gives = self._gives_of[module]
                names = (name for name in (part, f"{part}!") if name in gives)
                found += [(self.exported.get((module, name), module), name) for name in names]
            if inner is None:
                return found
            module = inner
        return [(module, None), *found]

    # The edges

    def edges(self) -> list[Edge]:
        edges: dict[tuple, Edge] = {}

        def add(
            importer: str,
            target: _Module,
            line: int,
            names: list[str],
            written: str,
            passes: list[tuple[str, str]],
            by_tests: bool,
        ) -> None:
            file, scope = self.modules[target]
            if file == importer:
                return
            if scope and names:
                # What is in an inline module is defined there under the module's name.
                names = [*names, scope.partition(".")[0]]
            edge = Edge(importer, file, line, tuple(names), written, None, tuple(passes), by_tests)
            edges.setdefault((importer, file, line, edge.names, edge.passes, by_tests), edge)

        self._add = add
        for name in sorted(self.entries):
            for place in self.places[name]:
                self._edges_of(name, place)
        return list(edges.values())

    def _edges_of(self, name: str, place: _Module) -> None:
        held = self.entries[name]
        number, inside = place

        def module_of(scope: str) -> _Module:
            return (number, (*inside, *scope.split("."))) if scope else place

        for scope, called, line, _, by_tests in held.get("mods", ()):
            target = (number, (*module_of(scope)[1], called))
            if target in self.modules:
                self._add(name, target, line, [], f"mod {called}", [], by_tests)
        uses = {False: set(held.get("uses", ())), True: set(held.get("tests use", ()))}
        uses[True] |= uses[False]
        for scope, path, alias, line, public, by_tests in held.get("imports", ()):
            module = module_of(scope)
            if alias == "*":
                self._star(name, module, path, line, public, by_tests, uses)
                continue
            # A name taken by itself is a crate, and is not looked for where it is taken to.
            crate = self._crate_called(number, path[0]) if path == [alias] else None
            found = [(crate, None)] if crate else self.taken(module, path)
            for target, taken in found:
                names = [] if taken is None else [taken]
                called = alias + "!" if taken is not None and taken.endswith("!") else alias
                passes = [(taken, called)] if taken is not None else []
                self._add(name, target, line, names, "::".join(path), passes, by_tests)
        self._edges_of_paths(name, held, module_of)

    def _star(
        self,
        name: str,
        module: _Module,
        path: list[str],
        line: int,
        public: bool,
        by_tests: bool,
        uses: dict[bool, set[str]],
    ) -> None:
        written = "::".join(path)
        target = self.module_at(module, path[:-1])
        if target is None:
            # The variants of an enum.
            for held, taken in self.taken(module, path[:-1]):
                if taken is not None:
                    self._add(name, held, line, [taken], written, [], by_tests)
            return
        gives = self._gives_of[target] - self.own[module] - set(self.named[module])
        for macro in sorted(gives & uses[by_tests]):
            if (target, macro) in self.exported:
                self._add(name, self.exported[target, macro], line, [macro], written, [], by_tests)
        names = sorted(gives & uses[by_tests])
        given_names = gives if public else gives & self._wanted_of(module)
        passes = [(held, held) for held in sorted(given_names)]
        self._add(name, target, line, names, written, passes, by_tests)
        in_tests = sorted(gives & uses[True] - set(names))
        if in_tests:
            self._add(name, target, line, in_tests, written, [], True)

    def _wanted_of(self, module: _Module) -> set[str]:
        """What the modules that take everything from [module], such as its tests, use."""
        if not hasattr(self, "_wanted"):
            self._wanted: dict[_Module, set[str]] = defaultdict(set)
            for user, targets in self.star_targets.items():
                held = self.entries[self.modules[user][0]]
                for target in targets:
                    self._wanted[target].update(held.get("uses", ()), held.get("tests use", ()))
        return self._wanted.get(module, set())

    def _edges_of_paths(self, name: str, held: dict, module_of) -> None:
        reached: dict[tuple[_Module, bool], tuple[int, set[str], str]] = {}
        for scope, written, by_tests, line in held.get("paths", ()):
            module = module_of(scope)
            path = written.split("::")
            found = (
                self.taken(module, path) if len(path) > 1 else self._macro(name, module, path[0])
            )
            for target, taken in found:
                first, names, shown = reached.get((target, by_tests), (line, set(), written))
                if taken is not None:
                    names.add(taken)
                if line < first:
                    first, shown = line, written
                reached[target, by_tests] = (first, names, shown)
        for (target, by_tests), (line, names, written) in reached.items():
            self._add(name, target, line, sorted(names), written, [], by_tests)

    def _macro(self, name: str, module: _Module, called: str) -> list[tuple[_Module, str]]:
        """Where the macro [called] by its name alone comes from: this crate, whose macros every
        later file sees, or one from which `#[macro_use]` takes them all."""
        exported = self.exported.get(((module[0], ()), called))
        if exported is not None:
            return [(exported, called)]
        if called in self._gives_of[module] or called[:-1] in self.named[module]:
            return []
        files = self.macros[module[0]].get(called, set())
        if name in files or len(files) > 1:
            return []
        for file in sorted(files):
            return [(self.places[file][0], called)]
        for alias, (path, _) in self.named[module[0], ()].items():
            if path == ["", alias]:
                target = self._crate_called(module[0], alias)
                if target is not None and called in self._gives_of[target]:
                    return [(self.exported.get((target, called), target), called)]
        return []


_IN_A_TYPE = frozenset({"field", "method", "variant"})
_OF_ITS_OWN = re.compile(
    r"(?P<kind>src/bin|tests|examples|benches)/(?:(?P<folder>[^/]+)/main|(?P<file>[^/]+))\.rs"
)


def _folder(path: str) -> str:
    """[path] as the index writes a folder: empty for the root."""
    path = posixpath.normpath(path)
    return "" if path == "." else path


def given(entry: dict, name: str) -> list[str]:
    """[name], and what the file gives on of the inline module of that name, as ``pub use
    imp::open`` does."""
    found = [name]
    if name in entry.get("modules", ()):
        for _, path, alias, _, _, _ in entry.get("imports", ()):
            path = path[1:] if path[0] == "self" else path
            if path[0] != name or len(path) < 2:
                continue
            if alias != "*":
                found.append(alias)
                continue
            start = ".".join(path[:-1]) + "."
            found += [
                held.removeprefix(start)
                for held, _, _ in entry["defines"]
                if held.startswith(start) and "." not in held.removeprefix(start)
            ]
    return found


def in_star(entry: dict, name: str) -> bool:
    return False


def is_test(path: str) -> bool:
    *folders, name = path.split("/")
    return "tests" in folders or bool(_TEST_FILE.fullmatch(name))


_TEST_FILE = re.compile(r"(?:test|tests|.*_tests?|test_.*)\.rs")


def test_count(entry: dict) -> int:
    """How many functions the file marks as a test, as ``#[test]`` does."""
    return entry.get("tests", 0)
