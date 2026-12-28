"""What Swift files define, import and use, and which file each name comes from.

The files of a module see each other's names without an import, whatever folder they are in, and a
file that imports the module sees all that it gives, so a name is looked for in a module and not
in a file.
"""

from __future__ import annotations

import posixpath
import re
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

from atlasx.javascript import _generated
from atlasx.reader import HOLDS_NAMES, Edge
from atlasx.scanner import (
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

_NAMES = r"`[^`\n]+`|(?!\d)\w[\w$]*"
_SIGNS = r"->|\.\.\.|\.\.<|\?\?|&&|\|\||[=!]==?|<=|[-+*/%&|^]=|[^\w\s'\"`]"
_OPENING = re.compile(r"(#*)(\"\"\"(?=[ \t]*\n)|\"|/)")
_ENDS_A_VALUE = frozenset({")", "]", "}", ">", "?", "!", '"', "..."})


def _text(tokens: Tokens, at: int) -> int:
    """Read the text that starts at [at] and may hold code, ``"\\(order.total)"``, or a pattern
    between slashes."""
    opening = _OPENING.match(tokens.text, at)
    signs, quote = opening.groups()
    if quote == "/":
        return _pattern(tokens, at, signs)
    text = tokens.text
    opens = tokens.add(SIGN, '"', at, opening.end())
    end = opening.end()
    closes, code, several = quote + signs, f"\\{signs}(", len(quote) > 1
    step = _STEPS[bool(signs), several]
    while True:
        start = end
        while True:
            end = step.match(text, end).end()
            if end >= len(text) or (text[end] == "\n" and not several):
                raise tokens.unreadable(at, "a quote is never closed")
            if text.startswith(closes, end) or text.startswith(code, end):
                break
            end += 1 if signs or text[end] != "\\" else 2
        tokens.add(TEXT, text[start:end], start, end)
        if text.startswith(closes, end):
            while several and text.startswith('"', end + 3) and not signs:
                end += 1
            tokens.pair(opens, tokens.add(SIGN, '"', end, end + len(closes)))
            return end + len(closes)
        end = tokens.held(end, end + len(code), "\\(")


_STEPS = {
    (False, False): re.compile(r"[^\\\"\n]*+"),
    (False, True): re.compile(r"[^\\\"]*+"),
    (True, False): re.compile(r"[^\\\"\n]*+"),
    (True, True): re.compile(r"[^\\\"]*+"),
}
"""What a text is made of up to the next place where it may end or hold code, by whether signs
stand around it, and whether it may go over several lines."""
_SHORT_PATTERN = re.compile(
    r"/(?![ \t/*])(?:[^\\/\n\[]|\\[^\n]|\[(?:[^\]\\\n]|\\[^\n])*+\])++(?<![ \t])/"
)
_LONGEST = 400
"""How long a pattern on one line may be: a row of slashes is not read to its end for each."""


def _pattern(tokens: Tokens, at: int, signs: str) -> int:
    """Read the ``/`` at [at]: a pattern when one can stand there, and a sign when not."""
    if signs:
        end = tokens.text.find(f"/{signs}", at + len(signs) + 1)
        if end < 0:
            raise tokens.unreadable(at, "a quote is never closed")
        end += 1 + len(signs)
        tokens.add(VALUE, "", at, end)
        return end
    kind = tokens.kinds[-1] if tokens.kinds else SIGN
    word = tokens.words[-1] if tokens.words else ""
    found = None
    if word in _BEFORE_A_VALUE if kind == NAME else kind == SIGN and word not in _ENDS_A_VALUE:
        found = _SHORT_PATTERN.match(tokens.text, at, at + _LONGEST)
    if found is None:
        tokens.add(SIGN, "/", at, at + 1)
        return at + 1
    tokens.add(VALUE, "", at, found.end())
    return found.end()


_BEFORE_A_VALUE = frozenset({"await", "case", "in", "return", "try", "where"})

_SYNTAX = syntax(
    names=_NAMES,
    signs=_SIGNS,
    texts=r"(?!)",
    values=r"0[xXbBoO][\w.]+(?:(?<=[pP])[-+]\w+)?|\d\w*(?:\.\d\w*)?(?:(?<=[eE])[-+]\d\w*)?",
    quotes=r"(?<!#)#*+\"|(?<!#)#++/|/(?![*/=])",
    text=_text,
)
_CONDITION = re.compile(r"^[ \t]*#(?:if|elseif|else|endif)\b(?:[^\n/]|/(?!/))*", re.MULTILINE)
"""What says for which build the lines after it are: each of its branches is whole code."""

_MODIFIERS = frozenset(
    {"async", "borrowing", "consuming", "convenience", "distributed", "dynamic", "fileprivate"}
    | {"final", "indirect", "infix", "internal", "isolated", "lazy", "mutating", "nonisolated"}
    | {"nonmutating", "open", "optional", "override", "package", "postfix", "prefix", "private"}
    | {"public", "required", "static", "unowned", "weak"}
)
_KEYWORDS = frozenset(
    {"Any", "Self", "_", "as", "break", "case", "catch", "class", "continue", "default", "defer"}
    | {"deinit", "do", "else", "enum", "extension", "fallthrough", "false", "for", "func", "guard"}
    | {"if", "import", "in", "init", "inout", "internal", "is", "let", "nil", "operator"}
    | {"private", "protocol", "public", "repeat", "return", "self", "static", "struct"}
    | {"subscript", "super", "switch", "throw", "true", "try", "typealias", "var", "where"}
    | {"while"}
)
"""The words that can name nothing."""
_ASIDE = _MODIFIERS | {"any", "await", "each", "rethrows", "sending", "some", "throws"}
"""The words that mean something before another, and are names elsewhere."""
_TYPES = {
    **{word: word for word in ("actor", "class", "enum", "protocol", "struct")},
    "extension": "",
}
_NEVER_IN_A_TYPE = frozenset({";", "=", "==", "!=", "&&", "||", "+", "-", "*", "/", "{", '"'})
_GOES_ON = frozenset({"where", "in", "as", "is", "else", "inout"})
_HEADS = frozenset({"catch", "for", "guard", "if", "switch", "while"})
_ACCESSORS = frozenset({"get", "set", "willSet", "didSet", "_read", "_modify", "read", "modify"})
"""How a property is read and set, in the braces after it."""
_COMMON = frozenset(
    {"add", "append", "bounds", "cancel", "close", "compactMap", "contains", "count", "data"}
    | {"decode", "description", "encode", "filter", "first", "flatMap", "forEach", "frame", "get"}
    | {"hash", "id", "index", "insert", "isEmpty", "joined", "key", "keys", "last", "load", "map"}
    | {"name", "open", "read", "reduce", "remove", "resume", "reversed", "run", "send", "set"}
    | {"size", "sort", "sorted", "split", "start", "stop", "store", "string", "type", "update"}
    | {"value", "values", "write"}
)
"""What a value of nearly any type may have itself."""


class _File(Reading):
    """What one Swift file defines, imports and uses."""

    def __init__(self, tokens: Tokens, script: bool, tested: bool, uses: bool = True) -> None:
        super().__init__(tokens)
        self.script = script
        self.tested = tested
        self.imports: list[tuple[str, str, bool, bool, int]] = []
        """``(module, the one name taken, whether as its tests see it, whether given on, line)``."""
        self.private: set[str] = set()
        self.public: set[str] = set()
        self.supers: dict[str, list[str]] = {}
        """What each type is written to be, by the last words of their names."""
        self.tests = 0
        self._aside: set[int] = set()
        self._handled: set[int] = set()
        """Each ``{`` that opens the body of a declaration, and no closure."""
        self._types_taken: list[tuple[int, int, int]] = []
        """Where a declaration takes types, from ``<`` to after ``>``, and where they hold to."""
        self._items(0, tokens.count, "", "")
        if not uses:
            return
        self._around_each = self.around()
        self._find_statements()
        self._locals()
        self._reads()

    def word(self, token: int) -> str:
        return self.words[token].strip("`")

    # Where a line ends what is said

    def _ends(self, token: int) -> bool:
        """Whether what is before [token] is over, as it is the first on its line and nothing
        before it goes on over the end of the line."""
        if self.sign(token, ";"):
            return True
        if not self.tokens.fresh(token) or not token:
            return False
        before = token - 1
        if self.kinds[before] == SIGN and self.words[before] not in _ENDS_A_VALUE:
            # var day: Date?? is over, and "found ??" is not.
            return self.words[before] == "??" and self.tokens.touches(before)
        return not self.is_name(before, *_GOES_ON)

    def _after_annotations(self, token: int) -> int:
        while self.sign(token, "@"):
            token += 1
            while self.kinds[token] == NAME and self.sign(token + 1, "."):
                token += 2
            token += 1
            if self.sign(token, "<"):
                token = self.angles(token, _NEVER_IN_A_TYPE) or token
            if self.sign(token, "(") and self.tokens.touches(token):
                token = self.tokens.after(token)
        return token

    def _after_modifiers(self, token: int) -> tuple[int, set[str]]:
        """The token after the annotations and modifiers at [token], and the modifiers."""
        found: set[str] = set()
        while True:
            token = self._after_annotations(token)
            after = token + 1
            if self.is_name(token, *_MODIFIERS):
                if self.sign(after, "(") and self.tokens.touches(after):
                    # private(set) var, unowned(unsafe) let
                    after = self.tokens.after(after)
                    if self.is_name(after - 2, "set"):
                        token = after
                        continue
            elif not (self.is_name(token, "class") and self._declares_a_member(after)):
                return token, found
            if self.kinds[after] != NAME and not self.sign(after, "@"):
                return token, found
            found.add(self.words[token])
            token = after

    def _declares_a_member(self, token: int) -> bool:
        """Whether a ``class`` before [token] says that a member is the type's own."""
        return self.is_name(token, "func", "var", "let", "subscript") or (
            self.is_name(token, *_MODIFIERS) and self.kinds[token + 1] == NAME
        )

    def _declares(self, token: int) -> bool:
        """Whether a declaration starts at [token]."""
        if self.sign(token, "@"):
            return True
        token, _ = self._after_modifiers(token)
        if self.sign(token, "#"):
            return self.kinds[token + 1] == NAME
        if self.kinds[token] != NAME:
            return False
        word, after = self.words[token], token + 1
        if word in ("import", "typealias", "associatedtype", "precedencegroup", "extension"):
            return self.kinds[after] == NAME or self.sign(after, "[", "@")
        if word in _TYPES or word == "macro":
            return self.kinds[after] == NAME and not self.is_name(after, "in", "as", "is")
        if word in ("func", "case", "operator"):
            return True
        if word in ("var", "let"):
            return self.kinds[after] == NAME or self.sign(after, "(")
        if word in ("init", "subscript"):
            return self.sign(after, "(", "<") or (word == "init" and self.sign(after, "?", "!"))
        return word == "deinit" and self.sign(after, "{")

    def _over(self, token: int, end: int) -> int:
        """The end of the value that starts at [token]: where the next declaration starts."""
        while token < end and not self.sign(token, ";"):
            if self._ends(token) and self._declares(token):
                break
            token = self.tokens.after(token)
        return min(token, end)

    # Declarations

    def _items(self, token: int, end: int, owner: str, kind: str) -> None:
        """Read the declarations from [token] to [end], members when there is an [owner]."""
        while token < end:
            if self.sign(token, ";"):
                token += 1
            elif self._declares(token):
                token = self._item(token, end, owner, kind)
            elif self.script and not owner:
                # A script holds statements beside what it declares.
                token = self.tokens.after(token)
            else:
                raise self.not_read(token)

    def _name(self, owner: str, token: int, kind: str) -> str:
        """Note what is declared at [token]; its qualified name."""
        if self.kinds[token] != NAME:
            raise self.not_read(token)
        self.declared.add(token)
        word = self.word(token)
        name = f"{owner}.{word}" if owner else word
        if _WORD.fullmatch(word) and (word not in _KEYWORDS or self.words[token] != word):
            self.define(name, kind, token)
        return name

    def _item(self, token: int, end: int, owner: str, within: str) -> int:
        """Read the declaration at [token]; the token after it."""
        start = token
        token, modifiers = self._after_modifiers(token)
        if self.sign(token, "#"):
            # A macro that stands by itself: #Preview { ... }
            return self._over(token + 1, end)
        word, after = self.words[token], token + 1
        first = len(self.defines)
        if word == "import":
            return self._import(start, after)
        if word in _TYPES:
            token = self._type(token, end, owner, modifiers)
        elif word == "func":
            token = self._function(start, after, end, owner)
        elif word in ("var", "let"):
            token = self._property(after, end, owner, word)
        elif word == "case":
            if within != "enum":
                raise self.not_read(token)
            token = self._cases(after, end, owner)
        elif word in ("typealias", "associatedtype"):
            self._name(owner, after, "type")
            self._takes_types(after + 1, end)
            token = self._over(after + 1, end)
        elif word == "macro":
            self._name(owner, after, "macro")
            at = self._takes_types(after + 1, end)
            token = self._taking(at, end) if self.sign(at, "(") else at
            token = self._over(token, end)
        elif word in ("operator", "precedencegroup"):
            token = after + 1
            while token < end and not self._ends(token):
                token = self.tokens.after(token)
            self._aside.update(range(start, token))
        elif word == "deinit":
            self._handled.add(after)
            token = self.tokens.after(after)
        else:
            after += self.sign(after, "?", "!")
            token = self._taking(after, end)
        if not owner:
            # What is said of an extension is of what it adds, not of the type.
            names = {name for name, _, _ in self.defines[first:] if "." not in name}
            if not modifiers.isdisjoint({"private", "fileprivate"}):
                self.private |= names
            elif not modifiers.isdisjoint({"public", "open", "package"}):
                self.public |= names
        return token

    def _import(self, start: int, token: int) -> int:
        """Read the import that starts at [start] and says at [token] what it takes."""
        line = self.tokens.line_of(token)
        marks = {self.words[at] for at in range(start, token)}
        kinds = ("struct", "class", "enum", "protocol", "typealias", "func", "let", "var", "actor")
        one = self.is_name(token, *kinds) and self.kinds[token + 1] == NAME
        token += one
        path = [self.word(token)]
        token += 1
        while self.sign(token, "."):
            path.append(self.word(token + 1))
            token += 2
        name = path[-1] if one else ""
        given_on = not marks.isdisjoint({"_exported", "public"})
        self.imports.append((path[0], name, "testable" in marks, given_on, line))
        self._aside.update(range(start, token))
        return token

    def _takes_types(self, token: int, end: int) -> int:
        """Note the types that a declaration takes at [token]; the token after them."""
        if not self.sign(token, "<"):
            return token
        closed = self.angles(token, _NEVER_IN_A_TYPE)
        if closed is None:
            raise self.not_read(token)
        self._types_taken.append((token, closed, end))
        return closed

    def _to_body(self, at: int, end: int) -> int:
        """The ``{`` of the declaration that goes on at [at], or where it ends without one."""
        while at < end and not self.sign(at, "{", ";"):
            if self._ends(at) and (self._declares(at) or at in self.tokens.opening):
                break
            closed = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
            at = closed or self.tokens.after(at)
        return min(at, end)

    def _type(self, token: int, end: int, owner: str, modifiers: set[str]) -> int:
        """Read the type, or the extension of one, at [token]."""
        kind, at = _TYPES[self.words[token]], token + 1
        if kind:
            name = self._name(owner, at, kind)
            at += 1
        else:
            at = self._after_annotations(at)
            parts = []
            while self.kinds[at] == NAME:
                parts.append(self.word(at))
                at += 1
                if self.sign(at, "<"):
                    at = self.angles(at, _NEVER_IN_A_TYPE) or at
                if not self.sign(at, "."):
                    break
                at += 1
            name = ".".join(parts)
        started, taken = at, len(self._types_taken)
        at = self._takes_types(at, end)
        opens = self._to_body(at, end)
        if not self.sign(opens, "{"):
            raise self.not_read(opens)
        supers = self.supers.setdefault(name.rpartition(".")[2], [])
        if self.sign(at, ":"):
            for held in range(at + 1, opens):
                if self.is_name(held, "where"):
                    break
                if self.kinds[held] == NAME and not self.sign(held + 1, "."):
                    supers.append(self.word(held))
        self._handled.add(opens)
        last = self.tokens.closing[opens]
        if taken < len(self._types_taken):
            self._types_taken[taken] = (*self._types_taken[taken][:2], last)
        before = len(self.defines)
        if not name:
            # extension [Order] { ... } says nothing that a doc can name.
            self._items(opens + 1, last, "", "extension")
            for held_name, _, _ in self.defines[before:]:
                self._seen.discard(held_name)
            del self.defines[before:]
            return last + 1
        self._items(opens + 1, last, name, kind)
        depth = name.count(".") + 1
        for held_name, _, _ in self.defines[before:]:
            parts = held_name.split(".")
            if len(parts) == depth + 1:
                self.scopes.add(parts[-1], started, last, True)
        return last + 1

    def _cases(self, at: int, end: int, owner: str) -> int:
        while True:
            self._name(owner, at, "case")
            at += 1
            if self.sign(at, "("):
                at = self.tokens.after(at)
            if self.sign(at, "="):
                at += 1
                while at < end and not self.sign(at, ",", ";") and not self._ends(at):
                    at = self.tokens.after(at)
            if not self.sign(at, ","):
                return at
            at += 1

    def _next_part(self, at: int, closes: int) -> int:
        """What comes after the next comma, before [closes]."""
        while at < closes and not self.sign(at, ","):
            closed = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
            at = closed or self.tokens.after(at)
        return at + 1

    def _parameters(self, opens: int) -> Iterator[int]:
        """The names that what is in the bracket at [opens] takes; a label for the caller before
        one is noted as no use."""
        at, closes = opens + 1, self.tokens.closing[opens]
        while at < closes:
            at = self._after_annotations(at)
            if self.kinds[at] == NAME and self.kinds[at + 1] == NAME and self.sign(at + 2, ":"):
                self.declared.add(at)
                at += 1
            if self.kinds[at] == NAME and self.sign(at + 1, ":", ",", ")"):
                yield at
            at = self._next_part(at, closes)

    def _function(self, start: int, at: int, end: int, owner: str) -> int:
        """Read the function whose name is at [at]."""
        if self.kinds[at] == NAME:
            self._name(owner, at, "method" if owner else "function")
            self._count_test(start, at, bool(owner))
            at += 1
        else:
            # An operator, which no doc can name.
            while self.kinds[at] in (SIGN, VALUE) and not self.sign(at, "("):
                at += 1
                if self.sign(at, "<") and self.angles(at, _NEVER_IN_A_TYPE) is not None:
                    break
        return self._taking(at, end)

    def _count_test(self, start: int, name: int, member: bool) -> None:
        marked = any(
            self.is_name(at, "Test") and self.sign(at - 1, "@", ".") for at in range(start, name)
        )
        plain = member and self.tested and self.word(name).startswith("test")
        self.tests += marked or (plain and self.sign(name + 1, "(") and self.sign(name + 2, ")"))

    def _taking(self, at: int, end: int) -> int:
        """Read what a function takes, at [at], and what it does; the token after it."""
        started, taken = at, len(self._types_taken)
        at = self._takes_types(at, end)
        if not self.sign(at, "("):
            raise self.not_read(at)
        takes = at
        at = self._to_body(self.tokens.after(at), end)
        last = after = at
        if self.sign(at, "{"):
            self._handled.add(at)
            last = self.tokens.closing[at]
            after = last + 1
        for name in self._parameters(takes):
            self.declared.add(name)
            self.scopes.add(self.word(name), takes, last)
        if taken < len(self._types_taken) and started < takes:
            self._types_taken[taken] = (*self._types_taken[taken][:2], last)
        return after

    def _property(self, at: int, end: int, owner: str, word: str) -> int:
        """Read what the ``var`` or ``let`` before [at] declares."""
        kind = "property" if owner else "constant" if word == "let" else "variable"
        while True:
            if self.sign(at, "("):
                for name in self._pattern_names(at):
                    self._name(owner, name, kind)
                at = self.tokens.after(at)
            else:
                self._name(owner, at, kind)
                at += 1
            if self.sign(at, ":"):
                while at < end and not self.sign(at, "=", ",", "{", ";"):
                    if self._ends(at) and self._declares(at):
                        break
                    closed = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
                    at = closed or self.tokens.after(at)
            while at < end and not self.sign(at, ",", ";"):
                if self._ends(at) and self._declares(at):
                    break
                if self.sign(at, "{"):
                    self._accessors(at)
                closed = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
                at = closed or self.tokens.after(at)
            if at >= end or not self.sign(at, ","):
                return min(at, end)
            at += 1

    def _accessors(self, opens: int) -> None:
        """Note the ``{`` at [opens], after a property, and what it holds when a property is read
        and set there."""
        at = self._after_annotations(opens + 1)
        at, _ = self._after_modifiers(at)
        if not self.is_name(at, *_ACCESSORS) or self.sign(at + 1, ".", "="):
            return
        self._handled.add(opens)
        closes = self.tokens.closing[opens]
        at = opens + 1
        while at < closes:
            at, _ = self._after_modifiers(at)
            if not self.is_name(at, *_ACCESSORS):
                at = self.tokens.after(at)
                continue
            self._aside.add(at)
            after = at + 1
            name = None
            if self.sign(after, "("):
                name, after = after + 1, self.tokens.after(after)
            while self.is_name(after, "async", "throws"):
                after += 1
            if self.sign(after, "{"):
                self._handled.add(after)
                last = self.tokens.closing[after]
                for word in ("newValue", "oldValue"):
                    self.scopes.add(word, after, last)
                if name is not None and self.kinds[name] == NAME:
                    self.declared.add(name)
                    self.scopes.add(self.word(name), after, last)
                after = last + 1
            at = after

    # Names that a function declares for itself

    def _pattern_names(self, at: int) -> Iterator[int]:
        """The names that the pattern at [at] gives to what it takes apart: ``(a, b)``, or
        ``.paid(on: day)``."""
        last = self.tokens.after(at)
        while self.sign(last, "(", ".", "?") or (
            self.sign(last - 1, ".") and self.kinds[last] == NAME
        ):
            last = self.tokens.after(last)
        for token in range(at, last):
            if self.kinds[token] != NAME or self.words[token] in _KEYWORDS:
                continue
            if self.sign(token - 1, ".") or self.sign(token + 1, "(", ".", ":"):
                continue
            yield token

    def _find_statements(self) -> None:
        """Note where each statement ends, and the block of each ``if``, ``for`` and the like."""
        count = self.tokens.count
        self._statement: list[int] = [0] * (count + 1)
        """The end of the statement that each token is in."""
        self._comma: list[int] = [0] * (count + 1)
        """The next comma, or block, or end of a bracket, from each token on."""
        self._block: list[int] = [0] * (count + 1)
        """The next ``{``, or what stops it, from each token on."""
        self._colon: list[int] = [0] * (count + 1)
        self._next: list[int] = [0] * (count + 1)
        """The next ``case`` or ``default``, or the end of the bracket, from each token on."""
        for token in range(count, -1, -1):
            if token == count or token in self.tokens.opening:
                self._comma[token] = self._block[token] = self._colon[token] = token
                self._statement[token] = self._next[token] = token
                continue
            after = self.tokens.after(token)
            ends = after == count or after in self.tokens.opening or self._ends_a_line(after)
            self._statement[token] = after if ends else self._statement[after]
            opens = self.sign(token, "{")
            self._block[token] = token if opens else self._block[after]
            stops = opens or self.sign(token, ",") or self.is_name(token, "else")
            self._comma[token] = token if stops else self._comma[after]
            self._colon[token] = token if self.sign(token, ":") else self._colon[after]
            case = self.is_name(token, "case", "default") and not self.sign(token - 1, ".")
            self._next[token] = token if case else self._next[after]
        self._head: dict[int, int] = {}
        """The ``if``, ``case`` or the like that each ``let`` or ``var`` stands in the head of."""
        stack: list[int | None] = [None]
        for token in range(count):
            head = stack[-1]
            if token in self.tokens.opening:
                stack.pop()
                continue
            if self.sign(token, "{") and head is not None:
                stack[-1] = head = None
            elif self.kinds[token] == NAME and not self.sign(token - 1, "."):
                word = self.words[token]
                if word in _HEADS or (word == "case" and head is None):
                    stack[-1] = token
                elif word in ("let", "var") and head is not None:
                    self._head[token] = head
            elif head is not None and self.sign(token, ":") and self.is_name(head, "case"):
                stack[-1] = None
            if token in self.tokens.closing:
                stack.append(None if self.sign(token, "{", "\\(") else head)

    def _ends_a_line(self, token: int) -> bool:
        """Whether a statement in a function ends before [token]."""
        if not self._ends(token):
            return False
        if self.sign(token, ".", "?", "&&", "||", "??", "==", "!=", "+", "-", "*", ":", "=", ","):
            return False
        return not self.is_name(token, "else", "as", "is", "where", "in", "catch")

    def _declare(self, token: int, first: int, last: int) -> None:
        self.declared.add(token)
        self.scopes.add(self.word(token), first, last)

    def _end_around(self, token: int) -> int:
        around = self._around_each[token]
        return self.tokens.count if around is None else self.tokens.closing[around]

    def _locals(self) -> None:
        for opens, closes, last in self._types_taken:
            at = opens + 1
            while at < closes - 1:
                at += self.is_name(at, "each", "let")
                if self.kinds[at] == NAME:
                    self._declare(at, opens, last)
                at = self._next_part(at, closes - 1)
        for token in range(self.tokens.count):
            if self.sign(token, "{") and token not in self._handled:
                self._closure(token)
            if self.kinds[token] != NAME or token in self._aside or self.sign(token - 1, "."):
                continue
            word, after = self.words[token], token + 1
            if word in ("let", "var") and after not in self.declared:
                self._local(token)
            elif word == "for":
                self._loop(token)
            elif word == "catch":
                opens = self._block[token]
                if self.sign(opens, "{"):
                    self.scopes.add("error", opens, self.tokens.closing[opens])
            elif word == "func" and self.kinds[after] == NAME and after not in self.declared:
                self._declare(after, *self._reach(token))
                self._inner(after + 1)
            elif word in _TYPES or word == "typealias":
                inner = self.kinds[after] == NAME and after not in self.declared
                if inner and self._declares(token) and word != "extension":
                    self._declare(after, *self._reach(token))
            elif word in ("init", "subscript") and self.sign(after, "("):
                self._inner(after)

    def _reach(self, token: int) -> tuple[int, int]:
        """Where a name declared at [token] in a function can be used."""
        around = self._around_each[token]
        return (0 if around is None else around), self._end_around(token)

    def _inner(self, at: int) -> None:
        """Note what the function that takes what is at [at], in another, declares."""
        if self.sign(at, "<"):
            closed = self.angles(at, _NEVER_IN_A_TYPE)
            if closed is None:
                return
            for held in range(at + 1, closed):
                if self.kinds[held] == NAME and self.sign(held - 1, "<", ","):
                    self._declare(held, at, self._statement[closed])
            at = closed
        if not self.sign(at, "(") or at + 1 in self.declared:
            return
        opens = self._block[at]
        if not self.sign(opens, "{"):
            return
        self._handled.add(opens)
        for name in self._parameters(at):
            self._declare(name, at, self.tokens.closing[opens])

    def _local(self, token: int) -> None:
        """Note what the ``let`` or ``var`` at [token], in a function, declares."""
        at = token + 1
        head = self._head.get(token)
        around = self._end_around(token)
        if head is not None and (
            self.is_name(token - 1, "case")
            or self._around_each[token] != self._around_each[head]
            or self.is_name(head, "case", "catch")
        ):
            # if case let .paid(day) = state, or case .paid(let day):
            first, last = token, self._held_to(head, token)
            for name in self._pattern_names(at):
                self._declare(name, first, last)
            return
        if head is None:
            first, last = self._statement[token], around
            while self.kinds[at] == NAME or self.sign(at, "("):
                for name in self._pattern_names(at) if self.sign(at, "(") else (at,):
                    self._declare(name, first, last)
                at = self._next_named(self.tokens.after(at), first)
            return
        # if let order = found, let day { ... }
        if self.kinds[at] != NAME:
            return
        first, last = self._comma[at], self._held_to(head, token)
        if self.sign(at + 1, "=", ":"):
            self.declared.add(at)
        self.scopes.add(self.word(at), first, last)

    def _next_named(self, at: int, end: int) -> int:
        """The next name that one ``let`` declares, after the value at [at]."""
        while at < end and not self.sign(at, ","):
            if self.is_name(at, "let", "var"):
                return self.tokens.count
            closed = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
            at = closed or self.tokens.after(at)
        if at < end and self.kinds[at + 1] == NAME and self.sign(at + 2, "=", ":", ","):
            return at + 1
        return self.tokens.count

    def _held_to(self, head: int, token: int) -> int:
        """Where a name that the head at [head] declares, at [token], holds to."""
        if self.is_name(head, "guard"):
            return self._end_around(head)
        if self.is_name(head, "case"):
            return self._next[self._colon[head]]
        opens = self._block[head]
        return self.tokens.closing[opens] if self.sign(opens, "{") else self._end_around(token)

    def _loop(self, token: int) -> None:
        """Note what the ``for`` at [token] declares."""
        at = token + 1
        while self.is_name(at, "try", "await"):
            at += 1
        opens = self._block[token]
        if self.is_name(at, "case", "let", "var") or not self.sign(opens, "{"):
            return
        # What it goes through is read before; what follows a "where" is not.
        goes = self.tokens.after(at)
        for held in range(goes, min(opens, goes + 200)):
            if self.is_name(held, "where") and self._around_each[held] == self._around_each[token]:
                opens = held
                break
        last = self.tokens.closing[self._block[token]]
        for name in self._pattern_names(at) if self.sign(at, "(") else (at,):
            if self.kinds[name] == NAME:
                self._declare(name, opens, last)

    def _closure(self, opens: int) -> None:
        """Note what the closure at [opens], if it is one, takes: ``{ [weak self] a, b in``."""
        at, closes = opens + 1, self.tokens.closing[opens]
        at = self._after_annotations(at)
        names = []
        if self.sign(at, "["):
            held, ends = at + 1, self.tokens.closing[at]
            while held < ends:
                while self.is_name(held, "weak", "unowned") or self.sign(held, "("):
                    held = self.tokens.after(held)
                if self.kinds[held] == NAME and self.sign(held + 1, "="):
                    names.append(held)
                held = self._next_part(held, ends)
            at = ends + 1
        if self.sign(at, "("):
            names += self._parameters(at)
            at = self.tokens.after(at)
        else:
            while self.kinds[at] == NAME and self.sign(at + 1, ","):
                names.append(at)
                at += 2
            if self.kinds[at] == NAME and not self.is_name(at, "in"):
                names.append(at)
                at += 1
        goes = at
        while at < closes and not self.is_name(at, "in"):
            # -> [Order] throws in
            if self._ends(at) or self.sign(at, "{", "=", ";") or at - goes > 60:
                return
            at = self.tokens.after(at)
        if at < closes:
            for name in names:
                self._declare(name, opens, closes)

    # Uses

    def _reads(self) -> None:
        """Read every token: the names used."""
        for token in range(self.tokens.count):
            if self.kinds[token] != NAME or token in self._aside or token in self.declared:
                continue
            word = self.word(token)
            if self.sign(token - 1, "."):
                self.uses.add(f".{word}")
                continue
            if self.words[token] in _KEYWORDS or self._is_aside(token):
                continue
            if self.sign(token + 1, ":") and self._is_label(token):
                self.uses.add(f".{word}")
                continue
            local = self.scopes.of(word, token)
            if local is not None:
                if local:
                    self.uses.add(f".{word}")
                continue
            self.uses.add(word)
            if self.sign(token + 1, ".") and self.kinds[token + 2] == NAME:
                self.uses.add(f"{word}.{self.word(token + 2)}")

    def _is_aside(self, token: int) -> bool:
        """Whether the word at [token], which may name something, says how the next is meant."""
        if not self.is_name(token, *_ASIDE):
            return False
        return self.is_name(token, "await", "throws") or (
            self.kinds[token + 1] == NAME and not self.tokens.fresh(token + 1)
        )

    def _is_label(self, token: int) -> bool:
        """Whether the name before a colon at [token] says which value a call is given, and is
        not the key of a dictionary."""
        around = self._around_each[token]
        if around is None or not self.tokens.touches(token + 1):
            return False
        if self.sign(around, "["):
            before = around - 1
            return self.tokens.touches(around) and (
                self.kinds[before] == NAME or self.sign(before, ")", "]", "?", "!")
            )
        return self.sign(around, "(")


# The language

SECTION = "swift"
LANGUAGES = {"Swift": (".swift",)}
ENDINGS = (".swift",)
SEPARATOR = "/"
UNSEEN = (
    "In Swift, a file that uses a member of a type without naming the type is not seen, nor is "
    "what Objective-C code or generated code uses."
)
UNIMPORTED = "without an import"
CAUTIOUS = True
SIGNS = (".", "#", "::")
TWICE = frozenset({"actor", "class", "enum", "function", "macro", "protocol", "struct", "type"})
FOLLOWED = True
_WORD = re.compile(r"\w+")
_PACKAGE_FILE = "Package.swift"


_NOT_BUILT = re.compile(r"(?:^|/)(?:Carthage|Pods|\.build|[^/]+\.docc)/")
"""The folders of code that others wrote, and of the steps that a tutorial shows."""


def _is_built(path: str) -> bool:
    return not _NOT_BUILT.search(path)


def _is_script(path: str) -> bool:
    """Whether the file [path] may hold statements outside every function."""
    return posixpath.basename(path) == "main.swift" or _is_package(path) or ".playground/" in path


def _is_package(path: str) -> bool:
    name = posixpath.basename(path)
    return name == _PACKAGE_FILE or (name.startswith("Package@") and name.endswith(".swift"))


def read(path: str, source: bytes, uses: bool = True) -> _File:
    """What the file [path], whose bytes are [source], holds, the names it [uses] too or not.
    Raises Unreadable or LeftOut."""
    if not _is_built(path):
        raise LeftOut("vendored")
    text = _CONDITION.sub(lambda found: " " * len(found.group()), decoded(source))
    tokens = Tokens(text, _SYNTAX)
    if _generated(text[: tokens.starts[0]]):
        raise LeftOut("generated")
    script = _is_script(path) or text.startswith("#!")
    try:
        return _File(tokens, script, is_test(path), uses)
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
"""What a line holds that may define a name which no file has: an attribute, which may be a macro
that writes code."""
_ATTRIBUTE = re.compile(r"^\s*@([\w.]+)([^\n]*(?:\n(?!--)[^\n]*){0,3})", re.MULTILINE)
_MARKED = re.compile(r"\b(?:actor|class|enum|extension|func|let|protocol|struct|var)\s+(\w+)")
_MAKES_NOTHING = frozenset(
    {"Binding", "Environment", "EnvironmentObject", "FetchRequest", "FocusState", "IBAction"}
    | {"IBDesignable", "IBInspectable", "IBOutlet", "MainActor", "NSManaged", "ObservedObject"}
    | {"Published", "Sendable", "State", "StateObject", "Suite", "Test", "UIApplicationMain"}
    | {"ViewBuilder", "autoclosure", "available", "backDeployed", "discardableResult"}
    | {"dynamicCallable", "dynamicMemberLookup", "escaping", "frozen", "globalActor", "inlinable"}
    | {"inline", "main", "objc", "objcMembers", "preconcurrency", "propertyWrapper"}
    | {"resultBuilder", "testable", "unchecked", "usableFromInline", "warn_unqualified_access"}
    | {"_disfavoredOverload", "_exported", "_implementationOnly", "_spi", "nonobjc", "GestureState"}
)
"""The attributes that write no code."""


def given_on(text: str) -> set[str]:
    """The attributes in [text], lines of code, that may write code, each with the name of what it
    marks."""
    return {
        f"@{mark} {name}"
        for mark, after in _ATTRIBUTE.findall(text)
        if mark.rpartition(".")[2] not in _MAKES_NOTHING
        for name in _MARKED.findall(after)[:1]
    }


def prefixes(path: str) -> frozenset[str]:
    """What can come before a name defined in the file at [path]: the folders it is in, as the
    folder of a module is mostly called so."""
    return tails(path.split("/")[:-1])


def called(root: Path, path: str, source: bytes) -> frozenset[str]:
    """What else can come before a name of the file at [path]: the module that the
    ``Package.swift`` above it says it is in."""
    folder = posixpath.dirname(path)
    while True:
        try:
            text = (root / folder / _PACKAGE_FILE).read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            if not folder:
                return frozenset()
            folder = posixpath.dirname(folder)
            continue
        module = _module_in(posixpath.relpath(path, folder or "."), _targets(text))
        return frozenset({module}) if module else frozenset()


_TARGET = re.compile(r"\.\w*[tT]arget\s*\(|\.(?:macro|plugin)\s*\(")
_TARGET_NAME = re.compile(r"\s*name:\s*\"([^\"\\\n]+)\"")
_TARGET_PATH = re.compile(r"\bpath:\s*\"([^\"\\\n]+)\"")


def _targets(text: str) -> list[list[str]]:
    """``[name, folder]`` for each module that [text], a ``Package.swift``, lists; the folder is
    empty when the text gives none."""
    found = []
    starts = list(_TARGET.finditer(text))
    for target in starts:
        name = _TARGET_NAME.match(text, target.end())
        if name is None:
            continue
        # Its own path stands before the next target, but for those it says it needs.
        depth, at, folder = 1, target.end(), ""
        for sign in re.compile(r"[()]|\bpath:\s*\"[^\"\\\n]+\"").finditer(text, at):
            if sign.group() == "(":
                depth += 1
            elif sign.group() == ")":
                depth -= 1
                if not depth:
                    break
            elif depth == 1:
                folder = _TARGET_PATH.match(sign.group()).group(1)
        found.append([name.group(1), posixpath.normpath(folder) if folder else ""])
    return found


_SOURCES = frozenset({"Plugins", "Source", "Sources", "Tests", "src", "srcs"})


def _module_in(path: str, targets: list[list[str]]) -> str:
    """The module that the file at [path], from the folder of a package with these [targets], is
    in; empty when none is told."""
    held = [
        (len(folder), name)
        for name, folder in targets
        if folder and (path.startswith(f"{folder}/") or folder == ".")
    ]
    if held:
        return max(held)[1].replace("-", "_")
    first, _, rest = path.partition("/")
    if first in _SOURCES and "/" in rest:
        return rest.partition("/")[0].replace("-", "_")
    plain = {name for name, folder in targets if not folder}
    return plain.pop().replace("-", "_") if first in _SOURCES and len(plain) == 1 else ""


# The atlas: one file


def indexed(path: str) -> bool:
    return path.endswith(ENDINGS) and _is_built(path)


def entry(path: str, source: bytes) -> dict:
    """What the file [path], whose bytes are [source], defines, imports and uses; of a
    ``Package.swift``, the modules it lists too."""
    try:
        file = read(path, source)
    except LeftOut as why:
        return {"left out": str(why)}
    except Unreadable as error:
        return {"error": str(error)}
    found = {
        "defines": sorted([list(found) for found in file.defines], key=lambda item: item[2]),
        "imports": [list(found) for found in file.imports],
        "private": sorted(file.private),
        "public": sorted(file.public),
        "supers": file.supers,
        "tests": file.tests,
        "uses": sorted(file.uses),
    }
    if posixpath.basename(path) == _PACKAGE_FILE:
        found["targets"] = _targets(source.decode("utf-8", "replace"))
    return found


# The atlas: the files together


def link(entries: dict[str, dict], settings: Settings) -> tuple[dict[str, str], list[Edge]]:
    """The module of each file, and each name that a file takes from another."""
    linker = _Linker(entries)
    return linker.modules, linker.edges()


class _Linker:
    """Which file each name comes from: by the module it is in, not by the file."""

    def __init__(self, entries: dict[str, dict]) -> None:
        self.entries = {name: held for name, held in entries.items() if "imports" in held}
        self.packages = {
            posixpath.dirname(name): held["targets"]
            for name, held in entries.items()
            if "targets" in held
        }
        asked = {taken[0] for held in self.entries.values() for taken in held["imports"]}
        self.modules = {name: self._module_of(name, asked) for name in entries}
        self.top: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        """The files of each module that define each name, less what is private to one."""
        self.public: dict[str, set[str]] = defaultdict(set)
        """What each module gives to those that import it."""
        self.extended: dict[str, dict[str, dict[str, set[str]]]] = defaultdict(
            lambda: defaultdict(dict)
        )
        """What the files of each module add to a type of another file, by the type and file."""
        self.members: dict[str, set[str]] = defaultdict(set)
        """What each type has, by its last word."""
        self.supers: dict[str, set[str]] = defaultdict(set)
        self.given_on: dict[str, set[str]] = defaultdict(set)
        """The modules that each module gives on."""
        for name, held in self.entries.items():
            self._add(name, held)
        types = {name for top in self.top.values() for name in top}
        any_member = set().union(*(held for owner, held in self.members.items() if owner in types))
        self.added: dict[str, dict[str, list[tuple[str, str]]]] = defaultdict(
            lambda: defaultdict(list)
        )
        """What each module adds to types of others, such as String, by the word: the type and the
        file.  Not what a type here has too, nor what nearly any may have."""
        for module, extended in self.extended.items():
            for kind in extended.keys() - types:
                for file, words in extended[kind].items():
                    for word in words - any_member - _COMMON:
                        self.added[module][word].append((kind, file))

    def _add(self, name: str, held: dict) -> None:
        if _is_package(name):
            return
        module = self.modules[name]
        private = set(held["private"])
        top = {qualname for qualname, _, _ in held["defines"] if "." not in qualname}
        for qualname in top - private:
            self.top[module][qualname].append(name)
        self.public[module].update(held["public"])
        for qualname, _, _ in held["defines"]:
            parts = qualname.split(".")
            if len(parts) > 1:
                self.members[parts[-2]].add(parts[-1])
                if parts[0] not in top:
                    self.extended[module][parts[0]].setdefault(name, set()).add(parts[-1])
        for kind, above in held["supers"].items():
            self.supers[kind].update(above)
        for taken, _, _, given_on, _ in held["imports"]:
            if given_on:
                self.given_on[module].add(taken)

    def _module_of(self, name: str, asked: set[str]) -> str:
        """The module that the file [name] is in: what its package says, or the folder that some
        file imports by its name, or the first one."""
        folder = posixpath.dirname(name)
        while folder and folder not in self.packages:
            folder = posixpath.dirname(folder)
        if folder in self.packages:
            found = _module_in(posixpath.relpath(name, folder or "."), self.packages[folder])
            if found:
                return found
        folders = name.split("/")[:-1]
        return next((held for held in folders if held in asked), folders[0] if folders else "")

    def _inherited(self, held: dict) -> set[str]:
        """What the types of a file, and those it adds to, have themselves, or from what they are
        written to be, as far as is known."""
        found: set[str] = set()
        waiting = list(held["supers"])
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
        for name, held in sorted(self.entries.items()):
            if not _is_package(name):
                edges += self._edges_of(name, held)
        return edges

    def _seen_from(self, own: str, held: dict) -> dict[str, tuple[int, bool, set[str] | None]]:
        """The modules that a file of the module [own] imports, each with the line, whether as its
        tests see it, and the names taken when not all are."""
        seen: dict[str, tuple[int, bool, set[str] | None]] = {}
        for module, one, tests, _, line in held["imports"]:
            before = seen.get(module)
            taken = {one} if one else None
            if before is None:
                seen[module] = (line, tests, taken)
            else:
                both = before[2] | taken if before[2] and taken else None
                seen[module] = (before[0], before[1] or tests, both)
        waiting = [own, *seen]
        while waiting:
            module = waiting.pop()
            line = seen[module][0] if module in seen else 0
            for given in self.given_on.get(module, ()):
                if given not in seen:
                    seen[given] = (line, False, None)
                    waiting.append(given)
        return seen

    def _edges_of(self, user: str, held: dict) -> Iterator[Edge]:
        uses = set(held["uses"])
        module = self.modules[user]
        own = {qualname for qualname, _, _ in held["defines"] if "." not in qualname}
        plain = {name for name in uses if "." not in name} - own - self._inherited(held)
        seen = self._seen_from(module, held)
        reads: dict[str, tuple[int, set[str], str]] = {}

        def take(files: list[str], name: str, line: int, written: str) -> None:
            for file in files:
                if file != user:
                    reads.setdefault(file, (line, set(), written))[1].add(name)

        for name in plain:
            if name in self.top[module]:
                take(self.top[module][name], name, 0, "")
                continue
            givers = [
                other
                for other, (_, tests, taken) in seen.items()
                if name in self.top.get(other, ())
                and (tests or name in self.public[other])
                and (taken is None or name in taken)
            ]
            if len(givers) == 1:
                take(self.top[givers[0]][name], name, seen[givers[0]][0], givers[0])
        dotted: dict[str, set[str]] = defaultdict(set)
        for name in uses:
            first, _, last = name.partition(".")
            if last:
                dotted[first].add(last)
        for other in {module, *seen}:
            line, written = (0, "") if other == module else (seen[other][0], other)
            # NIOCore.Channel, written with its module.
            for name in dotted.get(other, set()) & self.top.get(other, {}).keys():
                take(self.top[other][name], name, line, written)
            extended = self.extended.get(other, {})
            for name in extended.keys() & (plain | own):
                for file, words in extended[name].items():
                    if not words.isdisjoint(dotted[""]) or not words.isdisjoint(uses):
                        take([file], name, line, written)
            for word in dotted[""] & self.added.get(other, {}).keys():
                for name, file in self.added[other][word]:
                    take([file], name, line, written)
        for file, (line, names, written) in sorted(reads.items()):
            yield Edge(user, file, line, tuple(sorted(names)), written, None, ())


def given(entry: dict, name: str) -> list[str]:
    return [name]


def in_star(entry: dict, name: str) -> bool:
    return False


_TEST_FOLDER = re.compile(r"(?:^|/)(?:[Tt]ests?|\w*Tests)/")
_TEST_FILE = re.compile(r"(?:Tests?|Spec)\.swift$")


def is_test(path: str) -> bool:
    return bool(_TEST_FOLDER.search(path) or _TEST_FILE.search(path)) and path.endswith(ENDINGS)


def test_count(entry: dict) -> int:
    """How many tests the file of [entry] holds: the functions marked ``@Test``, and those of a
    test case whose names start with ``test``."""
    return entry.get("tests", 0)
