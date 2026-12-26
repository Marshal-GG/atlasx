"""What Kotlin files define, import and use, and which file each name comes from.

The files of a package see each other's names without an import, whatever folder they are in, so a
name is looked for in a package and not in a file.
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

_NAMES = r"`[^`\n]+`|(?!\d)\w+"
_SIGNS = r"\?\.|\?:|!!|::|->|\.\.<?|&&|\|\||[=!]==?|<=|\+\+|--|[-+*/%]=|[^\w\s'\"`]"
_HELD_NAME = re.compile(r"`[^`\n]+`|[A-Za-z_]\w*")
_QUOTE = re.compile(r"(\$*)(\"\"\"|\")")


def _text(tokens: Tokens, at: int) -> int:
    """Read the text that starts at [at] and may hold code, ``"$name"`` or ``"${order.total}"``.

    One that starts with more than one ``$`` holds code after as many.
    """
    text = tokens.text
    opening = _QUOTE.match(text, at)
    dollars, quote = opening.group(1) or "$", opening.group(2)
    opens = tokens.add(SIGN, "`", at, opening.end())
    end = opening.end()
    raw = len(quote) > 1
    while True:
        start = end
        while True:
            end = _after_plain_text(text, end, raw)
            if text.startswith(quote, end) or end >= len(text) or text[end] == "\n":
                break
            if text.startswith(dollars, end) and (
                text.startswith("{", end + len(dollars))
                or _HELD_NAME.match(text, end + len(dollars))
            ):
                break
            end += 1
        tokens.add(TEXT, text[start:end], start, end)
        if text.startswith(quote, end):
            while raw and text.startswith('"', end + 3):
                end += 1
            tokens.pair(opens, tokens.add(SIGN, "`", end, end + len(quote)))
            return end + len(quote)
        if end >= len(text) or text[end] == "\n":
            raise tokens.unreadable(at, "a quote is never closed")
        end += len(dollars)
        if text.startswith("{", end):
            end = tokens.held(end - 1, end + 1, "${")
            continue
        name = _HELD_NAME.match(text, end)
        tokens.add(NAME, name.group(), end, name.end())
        end = name.end()


_PLAIN = {
    False: re.compile(r"(?:[^\\$\"\n]|\\[^\n])*+"),
    True: re.compile(r"(?:[^$\"]|\"(?!\"\"))*+"),
}


def _after_plain_text(text: str, at: int, raw: bool) -> int:
    return _PLAIN[raw].match(text, at).end()


_SYNTAX = syntax(
    names=_NAMES,
    signs=_SIGNS,
    texts=r"'(?:[^'\\\n]|\\[^\n][^'\n]*)'",
    values=r"0[xXbB]\w+|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][-+]?\d+)?\w*",
    quotes=r"\$*\"",
    text=_text,
)

_MODIFIERS = frozenset(
    {"abstract", "actual", "annotation", "companion", "const", "crossinline", "data", "enum"}
    | {"expect", "external", "final", "infix", "inline", "inner", "internal", "lateinit"}
    | {"noinline", "open", "operator", "override", "private", "protected", "public", "reified"}
    | {"sealed", "suspend", "tailrec", "value", "vararg"}
)
_KEYWORDS = frozenset(
    {"as", "break", "class", "continue", "do", "else", "false", "for", "fun", "if", "in"}
    | {"interface", "is", "null", "object", "package", "return", "super", "this", "throw", "true"}
    | {"try", "typealias", "val", "var", "when", "while", "_"}
)
"""The words that can name nothing."""
_NEVER_IN_A_TYPE = frozenset({";", "=", "==", "!=", "&&", "||", "+", "-", "*=", "/", "{"})
_CONTINUES = frozenset({"where", "by", "else", "as", "is", "in", "constructor"})
_ENDS_A_VALUE = frozenset({")", "]", "}", ">", "?", "!!", "`", "++", "--"})
_LABELLED = frozenset({"break", "continue", "return", "super", "this"})
_KINDS = {"class": "class", "interface": "interface", "object": "object"}
_TESTS = frozenset(
    {"Test", "ParameterizedTest", "RepeatedTest", "TestFactory", "TestTemplate", "Property"}
)
_COMMON = frozenset(
    {"also", "apply", "close", "compareTo", "contains", "copy", "equals", "filter", "first"}
    | {"forEach", "get", "hashCode", "invoke", "isEmpty", "iterator", "last", "let", "map", "next"}
    | {"run", "set", "size", "toString", "use", "with"}
)
"""What a value of nearly any type may have itself."""


class _File(Reading):
    """What one Kotlin file defines, imports and uses."""

    def __init__(self, tokens: Tokens, script: bool, uses: bool = True) -> None:
        super().__init__(tokens)
        self.script = script
        self.package = ""
        self.package_line = 0
        self.imports: list[tuple[list[str], str, int]] = []
        """``(path, name here, line)``; the name is ``*`` when all of it is taken."""
        self.receivers: dict[str, list[str]] = {}
        """What each extension at the top of the file extends."""
        self.private: set[str] = set()
        self.internal: set[str] = set()
        self.supers: dict[str, list[str]] = {}
        """What each class is written to extend, by the last words of their names."""
        self.paths: dict[str, int] = {}
        """The line of each name written with its package, such as ``shop.money.refund``."""
        self.tests = 0
        self._handled: set[int] = set()
        """The brackets of what is taken where something is declared, which is read there."""
        self._aside: set[int] = set()
        self._types_taken: list[tuple[int, int, int]] = []
        """Where a declaration takes types, from ``<`` to after ``>``, and where they hold to."""
        self._statement_ends: dict[int, int] = {}
        self._items(0, tokens.count, "")
        if not uses:
            return
        self._around_each = self.around()
        self._locals()
        self._reads()

    def word(self, token: int) -> str:
        return self.words[token].strip("`")

    # Where a line ends what is said

    def _ends(self, token: int) -> bool:
        """Whether what is before [token] is over, as it is the first on its line and nothing
        goes on over the end of the line."""
        if not self.tokens.fresh(token):
            return False
        before = token - 1
        if self.kinds[before] == SIGN and self.words[before] not in _ENDS_A_VALUE:
            return False
        if self.is_name(before, *_CONTINUES) and self.words[before] != "constructor":
            return False
        if self.sign(token, ".", "?.", "?:", ":", "&&", "||", "{", "=", ",", "->", ")", "::"):
            return False
        return not self.is_name(token, *_CONTINUES)

    def _after_annotations(self, token: int) -> int:
        while self.sign(token, "@"):
            token += 1
            if self.kinds[token] == NAME and self.sign(token + 1, ":"):
                token += 2
            if self.sign(token, "["):
                token = self.tokens.after(token)
                continue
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
            if self.is_name(token, "context") and self.sign(token + 1, "("):
                token = self.tokens.after(token + 1)
                continue
            after = token + 1
            goes_on = self.kinds[after] == NAME or self.sign(after, "@")
            if not self.is_name(token, *_MODIFIERS) or not goes_on:
                return token, found
            found.add(self.words[token])
            token = after

    def _declares(self, token: int) -> bool:
        """Whether a declaration starts at [token]."""
        start = token
        token, _ = self._after_modifiers(token)
        after = token + 1
        if self.kinds[token] != NAME:
            return False
        word = self.words[token]
        if word in ("class", "interface", "typealias", "val", "var", "import", "package"):
            return self.kinds[after] == NAME or self.sign(after, "<", "(", "@")
        if word in ("object", "fun"):
            return True
        if word == "init":
            return self.sign(after, "{")
        if word == "constructor":
            return self.sign(after, "(")
        if word in ("get", "set"):
            bare = self._ends(after) or self.sign(after, "}", ";")
            if self.sign(after, "("):
                then = self.tokens.after(after)
                return self.sign(then, "=", "{", ":")
            return bare and (start != token or word == "set")
        return False

    def _over(self, token: int, end: int) -> int:
        """The end of the value that starts at [token]: where the next declaration starts."""
        while token < end and not self.sign(token, ";"):
            if self._ends(token) and self._declares(token):
                break
            token = self.tokens.after(token)
        return token

    # Declarations

    def _items(self, token: int, end: int, owner: str) -> None:
        """Read the declarations from [token] to [end], members when there is an [owner]."""
        while token < end:
            if self.sign(token, ";"):
                token += 1
                continue
            if not self._declares(token):
                after = self._after_annotations(token)
                if after > token and (after == end or not owner):
                    # What a file is marked with stands before all that it declares.
                    token = after
                elif self.script and not owner:
                    # A script holds statements beside what it declares.
                    token = self.tokens.after(token)
                else:
                    raise self.not_read(after)
                continue
            token = self._item(token, end, owner)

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

    def _item(self, token: int, end: int, owner: str) -> int:
        """Read the declaration at [token]; the token after it."""
        start = token
        token, modifiers = self._after_modifiers(token)
        word, after = self.words[token], token + 1
        self._count_tests(start, token)
        first = len(self.defines)
        if word in ("package", "import"):
            return self._heading(token)
        if word == "fun" and self.is_name(after, "interface") and self.kinds[after + 1] == NAME:
            token, word, after = after, "interface", after + 1
        if word in _KINDS:
            token = self._class(token, end, owner, modifiers)
        elif word == "fun":
            token = self._function(after, end, owner)
        elif word in ("val", "var"):
            token = self._property(after, end, owner, "const" in modifiers)
        elif word == "typealias":
            self._name(owner, after, "type")
            self._takes_types(after + 1, end)
            token = self._over(after + 1, end)
        elif word == "init":
            return self.tokens.after(after)
        else:
            # A constructor, or how a property is read or set.
            return self._taking(after, end, start)
        if not owner:
            names = {name.partition(".")[0] for name, _, _ in self.defines[first : first + 1]}
            if "private" in modifiers:
                self.private |= names
            elif "internal" in modifiers:
                self.internal |= names
        if "actual" in modifiers and len(self.defines) > first:
            name, kind, line = self.defines[first]
            if name.rpartition(".")[0] == owner and not kind.startswith("actual "):
                self.defines[first] = (name, f"actual {kind}", line)
        return token

    def _count_tests(self, token: int, end: int) -> None:
        for at in range(token, end):
            if self.is_name(at, *_TESTS) and not self.sign(at + 1, "."):
                self.tests += self.sign(at - 1, "@", ".")

    def _heading(self, token: int) -> int:
        """Read the ``package`` or ``import`` at [token]."""
        line = self.tokens.line_of(token)
        at, path = token + 1, []
        while self.kinds[at] == NAME:
            path.append(self.word(at))
            at += 1
            if not self.sign(at, "."):
                break
            at += 1
        everything = self.sign(at, "*")
        at += everything
        if self.words[token] == "package":
            self.package, self.package_line = ".".join(path), line
        else:
            alias = path[-1] if path else ""
            if self.is_name(at, "as"):
                alias = self.word(at + 1)
                at += 2
            self.imports.append((path, "*" if everything else alias, line))
            if path and not everything:
                self.uses.add(f".{path[-1]}")
        self._aside.update(range(token, at))
        return at

    def _class(self, token: int, end: int, owner: str, modifiers: set[str]) -> int:
        """Read the class, interface or object at [token]."""
        word, at = self.words[token], token + 1
        if self.kinds[at] == NAME and not (word == "object" and self._ends(at)):
            kind = "enum" if "enum" in modifiers else _KINDS[word]
            name = self._name(owner, at, kind)
            at += 1
        else:
            name = owner
        if "companion" in modifiers:
            # What a companion holds is written after the class.
            name = owner
        started, types = at, len(self._types_taken)
        at = self._takes_types(at, end)
        after, _ = self._after_modifiers(at)
        if self.is_name(after, "constructor"):
            after += 1
        takes = None
        if self.sign(after, "(") and not self._ends(after):
            takes, at = after, self.tokens.after(after)
        supers: list[str] = []
        if self.sign(at, ":"):
            at += 1
            while at < end and not self.sign(at, "{", ";") and not self._ends(at):
                if self.is_name(at, "by"):
                    at = self._after_delegate(at + 1, end)
                    continue
                if self.kinds[at] == NAME and not self.sign(at + 1, "."):
                    supers.append(self.word(at))
                closed = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
                at = closed or self.tokens.after(at)
        elif self.is_name(at, "where"):
            while at < end and not self.sign(at, "{", ";") and not self._ends(at):
                at = self.tokens.after(at)
        if supers and name:
            self.supers.setdefault(name.rpartition(".")[2], []).extend(supers)
        opens = at if self.sign(at, "{") else None
        last = self.tokens.closing[opens] if opens is not None else at
        if at > started and types < len(self._types_taken):
            self._types_taken[types] = (*self._types_taken[types][:2], last)
        if takes is not None:
            self._handled.add(takes)
            for param, held in self._arguments(takes):
                if held:
                    self._name(name, param, "property")
                self.declared.add(param)
                self.scopes.add(self.word(param), takes, last, held)
        if opens is None:
            return at
        self._handled.add(opens)
        before = len(self.defines)
        inside = opens + 1
        if "enum" in modifiers:
            inside = self._entries(inside, last, name)
        self._items(inside, last, name)
        depth = name.count(".") + 1
        for held_name, _, _ in self.defines[before:]:
            parts = held_name.split(".")
            if len(parts) == depth + 1 and name:
                self.scopes.add(parts[-1], started, last, True)
        return last + 1

    def _after_delegate(self, at: int, end: int) -> int:
        """The token after what a class leaves its work to: ``by lazy { }`` or ``by other``."""
        while at < end and not self.sign(at, ",", "{", ";") and not self._ends(at):
            at = self.tokens.after(at)
        if self.sign(at, "{") and self.sign(self.tokens.after(at), "{", ","):
            at = self.tokens.after(at)
        return at + self.sign(at, ",")

    def _entries(self, at: int, end: int, owner: str) -> int:
        """Read the entries of an enum; the token where its members start."""
        while at < end:
            if self.sign(at, ";"):
                return at + 1
            at = self._after_annotations(at)
            name = self._name(owner, at, "entry")
            at += 1
            if self.sign(at, "("):
                at = self.tokens.after(at)
            if self.sign(at, "{"):
                self._handled.add(at)
                self._items(at + 1, self.tokens.closing[at], name)
                at = self.tokens.after(at)
            if self.sign(at, ","):
                at += 1
            elif at < end and not self.sign(at, ";"):
                raise self.not_read(at)
        return at

    def _takes_types(self, token: int, end: int) -> int:
        """Note the types that a declaration takes at [token]; the token after them."""
        if not self.sign(token, "<"):
            return token
        closed = self.angles(token, _NEVER_IN_A_TYPE)
        if closed is None:
            raise self.not_read(token)
        self._types_taken.append((token, closed, end))
        return closed

    def _arguments(self, opens: int) -> Iterator[tuple[int, bool]]:
        """The names that what is in the bracket at [opens] takes, each with whether it is a
        property too."""
        at, ends = opens + 1, self.tokens.closing[opens]
        while at < ends:
            at, _ = self._after_modifiers(at)
            held = self.is_name(at, "val", "var")
            at += held
            if self.kinds[at] == NAME and self.sign(at + 1, ":", "=", ",", ")"):
                yield at, held
            while at < ends and not self.sign(at, ","):
                closed = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
                at = closed or self.tokens.after(at)
            at += 1

    def _named(self, at: int) -> tuple[int, str | None]:
        """The token that names a function or property, which starts at [at] with what it
        extends if it extends anything; and the last word of that."""
        found, extended = None, None
        while True:
            at = self._after_annotations(at)
            if self.sign(at, "("):
                closes = self.tokens.after(at)
                closes += self.sign(closes, "?")
                if not self.sign(closes, ".", "?."):
                    break
                found, at = None, closes + 1
                continue
            if self.kinds[at] != NAME:
                break
            extended = None if found is None else self.word(found)
            found = at
            at += 1
            if self.sign(at, "<"):
                at = self.angles(at, _NEVER_IN_A_TYPE) or at
            at += self.sign(at, "?")
            if not self.sign(at, ".", "?."):
                break
            at += 1
        if found is None:
            raise self.not_read(at)
        return found, extended

    def _function(self, at: int, end: int, owner: str) -> int:
        """Read the function whose types, or name, start at [at]."""
        started = at
        at = self._takes_types(at, end)
        name, extended = self._named(at)
        takes = self._takes_types(name + 1, end)
        if not self.sign(takes, "("):
            raise self.not_read(takes)
        self._name(owner, name, "method" if owner else "function")
        self._extends(owner, name, extended)
        return self._taking(takes, end, started)

    def _extends(self, owner: str, name: int, extended: str | None) -> None:
        if extended is not None and not owner:
            held = self.receivers.setdefault(self.word(name), [])
            if extended not in held:
                held.append(extended)

    def _taking(self, at: int, end: int, started: int) -> int:
        """Read what a function takes, at [at], and what it does; the token after it."""
        takes = at if self.sign(at, "(") else None
        if takes is not None:
            self._handled.add(takes)
            at = self.tokens.after(takes)
        while at < end and not self.sign(at, "{", "=", ";") and not self._ends(at):
            closed = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
            at = closed or self.tokens.after(at)
        if self.sign(at, "{"):
            self._handled.add(at)
            last = self.tokens.closing[at]
            after = last + 1
        elif self.sign(at, "="):
            after = last = self._over(at + 1, end)
        else:
            after = last = at
        if takes is not None:
            for param, _ in self._arguments(takes):
                self.declared.add(param)
                self.scopes.add(self.word(param), takes, last)
        for number in range(len(self._types_taken) - 1, -1, -1):
            opens, closes, _ = self._types_taken[number]
            if opens < started:
                break
            self._types_taken[number] = (opens, closes, last)
        return after

    def _property(self, at: int, end: int, owner: str, constant: bool) -> int:
        """Read the property whose types, or name, start at [at]."""
        at = self._takes_types(at, end)
        if self.sign(at, "(") and not self.sign(self.tokens.after(at), "."):
            # Some of a script's own values are taken apart.
            for name, _ in self._arguments(at):
                self._name(owner, name, "property")
            return self._over(self.tokens.after(at), end)
        name, extended = self._named(at)
        self._name(owner, name, "constant" if constant else "property")
        self._extends(owner, name, extended)
        return self._over(name + 1, end)

    # Names that a function declares for itself

    def _locals(self) -> None:
        for opens, closes, last in self._types_taken:
            at = opens + 1
            while at < closes - 1:
                at, _ = self._after_modifiers(at)
                at += self.is_name(at, "in", "out")
                if self.kinds[at] == NAME:
                    self.declared.add(at)
                    self.scopes.add(self.word(at), opens, last)
                while at < closes - 1 and not self.sign(at, ","):
                    closed = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
                    at = closed or self.tokens.after(at)
                at += 1
        for token in range(self.tokens.count):
            if self.sign(token, "{", "${"):
                self._block(token)
            if self.kinds[token] != NAME or self.sign(token - 1, ".", "?.", "::"):
                continue
            word = self.words[token]
            if word in ("val", "var") and token + 1 not in self.declared:
                self._local(token)
            elif word == "for" and self.sign(token + 1, "("):
                self._loop(token + 1)
            elif word == "catch" and self.sign(token + 1, "("):
                body = self.tokens.after(token + 1)
                if self.sign(body, "{"):
                    self._holds(token + 1, body)
            elif word == "fun" and token not in self._aside:
                self._inner_function(token)

    def _declare(self, token: int, first: int, last: int) -> None:
        self.declared.add(token)
        self.scopes.add(self.word(token), first, last)

    def _holds(self, takes: int, body: int) -> None:
        for name, _ in self._arguments(takes):
            self._declare(name, takes, self.tokens.closing[body])

    def _end_around(self, token: int) -> int:
        around = self._around_each[token]
        return self.tokens.count if around is None else self.tokens.closing[around]

    def _end_of_statement(self, token: int) -> int:
        passed = []
        while token < self.tokens.count and token not in self.tokens.opening:
            if token in self._statement_ends:
                token = self._statement_ends[token]
                break
            if self.sign(token, ";", ",") or (passed and self._ends(token)):
                break
            passed.append(token)
            token = self.tokens.after(token)
        # A row of statements that never end is not read once for each.
        self._statement_ends.update(dict.fromkeys(passed, token))
        return token

    def _local(self, token: int) -> None:
        """Note what the ``val`` or ``var`` at [token], in a function, declares."""
        at = token + 1
        if self.sign(at, "<"):
            return
        last = self._end_around(token)
        around = self._around_each[token]
        if around is not None and self.is_name(around - 1, "when") and self.sign(around, "("):
            body = self.tokens.after(around)
            last = self.tokens.closing.get(body, last)
        names = [at]
        if self.sign(at, "("):
            names = [name for name, _ in self._arguments(at)]
            at = self.tokens.closing[at]
        elif self.kinds[at] != NAME or self.sign(at + 1, ".", "?.", "<"):
            return
        # What the value reads by the same name is another's.
        first = at + 1 if self._ends(at + 1) else self._end_of_statement(at + 1)
        for name in names:
            self._declare(name, min(first, last), last)

    def _loop(self, opens: int) -> None:
        body = self.tokens.after(opens)
        last = self.tokens.closing[body] if self.sign(body, "{") else self._end_of_statement(body)
        at = self._after_annotations(opens + 1)
        if self.sign(at, "("):
            for name, _ in self._arguments(at):
                self._declare(name, body, last)
        elif self.kinds[at] == NAME:
            self._declare(at, body, last)

    def _block(self, opens: int) -> None:
        """Note what the lambda at [opens], if it is one, takes: ``{ order, (a, b) -> ... }``."""
        before = opens - 1
        if opens in self._handled or self.is_name(before, "when"):
            return
        if self.sign(before, ")") and self.is_name(self.tokens.opening[before] - 1, "when"):
            return
        at, names = opens + 1, []
        while not self.sign(at, "->"):
            if self.sign(at, "("):
                names += [name for name, _ in self._arguments(at)]
                at = self.tokens.after(at)
            elif self.kinds[at] == NAME and self.sign(at + 1, ",", ":", "->"):
                names.append(at)
                at += 1
            else:
                return
            if self.sign(at, ":"):
                while not self.sign(at, ",", "->"):
                    if self.kinds[at] == END or at in self.tokens.opening:
                        return
                    if self.tokens.fresh(at) and self._ends(at):
                        return
                    closed = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
                    at = closed or self.tokens.after(at)
            at += self.sign(at, ",")
        for name in names:
            self._declare(name, at, self.tokens.closing[opens])

    def _inner_function(self, token: int) -> None:
        """Note the function at [token], if it is in another, and what it takes."""
        at = token + 1
        if self.sign(at, "<"):
            at = self.angles(at, _NEVER_IN_A_TYPE) or at
        name = None
        if not self.sign(at, "(") or self.sign(self.tokens.after(at), "."):
            try:
                name, _ = self._named(at)
            except Unreadable:
                return
            at = name + 1
        if name in self.declared or not self.sign(at, "("):
            return
        last = self._end_around(token)
        if name is not None:
            self._declare(name, token, last)
        body = self.tokens.after(at)
        while body < last and not self.sign(body, "{", "=") and not self._ends(body):
            body = self.tokens.after(body)
        end = self.tokens.closing[body] if self.sign(body, "{") else self._end_of_statement(body)
        if self.sign(body, "{"):
            self._handled.add(body)
        for param, _ in self._arguments(at):
            self._declare(param, at, end)

    # Uses

    def _reads(self) -> None:
        """Read every token: the names used."""
        for token in range(self.tokens.count):
            if self.kinds[token] != NAME or token in self._aside or token in self.declared:
                continue
            word = self.word(token)
            if self.sign(token - 1, ".", "?.") or self._member_after_colons(token):
                self.uses.add(f".{word}")
                continue
            if self.words[token] in _KEYWORDS:
                continue
            if self.sign(token - 1, "@") and (
                self.sign(token + 1, ":") or self.is_name(token - 2, *_LABELLED)
            ):
                continue
            if self.sign(token + 1, "@") and self.tokens.touches(token + 1):
                continue
            if self.sign(token + 1, "=") and self.sign(token - 1, "(", ","):
                # What a function takes by name: Order(total = 3)
                self.uses.add(f".{word}")
                continue
            local = self.scopes.of(word, token)
            if local is not None:
                if local:
                    self.uses.add(f".{word}")
                continue
            self.uses.add(word)
            if self.sign(token + 1, ".") and word[0].islower():
                self._path(token)

    def _member_after_colons(self, token: int) -> bool:
        """Whether the name at [token] is in ``Order::total``, and not in ``::total``."""
        before = token - 2
        return self.sign(token - 1, "::") and (
            (self.kinds[before] == NAME and self.words[before] not in ("return", "else", "in"))
            or self.sign(before, ")", "]", ">", "?", "`")
        )

    def _path(self, token: int) -> None:
        """Note the name at [token] when it may be written with its package."""
        parts, at = [self.word(token)], token
        while self.sign(at + 1, ".") and self.kinds[at + 2] == NAME and parts[-1][0].islower():
            at += 2
            parts.append(self.word(at))
        if len(parts) > 1:
            self.paths.setdefault(".".join(parts), self.tokens.line_of(token))


# The language

SECTION = "kotlin"
LANGUAGES = {"Kotlin": (".kt", ".kts")}
ENDINGS = (".kt", ".kts")
SEPARATOR = "."
UNSEEN = (
    "In Kotlin, a file that uses a member of a class without naming the class is not seen, nor is "
    "what Java code or generated code uses."
)
CAUTIOUS = True
SIGNS = (".", "#", "::")
TWICE = frozenset({"class", "enum", "function", "interface", "object", "type"})
FOLLOWED = True
_WORD = re.compile(r"\w+")


def read(path: str, source: bytes, uses: bool = True) -> _File:
    """What the file [path], whose bytes are [source], holds, the names it [uses] too or not.
    Raises Unreadable or LeftOut."""
    text = decoded(source)
    tokens = Tokens(text, _SYNTAX)
    if _generated(text[: tokens.starts[0]]):
        raise LeftOut("generated")
    try:
        return _File(tokens, path.endswith(".kts"), uses)
    except RecursionError:
        raise Unreadable("line 1: nested too deeply") from None


# Names, with --since


def definitions(path: str, source: bytes) -> dict[tuple[str, ...], bool] | None:
    """The names [source] defines, each with whether it holds names of its own; an extension by
    its own name, and by what it extends too."""
    try:
        file = read(path, source, uses=False)
    except LeftOut:
        return {}
    except Unreadable:
        return None
    found = {
        tuple(name.split(".")): kind.removeprefix("actual ") in HOLDS_NAMES
        for name, kind, _ in file.defines
    }
    for name, extended in file.receivers.items():
        found.update(((held, name), False) for held in extended)
    return found


def bindings(path: str, source: bytes) -> set[tuple[str, ...]] | None:
    """The names [source] defines, and every word in it outside its comments: a scanner cannot
    tell every way in which a name is made."""
    try:
        file = read(path, source, uses=False)
    except (LeftOut, Unreadable):
        return None
    found = file.every_word(_WORD)
    return found | {(held, name) for name, all_of in file.receivers.items() for held in all_of}


GIVING = r"^[[:space:]]*@[A-Za-z]"
"""What a line holds that may define a name which no file has: an annotation, from which a build
makes code."""
_ANNOTATION = re.compile(r"^\s*@([\w.]+)([^\n]*(?:\n(?!--)[^\n]*){0,3})", re.MULTILINE)
_MARKED = re.compile(r"\b(?:class|interface|object|fun|val|var)\s+(?:<[^>\n]*>\s*)?(?:\w+\.)*(\w+)")
_MAKES_NOTHING = frozenset(
    {"After", "AfterEach", "AfterTest", "Before", "BeforeEach", "BeforeTest", "Benchmark"}
    | {"Composable", "Deprecated", "Ignore", "JvmField", "JvmInline", "JvmName", "JvmOverloads"}
    | {"JvmStatic", "JvmSuppressWildcards", "OptIn", "Override", "PublishedApi", "RequiresApi"}
    | {"RequiresOptIn", "Rule", "Stable", "Immutable", "Suppress", "SuppressWarnings", "Test"}
    | {"Throws", "Volatile", "Synchronized", "Transient", "file", "Inject", "SinceKotlin", "Target"}
    | {"Retention", "MustBeDocumented", "VisibleForTesting", "SuppressLint", "Preview", "get"}
)
"""The annotations that no build makes code from."""


def given_on(text: str) -> set[str]:
    """The annotations in [text], lines of code, from which a build may make code, each with the
    name of what it marks."""
    return {
        f"@{mark} {name}"
        for mark, after in _ANNOTATION.findall(text)
        if mark.rpartition(".")[2] not in _MAKES_NOTHING
        for name in _MARKED.findall(after)[:1]
    }


def prefixes(path: str) -> frozenset[str]:
    """What can come before a name defined in the file at [path]: the folders it is in, as a
    package is mostly in folders of its name."""
    return tails(path.split("/")[:-1])


_PACKAGE = re.compile(r"^[ \t]*package[ \t]+([\w.`]+)", re.MULTILINE)


def called(root: Path, path: str, source: bytes) -> frozenset[str]:
    """What else can come before a name of the file at [path]: the package that [source] says."""
    found = _PACKAGE.search(source.decode("utf-8", "replace"))
    return tails(found.group(1).replace("`", "").split(".")) if found else frozenset()


# The atlas: one file


_BUILDS = frozenset({"build.gradle", "build.gradle.kts", "pom.xml"})
"""The files that make a folder a project, which is built by itself."""


def indexed(path: str) -> bool:
    return path.endswith(ENDINGS) or posixpath.basename(path) in _BUILDS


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
        "defines": sorted([list(found) for found in file.defines], key=lambda item: item[2]),
        "imports": [list(found) for found in file.imports],
        "internal": sorted(file.internal),
        "package": file.package,
        "paths": sorted([path, line] for path, line in file.paths.items()),
        "private": sorted(file.private),
        "receivers": file.receivers,
        "supers": file.supers,
        "tests": file.tests,
        "uses": sorted(file.uses),
    }


# The atlas: the files together


def link(entries: dict[str, dict], settings: Settings) -> tuple[dict[str, str], list[Edge]]:
    """The package of each file, and each name that a file takes from another."""
    linker = _Linker(entries)
    return linker.modules, linker.edges()


class _Linker:
    """Which file each name comes from: by the package it is in, not by the file."""

    def __init__(self, entries: dict[str, dict]) -> None:
        builds = {
            posixpath.dirname(name) for name in entries if posixpath.basename(name) in _BUILDS
        }
        self.projects = {name: self._project_of(name, builds) for name in entries}
        entries = {name: held for name, held in entries.items() if name.endswith(ENDINGS)}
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
            private = set(held["private"])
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
        own = self.projects[user]
        near = [held for held in files if self.projects[held] == own]
        far = [held for held in files if asked or name not in self.entries[held]["internal"]]
        if near or len({self.projects[held] for held in far}) > 1:
            # Two projects may each have one of that name, and which is meant is not said here.
            return near
        return far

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
        hidden = self._inherited(held) | taken | own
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
            extended = any(name in self.entries[file]["receivers"] for file in held[name])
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


def given(entry: dict, name: str) -> list[str]:
    return [name]


def in_star(entry: dict, name: str) -> bool:
    return False


_TEST_FOLDER = re.compile(r"tests?|[a-z]\w*Test")
_TEST_FILE = re.compile(r"\w*(?:Test|Tests|Spec)\.kt")


def is_test(path: str) -> bool:
    *folders, name = path.split("/")
    return any(map(_TEST_FOLDER.fullmatch, folders)) or bool(_TEST_FILE.fullmatch(name))


def test_count(entry: dict) -> int:
    """How many functions are marked as a test, as ``@Test`` does."""
    return entry.get("tests", 0)
