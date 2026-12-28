"""What Dart files define, import, export and use, and which file each import reaches.

The files of a library, which are the one that others import and its parts, see each other's names
without an import, so here they are read as one.
"""

from __future__ import annotations

import posixpath
import re
from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING

from atlasx.javascript import _generated
from atlasx.reader import HOLDS_NAMES, Edge
from atlasx.scanner import (
    END,
    NAME,
    SIGN,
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

_NAMES = r"(?!\d)[\w$]+"
_SIGNS = r"=>|==|!=|<=|&&|\|\||\?\?=?|\?\.\.|\?\.|\.\.\.\??|\.\.|\+\+|--|[-+*/%&|^~]=|[^\w\s]"
# A text that holds no code, and one that starts with "r", in which nothing stands for another.
_TEXTS = (
    r"r(?:'''[\s\S]*?'''|\"\"\"[\s\S]*?\"\"\"|'[^'\n]*'|\"[^\"\n]*\")"
    r"|'''(?:[^\\$']|\\[\s\S]|'(?!''))*+'''"
    r"|\"\"\"(?:[^\\$\"]|\\[\s\S]|\"(?!\"\"))*+\"\"\""
    r"|'(?!'')(?:[^\\$'\n]|\\.)*+'"
    r"|\"(?!\"\")(?:[^\\$\"\n]|\\.)*+\""
)
_VALUES = r"0[xX][\w]+|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?"
_PIECE = {
    quote: re.compile(rf"(?:[^\\${quote[0]}{line}]|\\[\s\S]|{more})*+")
    for quote, line, more in (
        ("'", r"\n", "(?!)"),
        ('"', r"\n", "(?!)"),
        ("'''", "", "'(?!'')"),
        ('"""', "", '"(?!"")'),
    )
}
_HELD_NAME = re.compile(r"[A-Za-z_]\w*")


def _text(tokens: Tokens, at: int) -> int:
    """Read the text that starts at [at] and holds code, ``'$name'`` or ``'${order.total}'``."""
    text = tokens.text
    quote = text[at : at + 3] if text[at : at + 3] in _PIECE else text[at]
    opens = tokens.add(SIGN, "`", at, at + len(quote))
    end = at + len(quote)
    while True:
        piece = _PIECE[quote].match(text, end)
        tokens.add(TEXT, piece.group(), end, piece.end())
        end = piece.end()
        if text.startswith(quote, end):
            tokens.pair(opens, tokens.add(SIGN, "`", end, end + len(quote)))
            return end + len(quote)
        if text.startswith("${", end):
            end = tokens.held(end, end + 2, "${")
            continue
        if not text.startswith("$", end):
            raise tokens.unreadable(at, "a quote is never closed")
        name = _HELD_NAME.match(text, end + 1)
        end += 1
        if name:
            tokens.add(NAME, name.group(), end, name.end())
            end = name.end()


_SYNTAX = syntax(_NAMES, _SIGNS, _TEXTS, _VALUES, quotes="['\"]", text=_text)

_NEVER_IN_A_TYPE = frozenset({";", "=>", "==", "!=", "&&", "||", "+", "-", "*", "/", "="})
_BEFORE_A_TYPE = frozenset({"abstract", "base", "final", "interface", "macro", "mixin", "sealed"})
"""The words that may stand before ``class``."""
_MODIFIERS = frozenset(
    {"abstract", "augment", "const", "covariant", "external", "factory", "final", "late"}
    | {"static", "var"}
)
_NOT_A_TYPE = frozenset(
    {"as", "assert", "await", "break", "case", "continue", "do", "else", "extends", "hide", "if"}
    | {"implements", "in", "is", "new", "on", "rethrow", "return", "show", "super", "switch"}
    | {"this", "throw", "when", "while", "with", "yield", "for", "catch", "try", "finally"}
    | {"default", "import", "export", "part", "library", "of", "operator", "class", "enum"}
    | {"mixin", "extension", "typedef", "get", "set", "async", "sync", "null", "true", "false"}
)
"""The words after which a name is not one that is declared."""
_KEYWORDS = frozenset(
    {"abstract", "as", "assert", "async", "await", "break", "case", "catch", "class", "const"}
    | {"continue", "covariant", "default", "do", "else", "enum", "extends", "external", "factory"}
    | {"false", "final", "finally", "for", "if", "implements", "in", "is", "late", "new", "null"}
    | {"on", "operator", "required", "rethrow", "return", "static", "super", "switch", "sync"}
    | {"this", "throw", "true", "try", "typedef", "var", "void", "while", "with", "yield"}
)
_ASKS = frozenset({"if", "while", "switch", "for", "assert"})
_TESTS = frozenset({"test", "testWidgets"})


class _File(Reading):
    """What one Dart file defines, imports and uses."""

    def __init__(self, tokens: Tokens, uses: bool = True) -> None:
        super().__init__(tokens)
        self.imports: list[tuple[str, str, int, list[str] | None, list[str], str | None]] = []
        """``(import, export or part, path, line, names shown, names hidden, what the names are
        written after)``: the names shown are None when all are."""
        self.extends: dict[str, list[str]] = {}
        """What each extension adds, by the extension's name."""
        self.part_of: int | None = None
        """The line that says the file is a part of another's library."""
        self.tests = 0
        self.annotated: list[tuple[str, str]] = []
        self._scope(0, tokens.count, "")
        if uses:
            self._locals()
            self._reads()

    # Declarations

    def _scope(self, token: int, end: int, owner: str) -> None:
        """Read the declarations from [token] to [end], which are members when there is an
        [owner]."""
        while token < end:
            if self.sign(token, ";"):
                token += 1
                continue
            marks = []
            while self.sign(token, "@"):
                marks.append(self.words[token + 1])
                token = self._mark(token)
            before = len(self.defines)
            token = self._declaration(token, end, owner)
            if marks and len(self.defines) > before:
                name = self.defines[before][0]
                self.annotated += [(mark, name) for mark in marks]

    def _mark(self, token: int) -> int:
        """The token after the mark at [token]: ``@old``, ``@a.B(1)`` or ``@Kept<int>.named()``."""
        token += 2
        while self.sign(token, "."):
            token += 2
        if self.sign(token, "<"):
            token = self.angles(token, _NEVER_IN_A_TYPE) or token
        if self.sign(token, "."):
            token += 2
        return self.tokens.after(token) if self.sign(token, "(") else token

    def _declaration(self, token: int, end: int, owner: str) -> int:
        """Read the declaration that starts at [token]; where the next starts."""
        if not owner:
            after = self._directive(token) or self._type(token, end)
            if after is not None:
                return after
        elif self.is_name(token, "class", "enum", "typedef"):
            raise self.not_read(token)
        if owner and self.is_name(token, "this") and self.sign(token + 1, "{", ":", ";"):
            # The body of the constructor in the head.
            return self._body(token + 1, end)
        fixed = makes = False
        while self.is_name(token, *_MODIFIERS) and self._goes_on(token + 1):
            fixed = fixed or self.words[token] in ("const", "final")
            makes = makes or self.words[token] == "factory"
            token += 1
        if owner and self.is_name(token, "factory") and self.sign(token + 1, "("):
            # factory(int total) => ...; is the constructor without a name.
            self.declared.add(token)
            return self._body(self.tokens.after(token + 1), end)
        return self._declarator(token, end, owner, fixed, makes=makes)

    def _goes_on(self, token: int) -> bool:
        """Whether [token] may start what a modifier before it is for."""
        if self.kinds[token] == NAME:
            return True
        if not self.sign(token, "("):
            return False
        # A record's type, "static (int, int) size()", and not the method "static()".
        after = self.tokens.after(token)
        after += self.sign(after, "?")
        return self.kinds[after] == NAME and self.words[after] not in ("async", "sync")

    def _directive(self, token: int) -> int | None:
        """Read the ``import``, ``export``, ``part`` or ``library`` at [token], if one is."""
        word = self.words[token]
        if self.kinds[token] != NAME or word not in ("import", "export", "part", "library"):
            return None
        after = token + 1
        if word == "library" and (self.sign(after, ";") or self.kinds[after] == NAME):
            return self._past(after)
        if word == "part" and self.is_name(after, "of"):
            self.part_of = self.tokens.line_of(token)
            return self._past(after)
        if word == "import" and self.is_name(after, "augment"):
            after += 1
        if self.kinds[after] != TEXT:
            return None
        end = self._past(after)
        paths = [self._path(after)]
        shown: list[str] | None = None
        hidden: list[str] = []
        prefix = None
        at = after + 1
        while at < end:
            if self.is_name(at, "if"):
                # if (dart.library.io) 'here.dart'
                at = self.tokens.after(at + 1)
                if self.kinds[at] == TEXT:
                    paths.append(self._path(at))
            elif self.is_name(at, "as"):
                at += 1
                prefix = self.words[at]
            elif self.is_name(at, "show", "hide"):
                names = [self.words[at + 1]]
                shows = self.words[at] == "show"
                at += 1
                while self.sign(at + 1, ","):
                    at += 2
                    names.append(self.words[at])
                if shows:
                    shown = names if shown is None else [name for name in shown if name in names]
                else:
                    hidden += names
            at += 1
        self.declared.update(range(token, end))
        line = self.tokens.line_of(token)
        self.imports += [(word, path, line, shown, hidden, prefix) for path in paths]
        return end

    def _path(self, token: int) -> str:
        word = self.words[token]
        return word.removeprefix("r").strip("'\"")

    def _type(self, token: int, end: int) -> int | None:
        """Read the class, or what else holds members, or the ``typedef`` at [token], if one is."""
        start = token
        while self.is_name(token, *_BEFORE_A_TYPE, "augment", "abstract") and not (
            self.is_name(token, "mixin") and not self.is_name(token + 1, "class")
        ):
            token += 1
        word = self.words[token]
        name = token + 1
        unnamed = word == "extension" and self.sign(name, "<")
        name += word == "class" and self.is_name(name, "const")
        if self.kinds[token] != NAME or not (self.kinds[name] == NAME or unnamed):
            return None
        if token > start and word != "class" and word not in ("mixin", "enum", "extension"):
            return None
        if word == "typedef":
            return self._typedef(name, end)
        if word not in ("class", "mixin", "enum", "extension"):
            return None
        kind = word
        if word == "extension":
            if self.is_name(name, "type") and self.kinds[name + 1] == NAME:
                kind = "type"
                name += 1 + self.is_name(name + 1, "const")
            elif unnamed or (self.is_name(name, "on") and not self.is_name(name + 1, "on")):
                name = None
        elif word == "mixin" and not (
            self.sign(name + 1, "{", "<", ";") or self.is_name(name + 1, "on", "implements")
        ):
            return None
        body = token + 1 if name is None else name + 1
        # What a constructor in the head takes: class Point(final int x, final int y);
        takes = body
        if self.sign(takes, "<"):
            takes = self.angles(takes, _NEVER_IN_A_TYPE) or takes
        made = None
        if self.sign(takes, ".") and self.sign(takes + 2, "("):
            # class Ledger.empty(final int total);
            made = takes + 1
            takes += 2
        while not self.sign(body, "{", ";"):
            if body >= end:
                raise self.unreadable(token, f"{word} has no body")
            body = self.tokens.after(body)
        if name is None:
            if self.sign(body, "{"):
                self._scope(body + 1, self.tokens.closing[body], ".")
            return self.tokens.after(body)
        called = self.words[name]
        self.define(called, kind, name)
        before = len(self.defines)
        if made is not None:
            self.declared.add(made)
            if self.words[made] != "new":
                self.define(f"{called}.{self.words[made]}", "constructor", made)
        if self.sign(takes, "("):
            self._taken(called, takes, kind == "type")
        if self.sign(body, ";"):
            return body + 1
        first, closing = body + 1, self.tokens.closing[body]
        if kind == "enum":
            first = self._values(called, first, closing)
        self._scope(first, closing, called)
        for held, _, _ in self.defines[before:]:
            self.scopes.add(held.rpartition(".")[2], body, closing, member=True)
        if kind == "extension":
            self.extends[called] = [held.rpartition(".")[2] for held, _, _ in self.defines[before:]]
        return closing + 1

    def _taken(self, name: str, opening: int, every: bool) -> None:
        """Define the fields that the constructor in the head of [name] makes: those written with
        ``final`` or ``var``, or [every] one."""
        token, closing = opening + 1, self.tokens.closing[opening]
        while token < closing:
            if self.sign(token, "{", "["):
                # What may be left out: {required final int total}
                self._taken(name, token, every)
            makes, last = every, None
            while token < closing and not self.sign(token, ",", "="):
                if self.sign(token, "<"):
                    token = self.angles(token, _NEVER_IN_A_TYPE) or token + 1
                    continue
                if self.kinds[token] == NAME:
                    makes = makes or self.words[token] in ("final", "var")
                    last = token
                # The brackets of a type hold no name of a field: (int, int) pair
                token = self.tokens.after(token)
            if makes and last is not None:
                self.define(f"{name}.{self.words[last]}", "field", last)
            token = self._value(token, closing) + 1

    def _values(self, name: str, token: int, closing: int) -> int:
        """Define the values of the enum [name]; where its members start."""
        while token < closing and not self.sign(token, ";"):
            while self.sign(token, "@"):
                token = self._mark(token)
            if self.kinds[token] != NAME:
                raise self.not_read(token)
            self.define(f"{name}.{self.words[token]}", "field", token)
            while token < closing and not self.sign(token, ",", ";"):
                if self.sign(token, "<"):
                    token = self.angles(token, _NEVER_IN_A_TYPE) or token + 1
                else:
                    token = self.tokens.after(token)
            token += self.sign(token, ",")
        return token

    def _typedef(self, name: int, end: int) -> int:
        after = name + 1
        if self.sign(after, "<"):
            after = self.angles(after, _NEVER_IN_A_TYPE) or after
        if self.sign(after, "="):
            self.define(self.words[name], "type", name)
            return self._past(after)
        # The older way: typedef int Compare(Order a, Order b);
        return self._declarator(name, end, "", False, kind="type")

    def _past(self, token: int) -> int:
        """The token after the ``;`` that ends the statement [token] is in."""
        first = token
        while not self.sign(token, ";"):
            if self.kinds[token] == END or token in self.tokens.opening:
                raise self.unreadable(first, "a ; is missing")
            token = self.tokens.after(token)
        return token + 1

    def _declarator(
        self, token: int, end: int, owner: str, fixed: bool, kind: str = "", makes: bool = False
    ) -> int:
        """Read the function, accessor or variables whose type or name is at [token], or what
        [makes] one of the class."""
        name: int | None = None
        before: int | None = None
        """The name before a dot: a class, or what a library's names are written after."""
        named = False
        accessor = ""
        first = token
        while True:
            if token >= end:
                raise self.unreadable(first, "a declaration does not end")
            word = self.words[token]
            if self.kinds[token] == NAME:
                if named and word in ("async", "sync") and self.sign(token + 1, "=>", "{", "*"):
                    break
                kind_after, after = self.kinds[token + 1], self.words[token + 1]
                if word == "operator" and kind_after == SIGN and after not in ("=", ";", ","):
                    while not self.sign(token + 1, "("):
                        token += 1
                        if token >= end:
                            raise self.unreadable(first, "a declaration does not end")
                    return self._body(self.tokens.after(token + 1), end)
                accesses = word in ("get", "set") and kind_after == NAME
                if accesses and after not in ("async", "sync"):
                    accessor = word
                    token += 1
                    continue
                if word == "Function" and self.sign(token + 1, "(", "<"):
                    token += 1
                    if self.sign(token, "<"):
                        token = self.angles(token, _NEVER_IN_A_TYPE) or token
                    if not self.sign(token, "("):
                        raise self.not_read(token)
                    token = self.tokens.after(token)
                    named = False
                    continue
                name, before, named = token, None, True
                token += 1
            elif self.sign(token, ".") and named and self.kinds[token + 1] == NAME:
                before, name = name, token + 1
                token += 2
            elif self.sign(token, "<") and named:
                after = self.angles(token, _NEVER_IN_A_TYPE)
                if after is None:
                    raise self.not_read(token)
                token = after
            elif self.sign(token, "?"):
                named = False
                token += 1
            elif self.sign(token, "(") and not named:
                token = self.tokens.after(token)
            else:
                break
        if name is None or not named:
            raise self.not_read(token)
        word = self.words[name]
        path = f"{owner}.{word}" if owner else word
        if owner == ".":
            # What an extension without a name adds: nothing can be written before it.
            path = ""
        if self.sign(token, "("):
            made = makes if before is None else self.words[before] == owner
            if owner and before is None and self.is_name(name - 1, "new"):
                # new named(this.total);
                made, before = True, name - 1
            elif owner and word == "new" and before is None:
                word = owner
            if owner and word == owner and before is None:
                self.declared.add(name)
            elif made and word == "new":
                self.declared.update((before, name))
            elif path:
                kinds = ("constructor" if made else "method") if owner else "function"
                self.define(path, (accessor and accessor + "ter") or kind or kinds, name)
                if made and before is not None:
                    self.declared.add(before)
            else:
                self.declared.add(name)
            return self._body(self.tokens.after(token), end)
        if accessor:
            if path:
                self.define(path, accessor + "ter", name)
            else:
                self.declared.add(name)
            return self._body(token, end)
        kind = "field" if owner else "constant" if fixed else "variable"
        while True:
            if path:
                self.define(path, kind, name)
            else:
                self.declared.add(name)
            if self.sign(token, "="):
                token = self._value(token + 1, end)
            if self.sign(token, ";"):
                return token + 1
            if not self.sign(token, ",") or self.kinds[token + 1] != NAME:
                raise self.not_read(token)
            name = token + 1
            path = f"{owner}.{self.words[name]}" if owner else self.words[name]
            path = "" if owner == "." else path
            token = name + 1

    def _value(self, token: int, end: int) -> int:
        """Where the value that starts at [token] ends: at its comma or semicolon."""
        while token < end and not self.sign(token, ",", ";"):
            if self.sign(token, "<"):
                after = self.angles(token, _NEVER_IN_A_TYPE)
                if after is not None and self.sign(after, "(", "[", "{", ".", ",", ";", ")"):
                    token = after
                    continue
            token = self.tokens.after(token)
        return token

    def _body(self, token: int, end: int) -> int:
        """The token after the body that starts at [token], or after what stands for one."""
        first = token
        begun = False
        while token < end:
            if self.sign(token, ";"):
                return token + 1
            if self.sign(token, "=>", "="):
                return self._past(token)
            if self.sign(token, ":") and not begun:
                # What a constructor sets first: its own braces follow a value, a map's do not.
                begun = True
                token += 1
                continue
            if self.sign(token, "{") and not (begun and self._wants_a_value(token - 1)):
                return self.tokens.after(token)
            if begun and self.sign(token, "=", "=>"):
                token += 1
                continue
            token = self.tokens.after(token)
            if begun and self.sign(token, "="):
                token += 1
        raise self.unreadable(first, "a declaration does not end")

    def _wants_a_value(self, token: int) -> bool:
        """Whether a value must follow [token], so that a ``{`` after it opens a map or a set."""
        if self.kinds[token] == NAME:
            return self.words[token] in ("const", "return", "await", "else", "in", "is", "as")
        if token in self.tokens.opening:
            return self.is_name(self.tokens.opening[token] - 1, "switch")
        return self.kinds[token] == SIGN and self.words[token] not in ("++", "--", "!")

    # What the code reads

    def _locals(self) -> None:
        """Note each name that a function declares for itself, with where it holds."""
        around = self.around()
        for token in range(1, self.tokens.count):
            if self.kinds[token] != NAME or token in self.declared:
                continue
            if self.words[token] in _KEYWORDS or not self._declares(token, around[token]):
                continue
            opening = around[token]
            if opening is None:
                continue
            self.declared.add(token)
            first, last = opening, self.tokens.closing[opening]
            if self.sign(opening, "(", "{", "[") and not self._is_block(opening):
                # What a function takes holds in its body too.
                while self.sign(opening, "{", "["):
                    opening = around[opening]
                    if opening is None or self._is_block(opening):
                        break
                else:
                    last = self._end_of_function(self.tokens.closing[opening])
            self.scopes.add(self.words[token], first, last)

    def _is_block(self, opening: int) -> bool:
        """Whether the ``{`` at [opening] opens statements, and not what a function takes."""
        if not self.sign(opening, "{"):
            return False
        return not self.sign(opening - 1, "(", ",")

    def _end_of_function(self, closing: int) -> int:
        """Where the body ends of what takes the parameters that end at [closing]."""
        token = closing + 1
        while self.is_name(token, "async", "sync") or self.sign(token, "*"):
            token += 1
        if self.sign(token, "{"):
            return self.tokens.closing[token]
        if self.sign(token, "=>"):
            token += 1
            while not self.sign(token, ",", ";") and token not in self.tokens.opening:
                if self.kinds[token] == END:
                    break
                token = self.tokens.after(token)
            return token
        if self.sign(token, ":"):
            # The parameters of a constructor hold in what it sets first.
            try:
                return self._body(token, self.tokens.count) - 1
            except Unreadable:
                return closing
        if self.is_name(self.tokens.opening[closing] - 1, "for"):
            # One statement, without braces.
            while not self.sign(token, ";") and token not in self.tokens.opening:
                if self.kinds[token] == END or self.sign(token, "{"):
                    break
                token = self.tokens.after(token)
            return self.tokens.closing.get(token, token)
        return closing

    def _declares(self, token: int, opening: int | None) -> bool:
        """Whether the name at [token] is declared there: after its type, or alone between the
        brackets of a function without types."""
        after = token + 1
        ends = self.sign(after, "=", ";", ",", ")", "}", "]", "(") or self.is_name(after, "in")
        if not ends:
            return False
        before = token - 1
        if self.is_name(before, *_MODIFIERS) and self.sign(after, "("):
            # const Ledger() makes one, and final Ledger(:total) = takes one apart.
            return False
        if self.kinds[before] == NAME:
            return self.words[before] not in _NOT_A_TYPE and not (
                before in self.declared and not self.is_name(before, *_MODIFIERS)
            )
        if self.sign(before, "?"):
            return not self.sign(after, "(")
        if self.sign(before, ">"):
            return before + 1 in self._ends_of_types()
        if self.sign(before, "(", ",") and self.sign(after, ",", ")", "="):
            if opening is None or not self.sign(opening, "("):
                return False
            end = self.tokens.closing[opening] + 1
            asks = self.is_name(opening - 1, *_ASKS)
            while self.is_name(end, "async", "sync") or self.sign(end, "*"):
                end += 1
            return not asks and self.sign(end, "=>", "{") and not self.sign(after, "=")
        return False

    def _ends_of_types(self) -> set[int]:
        if not hasattr(self, "_types"):
            for token in range(self.tokens.count):
                if self.sign(token, "<"):
                    self.angles(token, _NEVER_IN_A_TYPE)
            self._types = {end for end in self._closed.values() if end is not None}
        return self._types

    def _reads(self) -> None:
        """Read every token: the names used, and the tests."""
        around = self.around()
        for token in range(self.tokens.count):
            if self.kinds[token] != NAME:
                continue
            word = self.words[token]
            if (
                token
                and self.sign(token - 1, ".", "?.", "..", "?..")
                and token not in self.declared
            ):
                self.uses.add(f".{word}")
                continue
            if token in self.declared or word in _KEYWORDS:
                continue
            given = self.sign(token + 1, ":") and self.sign(token - 1, "(", ",")
            if given and self.sign(around[token] or 0, "("):
                # What a function takes by name: Order(total: 3)
                self.uses.add(f".{word}")
                continue
            local = self.scopes.of(word, token)
            if local is not None:
                if local:
                    self.uses.add(f".{word}")
                continue
            self.uses.add(word)
            if word in _TESTS and self.sign(token + 1, "(", "<"):
                self.tests += 1
            if self.sign(token + 1, ".") and self.kinds[token + 2] == NAME:
                self.uses.add(f"{word}.{self.words[token + 2]}")


# The language

SECTION = "dart"
LANGUAGES = {"Dart": (".dart",)}
ENDINGS = (".dart",)
SEPARATOR = "/"
UNSEEN = (
    "In Dart, a file that uses a member of a class without naming the class is not seen, nor is "
    "what generated code uses."
)
UNIMPORTED = "without an import"
CAUTIOUS = True
SIGNS = (".", "#")
TWICE = frozenset({"class", "enum", "extension", "function", "mixin", "type"})
FOLLOWED = True
_GENERATED_FILE = re.compile(
    r"\.(?:g|gr|freezed|mocks|config|pb|pbenum|pbgrpc|pbjson|pbserver)\.dart$"
)
_WORD = re.compile(r"[\w$]+")


def read(path: str, source: bytes, uses: bool = True) -> _File:
    """What the file [path], whose bytes are [source], holds, the names it [uses] too or not.
    Raises Unreadable or LeftOut."""
    if _GENERATED_FILE.search(path):
        raise LeftOut("generated")
    text = decoded(source)
    tokens = Tokens(text, _SYNTAX)
    if _generated(text[: tokens.starts[0]]):
        raise LeftOut("generated")
    return _File(tokens, uses)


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


GIVING = r"^[[:space:]]*(@[A-Za-z]|export[[:space:]]+['\"]package:)"
"""What a line holds that may define a name which no file has: an annotation, from which a build
makes code, or all of a package given on."""
_GIVEN_ON = re.compile(r"^\s*export\s+['\"](package:[^'\"]+)['\"]\s*;", re.MULTILINE)
_ANNOTATION = re.compile(r"^\s*@([\w.]+)([^\n]*(?:\n(?!--)[^\n]*){0,3})", re.MULTILINE)
_MARKED = re.compile(
    r"\b(?:class|enum|mixin|extension type)\s+(\w+)|\b([A-Z]\w*)\b|(\w+)\s*(?:<[^>\n]*>)?\("
)
_MAKES_NOTHING = frozenset(
    {"override", "immutable", "protected", "visibleForTesting", "deprecated", "Deprecated"}
    | {"pragma", "internal", "mustCallSuper", "nonVirtual", "optionalTypeArgs", "sealed"}
    | {"experimental", "required", "factory", "useResult", "doNotStore", "literal", "isTest"}
    | {"visibleForOverriding", "mustBeOverridden", "redeclare", "reopen", "isTestGroup"}
    | {"alwaysThrows", "awaitNotRequired", "TestOn", "Timeout", "Tags", "Skip", "OnPlatform"}
    | {"Native", "JS", "staticInterop", "anonymous", "widgetFactory", "preview", "Preview"}
)
"""The annotations that no build makes code from."""


def given_on(text: str) -> set[str]:
    """The packages that [text], lines of code, gives on the whole of, and the annotations in it
    from which a build may make code, each with the names around it."""
    marks = {
        f"@{mark} {''.join(name)}"
        for mark, after in _ANNOTATION.findall(text)
        if mark not in _MAKES_NOTHING
        for name in _MARKED.findall(after)
    }
    return set(_GIVEN_ON.findall(text)) | marks


def prefixes(path: str) -> frozenset[str]:
    """What can come before a name defined in the file at [path]: its own name and the folders
    it is in, or those alone, as a library is often called as its folder."""
    parts = path.removesuffix(".dart").split("/")
    return tails(parts) | tails(parts[:-1])


def called(root: Path, path: str, source: bytes) -> frozenset[str]:
    return frozenset()


# The atlas: one file


def indexed(path: str) -> bool:
    return path.endswith(ENDINGS) or posixpath.basename(path) == "pubspec.yaml"


_PACKAGE_NAME = re.compile(r"^name\s*:\s*['\"]?(\w+)", re.MULTILINE)


def entry(path: str, source: bytes) -> dict:
    """What the file [path], whose bytes are [source], defines, imports and uses; of a
    ``pubspec.yaml``, the name of its package."""
    if not path.endswith(ENDINGS):
        name = _PACKAGE_NAME.search(source.decode("utf-8", "replace"))
        return {"name": name.group(1)} if name else {}
    try:
        file = read(path, source)
    except LeftOut as why:
        return {"left out": str(why)}
    except Unreadable as error:
        return {"error": str(error)}
    return {
        "defines": sorted([list(found) for found in file.defines], key=lambda item: item[2]),
        "extends": file.extends,
        "imports": [list(found) for found in file.imports],
        "part of": file.part_of,
        "tests": file.tests,
        "uses": sorted(file.uses),
    }


# The atlas: the files together


def link(entries: dict[str, dict], settings: Settings) -> tuple[dict[str, str], list[Edge]]:
    """The path of each file without its ending, and each import that reaches a file."""
    linker = _Linker(entries)
    return linker.modules, linker.edges()


class _Linker:
    """Which file each import reaches, and which of its names the importer uses."""

    def __init__(self, entries: dict[str, dict]) -> None:
        self.entries = {name: held for name, held in entries.items() if name.endswith(ENDINGS)}
        self.modules = {name: name.removesuffix(".dart") for name in self.entries}
        self._packages: dict[str, list[str]] = defaultdict(list)
        for name, held in entries.items():
            if "name" in held and name not in self.entries:
                self._packages[held["name"]].append(posixpath.dirname(name))
        self._uses = {name: set(held.get("uses", ())) for name, held in self.entries.items()}
        self._own = {
            name: {held[0] for held in entry.get("defines", ()) if "." not in held[0]}
            for name, entry in self.entries.items()
        }
        self._directives: dict[str, list[tuple]] = {}
        self._library: dict[str, str] = {}
        """The file that others import, for each of its parts."""
        for name, held in self.entries.items():
            self._directives[name] = found = []
            for word, path, line, shown, hidden, prefix in held.get("imports", ()):
                target = self._target(name, path)
                if target is None or target == name:
                    continue
                found.append((word, target, line, shown, hidden, prefix, path))
                if word == "part":
                    self._library.setdefault(target, name)
        self._parts: dict[str, list[str]] = defaultdict(list)
        for part, library in self._library.items():
            self._parts[library].append(part)
        self._gives = self._given()

    def _target(self, importer: str, path: str) -> str | None:
        """The file that [path], as an import writes it, is in this repository."""
        if path.startswith("package:"):
            name, _, inner = path.removeprefix("package:").partition("/")
            folder = self._folder_of(importer, name)
            return None if folder is None else self._file(posixpath.join(folder, "lib", inner))
        if ":" in path:
            return None
        return self._file(posixpath.join(posixpath.dirname(importer), path))

    def _file(self, path: str) -> str | None:
        path = posixpath.normpath(path)
        return path if path in self.entries else None

    def _folder_of(self, importer: str, name: str) -> str | None:
        """The folder of the package [name]: the importer's own, or the only one of that name."""
        folders = self._packages.get(name, ())
        for folder in folders:
            if not folder or importer.startswith(folder + "/"):
                return folder
        return folders[0] if len(folders) == 1 else None

    def _all_of(self, library: str) -> set[str]:
        """The names that the files of [library] define, the private ones included."""
        return self._own[library].union(*(self._own[part] for part in self._parts[library]))

    def _given(self) -> dict[str, set[str]]:
        """The names that each library gives to what imports it, its exports' included."""
        gives = {
            name: {held for held in self._all_of(name) if held[0] != "_"} for name in self.entries
        }
        exporting = {
            name: [held for held in found if held[0] == "export"]
            for name, found in self._directives.items()
        }
        waiting = [name for name, found in exporting.items() if found]
        givers: dict[str, set[str]] = defaultdict(set)
        for name in waiting:
            for held in exporting[name]:
                givers[held[1]].add(name)
        while waiting:
            name = waiting.pop()
            before = len(gives[name])
            for _, target, _, shown, hidden, _, _ in exporting[name]:
                gives[name] |= _filtered(gives[target], shown, hidden)
            if len(gives[name]) > before:
                waiting += givers[name]
        return gives

    def _used(self, user: str, names: set[str], prefix: str | None) -> list[str]:
        """Those of [names] that the file [user] reads, each written after [prefix] if there is
        one."""
        uses = self._uses[user]
        if prefix is not None:
            return sorted(name for name in names if f"{prefix}.{name}" in uses)
        if len(names) > len(uses):
            return sorted(name for name in uses if name in names)
        return sorted(name for name in names if name in uses)

    def edges(self) -> list[Edge]:
        edges: list[Edge] = []
        for name in sorted(self.entries):
            library = self._library.get(name, name)
            own = self._all_of(library)
            if library != name:
                line = self.entries[name].get("part of") or 1
                mates = [library, *(part for part in self._parts[library] if part != name)]
                for mate in mates:
                    used = self._used(name, self._own[mate], None)
                    if used or mate == library:
                        edges.append(Edge(name, mate, line, tuple(used), mate, None, ()))
            for held in self._directives[library]:
                word, target, line, shown, hidden, prefix, path = held
                if word == "part":
                    if library == name:
                        names = self._own[target]
                        used = self._used(name, names, None)
                        passes = tuple((given, given) for given in sorted(names))
                        edges.append(Edge(name, target, line, tuple(used), path, None, passes))
                    continue
                names = _filtered(self._gives[self._library.get(target, target)], shown, hidden)
                if word == "export":
                    if library == name:
                        given = tuple(sorted(names))
                        passes = tuple((held, held) for held in given)
                        edges.append(Edge(name, target, line, given, path, None, passes))
                    continue
                names = names if prefix else names - own
                used = self._used(name, names, prefix)
                used += self._extending(name, names - set(used))
                if library == name:
                    used = sorted({*used, *(names & set(shown or ()))})
                elif not used:
                    continue
                else:
                    line = self.entries[name].get("part of") or 1
                edges.append(Edge(name, target, line, tuple(used), path, None, ()))
        return edges

    def _extending(self, user: str, names: set[str]) -> list[str]:
        """The extensions among [names] of which [user] reads something they add."""
        if not hasattr(self, "_adds"):
            self._adds: dict[str, set[str]] = defaultdict(set)
            for held in self.entries.values():
                for name, members in held.get("extends", {}).items():
                    self._adds[name].update(f".{member}" for member in members)
        uses = self._uses[user]
        return sorted(
            name for name in self._adds.keys() & names if not self._adds[name].isdisjoint(uses)
        )


def _filtered(names: set[str], shown: list[str] | None, hidden: list[str]) -> set[str]:
    """Those of [names] that an import takes which shows, or hides, some."""
    if shown is not None:
        names = names & set(shown)
    return names - set(hidden)


def given(entry: dict, name: str) -> list[str]:
    return [name]


def in_star(entry: dict, name: str) -> bool:
    return False


def is_test(path: str) -> bool:
    *folders, name = path.split("/")
    if "lib" in folders:
        # What a package gives others is there: `lib/shop_test.dart` helps them with their tests.
        folders, name = folders[: folders.index("lib")], ""
    return name.endswith("_test.dart") or not {"test", "integration_test"}.isdisjoint(folders)


def test_count(entry: dict) -> int:
    """How many tests are written with ``test(...)`` or ``testWidgets(...)``."""
    return entry.get("tests", 0)
