"""What JavaScript and TypeScript files define, import, export and use.

Python's standard library reads neither language, so this is a scanner.  It tells code from text,
comments, patterns and JSX, pairs every bracket, and reads the declarations at the top of the file
from what is left.  It knows the shape of a declaration and not the whole grammar, so it has to
know when to stop: a file whose quotes or brackets do not come out even is one that cannot be read,
and nothing is said about the names in it.
"""

from __future__ import annotations

import bisect
import json
import posixpath
import re
from pathlib import Path
from typing import TYPE_CHECKING

from atlasx.reader import HOLDS_NAMES, Edge

if TYPE_CHECKING:
    from atlasx.atlas import Settings

# What a token is.  A bracket, an operator and a comma are all signs.
_NAME = "name"
_PROPERTY = "property"
"""A name after a dot, which is never a keyword: ``order.default``."""
_ATTRIBUTE = "attribute"
"""The name of an attribute in JSX."""
_TEXT = "text"
"""A string, or a template with no ``${}`` in it; its word is what is between the quotes.  Also
each piece of text in another template or in an element, which nothing here looks into."""
_VALUE = "value"
"""A number, a pattern or a private name."""
_SIGN = "sign"
_END = "end"

_SPACE = re.compile(r"[\s\ufeff]*(?:(?://[^\n\u2028\u2029]*|/\*[\s\S]*?\*/)[\s\ufeff]*)*")
_TOKEN = re.compile(
    r"(?P<name>(?!\d)[\w$]+)"
    r"|(?P<text>\"[^\"\\\n]*(?:\\(?:\r\n|[\s\S])[^\"\\\n]*)*\""
    r"|'[^'\\\n]*(?:\\(?:\r\n|[\s\S])[^'\\\n]*)*')"
    r"|(?P<value>0[xXoObB]\w+|(?:\d[\d_]*\.?[\d_]*|\.\d[\d_]*)(?:[eE][+-]?\d[\d_]*)?n?|#[\w$]+)"
    # ">" is always on its own, so that the two that end "Map<string, Set<string>>" are two.
    r"|(?P<sign>=>|\.\.\.|\?\.(?!\d)|[=!]==?|&&=?|\|\|=?|\?\?=?|\+\+|--|\*\*=?|<<=?|[-+*%&|^<]="
    r"|[](){}[;,<>+\-*%&|^!~?:=.@])"
)
_PATTERN = re.compile(r"/(?:[^/\\\[\n]|\\[^\n]|\[(?:[^\]\\\n]|\\[^\n])*\])+/\w*")
_TEMPLATE = re.compile(r"[^`\\$]*(?:(?:\\[\s\S]|\$(?!\{))[^`\\$]*)*")
_TAG = re.compile(r"[A-Za-z_$][\w$]*(?:[-.:][\w$]+)*")
_TAG_TYPES = re.compile(r"<[^<>]*(?:<[^<>]*>[^<>]*)*>")
_ATTRIBUTE_NAME = re.compile(r"[A-Za-z_$][\w$.:-]*")
_TAG_END = re.compile(r"</\s*([\w$.:-]*)\s*>")
_CHILD = re.compile(r"[{<]")
# What starts a list of type parameters in a .tsx file, and not an element.
_TYPE_PARAMETERS = re.compile(r"<\s*(?:const\s+)?[\w$]+(?:\s*,|\s+extends\s+[^=\s])")

_BEFORE_A_VALUE = frozenset(
    {"await", "case", "default", "delete", "do", "else", "in", "instanceof", "new", "of"}
    | {"return", "throw", "typeof", "void", "yield"}
)
"""The keywords a value follows, so that a ``/`` after one starts a pattern, and a ``<`` a tag."""
_CONDITIONS = frozenset({"for", "if", "while", "with"})
_BEFORE_A_CONDITION = _CONDITIONS | {"await", "catch", "function", "switch"}
_BEFORE_A_BLOCK = frozenset({"", ";", "{", "}", ")", "=>", "do", "else"})
_CLOSES = {")": "(", "]": "[", "}": "{"}


class Unreadable(Exception):
    """A file this reader cannot follow: not JavaScript, or more than it knows."""


class _TooMuch(Exception):
    """More was read again, to no end, than a file somebody wrote asks for."""


class LeftOut(Exception):
    """A file that nobody wrote as it is: what a minifier or a generator made."""


class _Tokens:
    """The tokens of a file, in order, and which bracket closes which.

    The tokens inside a bracket, a template's ``${}`` or an element come between the two that
    enclose it, so whatever is not looked into can be stepped over.
    """

    def __init__(self, text: str, jsx: bool) -> None:
        self.text = text
        self.jsx = jsx
        self.kinds: list[str] = []
        self.words: list[str] = []
        self.starts: list[int] = []
        self.ends: list[int] = []
        self.closing: dict[int, int] = {}
        """The token that closes each bracket, by the token that opens it."""
        self.opening: dict[int, int] = {}
        self._newlines: list[int] | None = None
        self._no_element: set[int] = set()
        """Where a "<" that could have opened an element was found not to, so that no text is
        tried as one again and again: one inside another doubles the time with each."""
        self._spare = 300_000 + 2 * len(text)
        """How many more characters may be read only to find that they were not what they seemed."""
        # A script may name its interpreter on its first line.
        start = (text + "\n").find("\n") if text.startswith("#!") else 0
        try:
            self._code(start, inside=False)
        except RecursionError:
            raise Unreadable("line 1: nested too deeply") from None
        except _TooMuch:
            raise Unreadable("line 1: too much of it never closes") from None
        self.count = len(self.kinds)
        # What looks a few tokens ahead need not ask whether there are any.
        for _ in range(4):
            self._add(_END, "", len(text), len(text))

    def line(self, at: int) -> int:
        """The line of the character [at], counted from 1."""
        if self._newlines is None:
            self._newlines = [found.start() for found in re.finditer("\n", self.text)]
        return bisect.bisect_left(self._newlines, at) + 1

    def line_of(self, token: int) -> int:
        return self.line(self.starts[token])

    def fresh(self, token: int) -> bool:
        """Whether [token] is the first on its line, where a statement may have ended unsaid."""
        return token == 0 or "\n" in self.text[self.ends[token - 1] : self.starts[token]]

    def after(self, token: int) -> int:
        """The token after [token], and after all it encloses when it opens a bracket."""
        return self.closing.get(token, token) + 1

    def _unreadable(self, at: int, why: str) -> Unreadable:
        return Unreadable(f"line {self.line(at)}: {why}")

    def _spend(self, size: int) -> None:
        """Count [size] characters that were read to no end, and stop when that is too many."""
        self._spare -= size
        if self._spare < 0:
            raise _TooMuch

    def _add(self, kind: str, word: str, start: int, end: int) -> int:
        self.kinds.append(kind)
        self.words.append(word)
        self.starts.append(start)
        self.ends.append(end)
        return len(self.kinds) - 1

    def _pair(self, opens: int, closes: int) -> None:
        self.closing[opens] = closes
        self.opening[closes] = opens

    def _forget_from(self, token: int) -> None:
        """Take back [token] and every token after it."""
        for index in range(token, len(self.kinds)):
            opens = self.opening.pop(index, None)
            if opens is not None:
                self.closing.pop(opens, None)
        for tokens in (self.kinds, self.words, self.starts, self.ends):
            del tokens[token:]

    def _code(self, at: int, inside: bool) -> int:
        """Read code from [at] to the end, or to the ``}`` that ends it when it is [inside] a
        template or an element; where that ends."""
        text, size = self.text, len(self.text)
        space, token = _SPACE.match, _TOKEN.match
        # Each open bracket, with whether what it encloses is a value once it closes.
        stack: list[tuple[int, bool]] = []
        # Whether a value has just ended, after which "/" divides and "<" compares.
        value = False
        before = "(" if inside else ""
        while True:
            at = space(text, at).end()
            if at == size:
                if stack:
                    opened = stack[-1][0]
                    raise self._unreadable(
                        self.starts[opened], f"{self.words[opened]} is never closed"
                    )
                if inside:
                    raise self._unreadable(at, "a { is never closed")
                return at
            found = token(text, at)
            if found is None:
                if text.startswith("/*", at):
                    raise self._unreadable(at, "a comment is never closed")
                if text[at] == "/":
                    pattern = None if value else _PATTERN.match(text, at)
                    if pattern:
                        self._add(_VALUE, pattern.group(), at, pattern.end())
                        at, value, before = pattern.end(), True, ""
                        continue
                    if not value:
                        ends = text.find("\n", at)
                        self._spend((ends if ends >= 0 else size) - at)
                    end = at + (2 if text.startswith("/=", at) else 1)
                    self._add(_SIGN, text[at:end], at, end)
                    at, value, before = end, False, "/"
                    continue
                if text[at] == "`":
                    at, value, before = self._template(at), True, ""
                    continue
                if text[at] in "\"'":
                    raise self._unreadable(at, "a quote is never closed")
                raise self._unreadable(at, f"{text[at]!r} is not read as code")
            kind, word, start, at = found.lastgroup, found.group(), at, found.end()
            if kind == _NAME:
                if before == "." or before == "?.":
                    self._add(_PROPERTY, word, start, at)
                    value = True
                    before = ""
                else:
                    self._add(_NAME, word, start, at)
                    value = word not in _BEFORE_A_VALUE
                    before = word
                continue
            if kind == _TEXT:
                self._add(_TEXT, word[1:-1], start, at)
                value, before = True, ""
                continue
            if kind == _VALUE:
                self._add(_VALUE, word, start, at)
                value, before = True, ""
                continue
            if word in _CLOSES:
                if not stack:
                    if word == "}" and inside:
                        self._add(_SIGN, word, start, at)
                        return at
                    raise self._unreadable(start, f"{word} closes nothing")
                opened, value = stack.pop()
                if self.words[opened] != _CLOSES[word]:
                    raise self._unreadable(start, f"{word} closes a {self.words[opened]}")
                self._pair(opened, self._add(_SIGN, word, start, at))
            elif word == "(":
                asks = before in _CONDITIONS or (before == "await" and self._last_word(2) == "for")
                stack.append((self._add(_SIGN, word, start, at), not asks))
                value = False
            elif word == "[":
                stack.append((self._add(_SIGN, word, start, at), True))
                value = False
            elif word == "{":
                block = value or before in _BEFORE_A_BLOCK
                stack.append((self._add(_SIGN, word, start, at), not block))
                value = False
            elif word == "<" and not value and self._may_open(start):
                mark = len(self.kinds)
                try:
                    at = self._element(start)
                    value = True
                except Unreadable:
                    # Not an element after all, such as the "<" of a function's type parameters.
                    self._forget_from(mark)
                    self._add(_SIGN, word, start, at)
                    value = False
            else:
                self._add(_SIGN, word, start, at)
                # "count++ / 2" and TypeScript's "name! / 2" divide.
                value = value and word in ("++", "--", "!")
            before = word

    def _last_word(self, back: int) -> str:
        return self.words[-back] if len(self.words) >= back else ""

    def _template(self, at: int) -> int:
        """Read the template that starts at [at]; where it ends."""
        text = self.text
        end = _TEMPLATE.match(text, at + 1).end()
        if text.startswith("`", end):
            self._add(_TEXT, text[at + 1 : end], at, end + 1)
            return end + 1
        opens = self._add(_SIGN, "`", at, at + 1)
        self._add(_TEXT, text[at + 1 : end], at + 1, end)
        while text.startswith("${", end):
            brace = self._add(_SIGN, "${", end, end + 2)
            start = self._code(end + 2, inside=True)
            self._pair(brace, len(self.kinds) - 1)
            end = _TEMPLATE.match(text, start).end()
            self._add(_TEXT, text[start:end], start, end)
        if not text.startswith("`", end):
            raise self._unreadable(at, "a template is never closed")
        self._pair(opens, self._add(_SIGN, "`", end, end + 1))
        return end + 1

    def _may_open(self, at: int) -> bool:
        """Whether the ``<`` at [at], where a value may start, can open a JSX element."""
        return self.jsx and at not in self._no_element and not _TYPE_PARAMETERS.match(self.text, at)

    def _element(self, at: int) -> int:
        """Read the JSX element that starts at [at]; where it ends."""
        if at in self._no_element:
            raise self._unreadable(at, "not an element")
        try:
            return self._read_element(at)
        except Unreadable:
            self._no_element.add(at)
            self._spend(self.ends[-1] - at)
            raise

    def _read_element(self, at: int) -> int:
        text = self.text
        opens = self._add(_SIGN, "<", at, at + 1)
        end = _SPACE.match(text, at + 1).end()
        tag = _TAG.match(text, end)
        name = tag.group() if tag else ""
        if tag:
            self._tag_name(name, end)
            end = tag.end()
            types = _TAG_TYPES.match(text, end)
            end = types.end() if types else end
        while True:
            end = _SPACE.match(text, end).end()
            if text.startswith("/>", end) and name:
                self._pair(opens, self._add(_SIGN, ">", end, end + 2))
                return end + 2
            if text.startswith(">", end):
                break
            if not name:
                raise self._unreadable(at, "not an element")
            if text.startswith("{", end):
                end = self._braces(end)
                continue
            attribute = _ATTRIBUTE_NAME.match(text, end)
            if attribute is None:
                raise self._unreadable(at, "not an element")
            self._add(_ATTRIBUTE, attribute.group(), end, attribute.end())
            end = _SPACE.match(text, attribute.end()).end()
            if not text.startswith("=", end):
                continue
            end = _SPACE.match(text, end + 1).end()
            if text[end : end + 1] in ("'", '"'):
                # JSX text has no escapes, and may run over several lines.
                closes = text.find(text[end], end + 1)
                if closes < 0:
                    raise self._unreadable(end, "a quote is never closed")
                self._add(_TEXT, text[end + 1 : closes], end, closes + 1)
                end = closes + 1
            elif text.startswith("{", end):
                end = self._braces(end)
            elif text.startswith("<", end):
                end = self._element(end)
            else:
                raise self._unreadable(at, "not an element")
        end += 1
        while True:
            found = _CHILD.search(text, end)
            if found is None:
                raise self._unreadable(at, f"<{name}> is never closed")
            child = found.start()
            self._add(_TEXT, text[end:child], end, child)
            if text[child] == "{":
                end = self._braces(child)
                continue
            closing = _TAG_END.match(text, child)
            if closing is None:
                end = self._element(child)
                continue
            if closing.group(1) != name:
                raise self._unreadable(child, f"{closing.group()} closes <{name}>")
            self._pair(opens, self._add(_SIGN, ">", child, closing.end()))
            return closing.end()

    def _tag_name(self, name: str, at: int) -> None:
        """Add the name of a component, such as ``Button`` or ``menu.Item``: the code reads it.

        A name such as ``div`` or ``my-element`` is the page's own, and no name of the code.
        """
        if "-" in name or ":" in name or ("." not in name and not name[0].isupper()):
            self._add(_TEXT, name, at, at + len(name))
            return
        for number, part in enumerate(name.split(".")):
            if number:
                self._add(_SIGN, ".", at, at)
            self._add(_PROPERTY if number else _NAME, part, at, at + len(part))

    def _braces(self, at: int) -> int:
        """Read the ``{}`` in an element that starts at [at]; where it ends."""
        opens = self._add(_SIGN, "${", at, at + 1)
        end = self._code(at + 1, inside=True)
        self._pair(opens, len(self.kinds) - 1)
        return end


_GOES_ON = _BEFORE_A_VALUE - {"await", "of", "return", "void", "yield"} | {
    *("export", "extends", "implements"),
}
"""The keywords that something must follow, on the next line if not on theirs."""
_WANTS_MORE = _GOES_ON | {
    *("abstract", "as", "asserts", "async", "await", "declare", "infer", "is", "keyof", "of"),
    *("readonly", "return", "satisfies", "unique", "void", "yield"),
}
"""The words that something follows on their line; at the end of one they may be names, or a type,
as ``void`` is, and the statement may end with them."""
_MODIFIERS = frozenset(
    {"abstract", "accessor", "async", "declare", "get", "override", "private", "protected"}
    | {"public", "readonly", "set", "static"}
)
_PARAMETER_FIELD = frozenset({"override", "private", "protected", "public", "readonly"})
"""What before a parameter of a TypeScript constructor makes it a field too."""
_NOT_A_NAME = frozenset({"(", ",", ";", "=", ":", "?", "!", "}", "<", ""})
"""What after a modifier says that it is the member's own name: ``get() {}``, ``static = 1``."""
_TYPE_WORDS = frozenset(
    {"abstract", "asserts", "infer", "keyof", "new", "readonly", "typeof", "unique"}
)
_STARTS_A_VALUE = frozenset({"!", "+", "++", "-", "--", "<", ">", "@", "{", "~"})
_NEVER_IN_A_TYPE = frozenset(
    {";", "&&", "||", "??", "==", "===", "!=", "!==", "+", "*", "/", "%", "++", "--", "^", "~"}
    | {"+=", "-=", "**", "@"}
)
_LITERALS = frozenset({"false", "null", "this", "true", "undefined"})
MODULE = "module.exports"
"""The name under which a file gives the whole of what CommonJS's ``module.exports = X`` sets."""


class _File:
    """What one file defines at its top, imports, exports and uses."""

    def __init__(self, tokens: _Tokens) -> None:
        self.tokens = tokens
        self.kinds, self.words = tokens.kinds, tokens.words
        self.defines: list[tuple[str, str, int]] = []
        """``(qualified name, kind, line)`` of each definition."""
        self.exports: list[tuple[str, str, str | None]] = []
        """``(name given, name in the file or in the module, module)``: the module is None for
        what is the file's own, and ``("*", "*", "./money")`` is all that ``./money`` exports."""
        self.imports: list[tuple[str, list[tuple[str, str | None]], int, str | None]] = []
        """``(module, [(name taken, name here)], line, what the whole module is called here)``."""
        self._defined: set[tuple[str, str]] = set()
        self._constants: dict[str, int] = {}
        """The other names at the top of the file: a constant counts only when it is exported."""
        self._handed: list[tuple[str, str, str | None]] = []
        """The exports of what was handed to a function first."""
        self._declared: set[int] = set()
        """The tokens that name something where it is declared, which is not a use of it."""
        self._closed: dict[int, int | None] = {}
        """What ``_angles`` found for each "<" it was asked about, or passed."""
        self._statements(0, tokens.count, "")
        for _, name, module in self.exports:
            if module is None and name in self._constants:
                self._define(name, "constant", self._constants[name])
        self.exports += self._handed
        self.tests = 0
        """How many tests the file holds: its calls of ``test("...")`` and ``it("...")``."""
        self.uses: set[str] = set()
        """Every name the code reads, dotted names such as ``money.refund`` included; a name read
        after a dot, or as a key, is there with its dot: ``.refund``."""
        self._expressions()

    # Looking around

    def _named(self, token: int) -> bool:
        """Whether [token] is a name that the file may define: no literal, no keyword's value."""
        return self.kinds[token] == _NAME and self.words[token] not in _LITERALS

    def _is(self, token: int, kind: str, *words: str) -> bool:
        return self.kinds[token] == kind and (not words or self.words[token] in words)

    def _sign(self, token: int, *signs: str) -> bool:
        return self.kinds[token] == _SIGN and self.words[token] in signs

    def _begins(self, token: int, first: int) -> bool:
        """Whether [token] begins a statement of the level whose tokens start at [first]."""
        if token == first:
            return True
        kind, word = self.kinds[token - 1], self.words[token - 1]
        if kind == _SIGN:
            if word in (";", "}", ")", "]", "`"):
                return True
            if word == ">":
                # The end of an element or of "Map<string>", when a line ends there, and not
                # what compares two values.
                return self.tokens.fresh(token) and self._closes(token - 1)
            # The sign of "name!" and "count++" stands right after its value.
            joined = token > 1 and self.tokens.ends[token - 2] == self.tokens.starts[token - 1]
            return word in ("!", "++", "--") and joined and self.tokens.fresh(token)
        if kind == _NAME and word in _WANTS_MORE:
            return word not in _GOES_ON and self.tokens.fresh(token)
        return True

    def _define(self, name: str, kind: str, token: int) -> None:
        self._declared.add(token)
        # Overloads and a getter with its setter are one name.
        if (name, kind) not in self._defined:
            self._defined.add((name, kind))
            self.defines.append((name, kind, self.tokens.line_of(token)))

    # Statements

    def _statements(self, first: int, end: int, prefix: str, only_exported: bool = False) -> None:
        """Read the declarations among the tokens from [first] to [end], at one level."""
        token = first
        while token < end:
            if not prefix and self._sign(token, "(", "!") and self._after_statement(token, first):
                body = self._wrapped(token, end)
                if body is not None:
                    self._statements(body + 1, self.tokens.closing[body], "")
            if self._sign(token, "{") and token > first:
                self._check_block(token)
            if self.kinds[token] == _NAME and self._begins(token, first):
                word = self.words[token]
                if word == "export":
                    token = self._export(token, end, prefix)
                    continue
                if word == "import" and not prefix:
                    token = self._import(token)
                    continue
                if not only_exported:
                    after = self._declaration(token, end, prefix, exported=False)
                    if after is not None:
                        token = after
                        continue
                    if word in ("module", "exports") and not prefix:
                        token = self._common_js(token, end)
                        continue
            token = self.tokens.after(token)

    def _check_block(self, token: int) -> None:
        """Raise Unreadable when the ``{`` at [token] is the body of a method that no class holds.

        ``pay(order) { ... }`` by itself is a piece of a file, to be put into a class by a build,
        and not JavaScript: nothing should be said of what such a file defines.
        """
        if not self._sign(token - 1, ")") or self.tokens.fresh(token):
            return
        name = self.tokens.opening[token - 1] - 1
        if name < 0 or self.kinds[name] != _NAME or self.words[name] in _BEFORE_A_CONDITION:
            return
        if name == 0 or not self._is(name - 1 - self._sign(name - 1, "*"), _NAME, "function"):
            line = self.tokens.line_of(name)
            raise Unreadable(f"line {line}: {self.words[name]}() has a body and no class")

    def _after_statement(self, token: int, first: int) -> bool:
        return token == first or self._sign(token - 1, ";", "}")

    def _wrapped(self, token: int, end: int) -> int | None:
        """The ``{`` of the function that the statement at [token] calls at once, if it does.

        ``(function () { ... })()`` around a whole script keeps its names out of the page's:
        what it declares is the top of the file all the same.
        """
        while token < end and (
            self._sign(token, "(", "!") or self._is(token, _NAME, "async", "await")
        ):
            if self._sign(self.tokens.after(token), "=>", ":"):
                break
            token += 1
        if self._sign(token, "("):
            token = self.tokens.after(token)
            if self._sign(token, ":"):
                token = self._type(token + 1, end)
            body = token + 1
        elif self._is(token, _NAME, "function"):
            body = self._block_after(token, end) - 1
            body = self.tokens.opening.get(body, end)
        elif self.kinds[token] == _NAME and self._sign(token + 1, "=>"):
            body = token + 2
        else:
            return None
        return body if self._sign(body, "{") else None

    def _declaration(self, token: int, end: int, prefix: str, exported: bool) -> int | None:
        """Read the declaration that begins at [token]; where to go on, or None when none does."""
        word = self.words[token]
        after = token + 1
        # A word such as "type" or "async" is a name like any other unless a name follows it.
        named = self.kinds[after] == _NAME and not self.tokens.fresh(after)
        if word in ("async", "abstract", "declare"):
            if not named:
                return None
            # No declaration begins with "global", as in declare global { ... }, or with a module
            # whose name is text: those add types to the page or to another module, not to this one.
            return self._declaration(after, end, prefix, exported)
        if word == "function":
            after += self._sign(after, "*")
            if self.kinds[after] == _NAME:
                self._name(after, "function", prefix, exported)
            return after
        if word == "class":
            return self._class(token, end, prefix, exported)
        if word in ("const", "let", "var"):
            if word == "const" and self._is(after, _NAME, "enum"):
                return self._declaration(after, end, prefix, exported)
            if self.kinds[after] == _NAME or self._sign(after, "{", "["):
                return self._variables(after, end, prefix, exported)
            return None
        if not named:
            return None
        if word == "interface":
            body = self._body(after + 1, end)
            if body is None:
                return None
            self._members(self._name(after, "interface", prefix, exported), body)
            return self.tokens.after(body)
        if word == "type" and self._sign(after + 1, "=", "<"):
            name = self._name(after, "type", prefix, exported)
            equals = self._angles(after + 1) if self._sign(after + 1, "<") else after + 1
            if equals is None or not self._sign(equals, "="):
                return after + 1
            body = equals + 1
            if self._sign(body, "{") and not self._sign(self.tokens.after(body), "|", "&", "["):
                self._members(name, body)
            return self._type(body, end)
        if word == "enum" and self._sign(after + 1, "{"):
            name = self._name(after, "enum", prefix, exported)
            self._cases(name, after + 1)
            return self.tokens.after(after + 1)
        if word in ("namespace", "module") and self._sign(after + 1, "{", "."):
            body = after + 1
            name = self.words[after]
            while self._sign(body, "."):
                name += f".{self.words[body + 1]}"
                body += 2
            if not self._sign(body, "{"):
                return None
            self._define(prefix + name, "namespace", after)
            if exported and not prefix:
                self.exports.append((self.words[after], self.words[after], None))
            closing = self.tokens.closing[body]
            self._statements(body + 1, closing, f"{prefix}{name}.", only_exported=True)
            return closing + 1
        return None

    def _name(self, token: int, kind: str, prefix: str, exported: bool) -> str:
        """Define what [token] names; its qualified name."""
        word = self.words[token]
        self._define(prefix + word, kind, token)
        if exported and not prefix:
            self.exports.append((word, word, None))
        return prefix + word

    def _block_after(self, token: int, end: int) -> int:
        """The token after the first ``{}`` from [token] on, or [end]."""
        while token < end and not self._sign(token, "{"):
            token = self.tokens.after(token)
        return self.tokens.after(token) if token < end else end

    def _body(self, token: int, end: int) -> int | None:
        """The ``{`` of the class or interface whose name, or what it extends, is at [token]."""
        while token < end:
            if self._sign(token, "{"):
                return token
            if self._sign(token, ";", "="):
                return None
            if self._sign(token, "<"):
                token = self._angles(token) or token + 1
                continue
            token = self.tokens.after(token)
        return None

    def _class(self, token: int, end: int, prefix: str, exported: bool) -> int | None:
        name = token + 1
        named = self.kinds[name] == _NAME and self.words[name] not in ("extends", "implements")
        body = self._body(name + named, end)
        if body is None:
            return None
        if named:
            self._members(self._name(name, "class", prefix, exported), body, a_class=True)
        return self.tokens.after(body)

    def _variables(self, token: int, end: int, prefix: str, exported: bool) -> int:
        """Read the names a ``const``, ``let`` or ``var`` binds, from the first, at [token]."""
        while True:
            if self.kinds[token] == _NAME:
                names, one = [token], True
                after = token + 1
            elif self._sign(token, "{", "["):
                names, one = list(self._bound_in(token)), False
                after = self.tokens.after(token)
            else:
                return token
            after += self._sign(after, "!")
            if self._sign(after, ":"):
                after = self._type(after + 1, end)
            value = None
            if self._sign(after, "="):
                value = after + 1
                after = self._expression(value, end)
            for name in names:
                self._bind(prefix, name, value if one else None, after, exported)
            if not self._sign(after, ",") or after >= end:
                return after
            token = after + 1

    def _bind(self, prefix: str, name: int, value: int | None, end: int, exported: bool) -> None:
        """Define what a variable is given: a function, a class, or a constant when exported."""
        word = self.words[name]
        self._declared.add(name)
        self._define_value(prefix + word, name, value, end, exported)
        if exported and not prefix:
            self.exports.append((word, word, None))

    def _define_value(
        self, name: str, at: int, value: int | None, end: int, exported: bool
    ) -> None:
        kind = self._kind_of(value, end) if value is not None else None
        if kind is not None:
            self._define(name, kind, at)
            if kind == "class":
                body = self._body(self._unwrapped(value, end) + 1, end)
                if body is not None:
                    self._members(name, body, a_class=True)
        elif exported:
            self._define(name, "constant", at)
        else:
            self._constants.setdefault(name, at)

    def _bound_in(self, opening: int):
        """The tokens that name what a pattern binds: ``a``, ``c`` and ``d`` in
        ``{ a, b: c, ...d }``."""
        closing = self.tokens.closing[opening]
        token = opening + 1
        while token < closing:
            token += self._sign(token, "...")
            if self._sign(opening, "{") and self._sign(self.tokens.after(token), ":"):
                token = self.tokens.after(token) + 1
            if self._sign(token, "{", "["):
                yield from self._bound_in(token)
            elif self.kinds[token] == _NAME:
                yield token
            token = self._expression(token, closing) + 1

    # Values and types

    def _unwrapped(self, value: int, end: int) -> int:
        """Where a value starts inside the brackets around the whole of it, ``(() => x)``."""
        while self._sign(value, "("):
            after = self.tokens.after(value)
            if after < end and not self._is(after, _NAME, "as", "satisfies"):
                break
            value, end = value + 1, after - 1
        return value

    def _kind_of(self, value: int, end: int) -> str | None:
        """``function`` or ``class`` when the value at [value], before [end], is one."""
        value = self._unwrapped(value, end)
        if self._is(value, _NAME, "class"):
            body = self._body(value + 1, end)
            return "class" if body is not None and self._ends(self.tokens.after(body)) else None
        if self._is(value, _NAME, "async") and not self.tokens.fresh(value + 1):
            value += not self._sign(value + 1, "=>")
        if self._is(value, _NAME, "function"):
            # "function () {}()" is what the function gives back, not the function.
            return "function" if self._ends(self._block_after(value, end)) else None
        if self._sign(value, "<") and value not in self.tokens.closing:
            # Type parameters, or a type the value is taken for: <T>(x: T) => x, <Handler>run.
            after = self._angles(value)
            return self._kind_of(after, end) if after is not None else None
        if self._sign(value, "("):
            after = self.tokens.after(value)
            if self._sign(after, ":"):
                after = self._type(after + 1, end)
            return "function" if self._sign(after, "=>") else None
        named = self.kinds[value] == _NAME and self._sign(value + 1, "=>")
        return "function" if named else None

    def _ends(self, token: int) -> bool:
        """Whether nothing is done with the value that ends before [token]."""
        return not self._sign(token, "(", ".", "?.", "[", "`") and self.kinds[token] != _TEXT

    def _expression(self, token: int, end: int) -> int:
        """Where the expression that starts at [token] ends: at a comma, a semicolon, [end], or
        the first token of a line that begins a statement of its own."""
        first = token
        while token < end:
            if self._sign(token, ",", ";"):
                return token
            if token > first and self._breaks(token):
                return token
            if token > first and self._taken_for(token):
                token = self._type(token + 1, end)
                continue
            if self._sign(token, "<") and token not in self.tokens.closing:
                # After a value, "<" may be less than; before one, it opens type parameters.
                compares = self._begins(token, -1)
                after = self._type_arguments(token) if compares else self._angles(token)
                if after is not None:
                    token = after
                    continue
            token = self.tokens.after(token)
        return end

    def _taken_for(self, token: int) -> bool:
        """Whether [token] is the ``as`` or ``satisfies`` between a value and a type."""
        return (
            self._is(token, _NAME, "as", "satisfies")
            and (self.kinds[token + 1] in (_NAME, _TEXT) or self._sign(token + 1, "{", "[", "("))
            and not self._sign(token - 1, ",", "=>", "=", "?", ":", "&&", "||", "??")
        )

    def _breaks(self, token: int) -> bool:
        """Whether [token] starts a line that cannot go on with the expression before it."""
        kind, word = self.kinds[token], self.words[token]
        if kind == _SIGN and word not in ("@", "{"):
            return False
        if kind == _NAME and word in ("in", "instanceof"):
            return False
        return self.tokens.fresh(token) and self._begins(token, -1)

    def _angles(self, token: int) -> int | None:
        """The token after the ``>`` that closes the ``<`` at [token], or None if none does.

        One closes it only inside the brackets that hold it: none does in ``(a < b) > c``.
        """
        if token not in self._closed:
            # Each "<" on the way is answered too, so that no row of them is read once for each.
            opened: list[int] = []
            at = token
            while self.kinds[at] != _END and at not in self.tokens.opening:
                if self.kinds[at] == _SIGN:
                    word = self.words[at]
                    if word == "<":
                        opened.append(at)
                    elif word == ">":
                        self._closed[opened.pop()] = at + 1
                        if not opened:
                            break
                    elif word in _NEVER_IN_A_TYPE:
                        break
                at = self.tokens.after(at)
            self._closed.update(dict.fromkeys(opened))
        return self._closed[token]

    def _closes(self, token: int) -> bool:
        """Whether the ``>`` at [token] ends an element, or the ``<`` before it, and compares
        nothing."""
        if token in self.tokens.opening:
            return True
        depth = 0
        # A list of types is never as long as this.
        for _ in range(500):
            if self._sign(token, ">"):
                depth += 1
            elif self._sign(token, "<"):
                depth -= 1
                if not depth:
                    return True
            elif self._sign(token, *_NEVER_IN_A_TYPE) or token in self.tokens.closing:
                return False
            token = self.tokens.opening.get(token, token) - 1
            if token < 0:
                return False
        return False

    def _type_arguments(self, token: int) -> int | None:
        """The token after ``<string, number>`` when that is what the ``<`` at [token] opens.

        TypeScript's own rule: so it is unless what follows the ``>`` could be compared with it.
        """
        after = self._angles(token)
        if after is None or self.tokens.fresh(after):
            return after
        if self._sign(after, "["):
            return after if self._sign(after + 1, "]") else None
        signs = self.kinds[after] == _SIGN and self.words[after] not in _STARTS_A_VALUE
        return after if signs or self.kinds[after] in (_TEXT, _END) else None

    def _type(self, token: int, end: int) -> int:
        """Where the type that starts at [token] ends."""
        # How many "?" of conditional types wait for their ":".
        choices = 0
        while token < end:
            kind, word = self.kinds[token], self.words[token]
            if self._sign(token, "|", "&", "-", "..."):
                token += 1
                continue
            if kind == _NAME and word in _TYPE_WORDS and not self._ends_type(token + 1):
                token += 1
                continue
            if self._sign(token, "<"):
                after = self._angles(token)
                if after is None:
                    return token
                token = after
                continue
            if self._sign(token, "(", "[", "{", "`"):
                takes = word == "(" and self._parameters(token)
                token = self.tokens.after(token)
                if takes and self._sign(token, "=>"):
                    token += 1
                    continue
            elif kind in (_NAME, _TEXT, _VALUE):
                token += 1
                if word == "import" and self._sign(token, "("):
                    token = self.tokens.after(token)
            else:
                return token
            # What may follow: ".name", "<arguments>", "[]" on the same line.
            while token < end:
                if self._sign(token, "."):
                    token += 2
                elif self._sign(token, "<"):
                    after = self._angles(token)
                    if after is None:
                        return token
                    token = after
                elif self._sign(token, "[") and not self.tokens.fresh(token):
                    token = self.tokens.after(token)
                else:
                    break
            tells = self._is(token, _NAME, "extends", "is") and not self.tokens.fresh(token)
            if tells or self._sign(token, "|", "&"):
                token += 1
            elif self._sign(token, "?"):
                choices += 1
                token += 1
            elif choices and self._sign(token, ":"):
                choices -= 1
                token += 1
            else:
                return token
        return end

    def _parameters(self, opening: int) -> bool:
        """Whether the ``(`` at [opening], where a type may start, holds what a function takes,
        and not a type in brackets, such as ``(() => void)``."""
        token = opening + 1
        if self._sign(token, ")", "..."):
            return True
        starts = self.kinds[token] == _NAME or self._sign(token, "{", "[")
        return starts and self._sign(self.tokens.after(token), ":", ",", "?", "=", ")")

    def _ends_type(self, token: int) -> bool:
        """Whether the word before [token] is a type by itself, though it can qualify another."""
        return self._sign(token, *",;)]}=>|&?:[") or self.kinds[token] == _END

    # Members

    def _members(self, name: str, opening: int, a_class: bool = False) -> None:
        """Define the members of the class, interface or type [name], whose ``{`` is [opening]."""
        closing = self.tokens.closing[opening]
        token = opening + 1
        while token < closing:
            if self._sign(token, ";", ","):
                token += 1
                continue
            if self._sign(token, "@"):
                token = self._decorator(token)
                continue
            while token + 1 < closing and self._modifies(token):
                token += 1
            if a_class and self._sign(token, "{"):
                # static { ... }
                token = self.tokens.after(token)
                continue
            token += self._sign(token, "*")
            token = self._member(name, token, closing, a_class)

    def _modifies(self, token: int) -> bool:
        """Whether [token] is a word such as ``static`` before a member's name, not the name."""
        if not self._is(token, _NAME, *_MODIFIERS) or self._sign(token + 1, *_NOT_A_NAME):
            return False
        # Of these words, only three may stand on the line above the name.
        return self.words[token] in ("get", "set", "static") or not self.tokens.fresh(token + 1)

    def _member(self, name: str, token: int, closing: int, a_class: bool) -> int:
        """Define the member that starts at [token]; where the next may start."""
        word = self.words[token]
        own = self.kinds[token] in (_NAME, _TEXT) and _IDENTIFIER.fullmatch(word)
        if not own and not self._sign(token, "[", "(", "<") and self.kinds[token] == _SIGN:
            return self.tokens.after(token)
        # A call of the type itself, "(order: Order): void", or "new (order: Order): Refund".
        unnamed = self._sign(token, "(", "<")
        after = token if unnamed else self.tokens.after(token)
        if not a_class and word == "new" and self._sign(after, "(", "<"):
            own = None
        # A type made from another can take the "?" away: { [Key in Name]-?: string }.
        after += self._sign(after, "+", "-")
        after += self._sign(after, "?", "!")
        if self._sign(after, "<"):
            after = self._angles(after) or after + 1
        if self._sign(after, "("):
            if own and not (a_class and word == "constructor"):
                self._define(f"{name}.{word}", "method", token)
            elif own:
                self._parameter_fields(name, after)
            after = self.tokens.after(after)
            if self._sign(after, ":"):
                after = self._type(after + 1, closing)
            return self.tokens.after(after) if self._sign(after, "{") else after
        if self._sign(after, ":"):
            after = self._type(after + 1, closing)
        kind = "field"
        if self._sign(after, "="):
            value = after + 1
            after = self._expression(value, closing)
            if self._kind_of(value, after) == "function":
                kind = "method"
        if own:
            self._define(f"{name}.{word}", kind, token)
        return max(after, token + 1)

    def _decorator(self, token: int) -> int:
        """The token after the decorator at [token], such as ``@field({ name: "total" })``."""
        after = self.tokens.after(token + 1)
        while self._sign(after, "."):
            after += 2
        if self._sign(after, "<"):
            after = self._angles(after) or after
        return self.tokens.after(after) if self._sign(after, "(") else after

    def _parameter_fields(self, name: str, opening: int) -> None:
        """Define the fields a constructor's parameters make: ``constructor(private db: Db)``."""
        closing = self.tokens.closing[opening]
        token = opening + 1
        while token < closing:
            while self._sign(token, "@"):
                token = self._decorator(token)
            field = token
            while self._is(field, _NAME, *_PARAMETER_FIELD) and self.kinds[field + 1] == _NAME:
                field += 1
            if field > token:
                self._define(f"{name}.{self.words[field]}", "field", field)
            after = field + 1
            after += self._sign(after, "?")
            if self._sign(after, ":"):
                after = self._type(after + 1, closing)
            token = self._expression(after, closing) + 1

    def _cases(self, name: str, opening: int) -> None:
        """Define the members of the enum [name]."""
        closing = self.tokens.closing[opening]
        token = opening + 1
        while token < closing:
            if self.kinds[token] in (_NAME, _TEXT) and _IDENTIFIER.fullmatch(self.words[token]):
                self._define(f"{name}.{self.words[token]}", "field", token)
            token = self._expression(token, closing) + 1

    # Imports and exports

    def _from(self, token: int) -> str | None:
        """The module named by ``from "./money"`` at [token], if that is what is there."""
        if self._is(token, _NAME, "from") and self.kinds[token + 1] == _TEXT:
            return self.words[token + 1]
        return None

    def _listed(self, opening: int):
        """``(name, the name after "as")`` for each item of an import's or export's ``{}``."""
        closing = self.tokens.closing[opening]
        item: list[str] = []
        for token in range(opening + 1, closing + 1):
            if token < closing and not self._sign(token, ","):
                self._declared.add(token)
                item.append(self.words[token])
                continue
            if len(item) in (2, 4) and item[0] in ("type", "typeof"):
                del item[0]
            if len(item) == 1:
                yield item[0], item[0]
            elif len(item) == 3 and item[1] == "as":
                yield item[0], item[2]
            item = []

    def _import(self, token: int) -> int:
        """Read the ``import`` statement at [token]; where to go on."""
        after = token + 1
        if self._sign(after, "(", "."):
            # import("./money") and import.meta are expressions: see _expressions.
            return after
        line = self.tokens.line_of(token)
        if self.kinds[after] == _TEXT:
            self.imports.append((self.words[after], [], line, None))
            return after + 1
        if (
            self._is(after, _NAME, "type", "typeof", "defer", "source")
            and (self.kinds[after + 1] == _NAME or self._sign(after + 1, "{", "*"))
            and (self._from(after + 1) is None or self._from(after + 2) is not None)
        ):
            after += 1
        names: list[tuple[str, str | None]] = []
        whole = None
        if self.kinds[after] == _NAME:
            called = self.words[after]
            after += 1
            if self._sign(after, "="):
                # import Money = require("./money"): see _required.
                return after + 1
            names.append(("default", called))
            self._declared.add(after - 1)
            after += self._sign(after, ",")
        if self._sign(after, "*"):
            whole = self.words[after + 2]
            self._declared.add(after + 2)
            after += 3
        elif self._sign(after, "{"):
            names += self._listed(after)
            after = self.tokens.after(after)
        module = self._from(after)
        if module is None:
            return after
        self.imports.append((module, names, line, whole))
        return after + 2

    def _export(self, token: int, end: int, prefix: str) -> int:
        """Read the ``export`` statement at [token]; where to go on."""
        after = token + 1
        while self._sign(after, "@"):
            after = self._decorator(after)
        if self._is(after, _NAME, "default"):
            return self._default(after + 1, end) if not prefix else after + 1
        if self._sign(after, "="):
            self._gives(MODULE, after + 1, end)
            return after + 1
        if self._is(after, _NAME, "as"):
            # export as namespace Money;
            return after + 3
        listed = after + (self._is(after, _NAME, "type") and self._sign(after + 1, "{", "*"))
        if self._sign(listed, "{", "*"):
            return self._export_list(token, listed) if not prefix else self.tokens.after(listed)
        if self._is(after, _NAME, "import"):
            given = after + 1
            if self.kinds[given] == _NAME and self._sign(given + 1, "="):
                self.exports.append((self.words[given], self.words[given], None))
            return self._import(after)
        return self._declaration(after, end, prefix, exported=True) or after

    def _export_list(self, token: int, listed: int) -> int:
        line = self.tokens.line_of(token)
        if self._sign(listed, "{"):
            pairs = list(self._listed(listed))
            after = self.tokens.after(listed)
        else:
            after = listed + 1
            given = "*"
            if self._is(after, _NAME, "as"):
                given = self.words[after + 1]
                after += 2
            pairs = [("*", given)]
        module = self._from(after)
        self.exports += [(given, name, module) for name, given in pairs]
        if module is None:
            return after
        self.imports.append((module, [(name, None) for name, _ in pairs], line, None))
        return after + 2

    def _default(self, token: int, end: int) -> int:
        """Read what follows ``export default``, at [token]; where to go on."""
        while self._sign(token, "@"):
            token = self._decorator(token)
        name = token
        while self._is(name, _NAME, "async", "abstract", "function", "class", "interface"):
            name += 1
        if name > token:
            name += self._sign(name, "*")
            after = self._declaration(token, end, "", exported=False)
            named = self.kinds[name] == _NAME and self.words[name] not in ("extends", "implements")
            if named and after is not None:
                self.exports.append(("default", self.words[name], None))
            return after if after is not None else name
        self._gives("default", token, end)
        return token

    def _gives(self, given: str, value: int, end: int) -> None:
        """Note that the file gives the value at [value] under the name [given], when it is a
        name of the file, or a component handed to a function that gives it back changed, such
        as ``memo(Button)``."""
        after = self._expression(value, end)
        value = self._unwrapped(value, after)
        if self._named(value) and (value + 1 == after or not self._ends_name(value + 1)):
            self._declared.add(value)
            self.exports.append((given, self.words[value], None))
            return
        last = after - 1
        alone = self._sign(last, ")") and self.tokens.opening[last] == last - 2
        # A component's name starts with a capital.  What another function gives back, such as
        # createStore(reducer), is not what it was handed.
        if alone and self._named(last - 1) and self.words[last - 1][0].isupper():
            self._handed.append((given, self.words[last - 1], None))

    def _ends_name(self, token: int) -> bool:
        return not self._is(token, _NAME, "as", "satisfies") and not self._sign(token, ")")

    def _common_js(self, token: int, end: int) -> int:
        """Read ``module.exports = ...`` or ``exports.name = ...`` at [token]; where to go on."""
        targets: list[tuple[str, int]] = []
        while True:
            target = self._target(token)
            if target is None:
                break
            given, at, equals = target
            targets.append((given, at))
            token = equals + 1
        if not targets:
            return token + 1
        after = self._expression(token, end)
        value = self._unwrapped(token, after)
        # "exports.pay = pay = function () {}" gives the file's own pay.
        alone = self._named(value) and (value + 1 == after or self._sign(value + 1, "="))
        module = self._required_whole(value, after)
        for given, at in targets:
            if module is not None:
                self.exports.append((given, MODULE, module))
                if given == MODULE:
                    self.exports.append(("*", "*", module))
            elif alone:
                self._declared.add(value)
                self.exports.append((given, self.words[value], None))
            elif given == MODULE:
                self._whole(value, after)
            elif given != "__esModule" and not self._is(value, _NAME, "undefined", "void"):
                self._define_value(given, at, value, after, exported=True)
                self.exports.append((given, given, None))
        return token

    def _required_whole(self, value: int, end: int) -> str | None:
        """The module of ``require("./money")``, when that is the whole of the value."""
        if self._is(value, _NAME, "require") and self._sign(value + 1, "(") and value + 4 == end:
            return self.words[value + 2] if self.kinds[value + 2] == _TEXT else None
        return None

    def _target(self, token: int) -> tuple[str, int, int] | None:
        """``(name given, its token, the "=")`` for ``module.exports =`` or ``exports.name =``."""
        at = token
        if self._is(token, _NAME, "module") and self._is(token + 2, _PROPERTY, "exports"):
            token += 3
        elif self._is(token, _NAME, "exports"):
            token += 1
        else:
            return None
        given = MODULE
        if self._sign(token, ".") and self.kinds[token + 1] == _PROPERTY:
            given, at = self.words[token + 1], token + 1
            token += 2
        return (given, at, token) if self._sign(token, "=") else None

    def _whole(self, value: int, end: int) -> None:
        """Read the value of ``module.exports``: one thing, or an object of what the file gives."""
        if not self._sign(value, "{"):
            starts = value + self._is(value, _NAME, "async")
            named = starts + 1 + self._sign(starts + 1, "*")
            word = self.words[named]
            made = self._is(starts, _NAME, "class", "function") and self._kind_of(value, end)
            if made and self.kinds[named] == _NAME and word not in ("extends", "implements"):
                self._define_value(word, named, value, end, exported=False)
                self.exports.append((MODULE, word, None))
            else:
                self._gives(MODULE, value, end)
            return
        closing = self.tokens.closing[value]
        token = value + 1
        while token < closing:
            while self._is(token, _NAME, "async", "get") and not self._sign(
                token + 1, *_NOT_A_NAME
            ):
                token += 1
            token += self._sign(token, "*")
            word, after = self.words[token], self.tokens.after(token)
            own = self.kinds[token] in (_NAME, _TEXT) and _IDENTIFIER.fullmatch(word)
            # "__proto__: null" sets what the object is made from, and is no property of it.
            if own and word != "__proto__":
                self._property(word, token, after, closing)
            token = self._expression(token, closing) + 1

    def _property(self, word: str, token: int, after: int, closing: int) -> None:
        """Read the property [word] of the object that ``module.exports`` is given."""
        if self._sign(after, ",") or after == closing:
            self._declared.add(token)
            self.exports.append((word, word, None))
        elif self._sign(after, "("):
            self._define(word, "function", token)
            self.exports.append((word, word, None))
        elif self._sign(after, ":"):
            value = after + 1
            end = self._expression(value, closing)
            if self._named(value) and value + 1 == end:
                self._declared.add(value)
                self.exports.append((word, self.words[value], None))
            else:
                self._define_value(word, token, value, end, exported=True)
                self.exports.append((word, word, None))

    # What the code reads

    def _expressions(self) -> None:
        """Read every token: the names used, the modules required, and the tests."""
        for token in range(self.tokens.count):
            kind, word = self.kinds[token], self.words[token]
            if kind in (_PROPERTY, _ATTRIBUTE):
                self.uses.add(f".{word}")
                continue
            if kind != _NAME:
                continue
            calls = self._sign(token + 1, "(") and self.kinds[token + 2] == _TEXT
            if word in ("require", "import") and calls and self._sign(token + 3, ")", ","):
                self._required(token)
            if token in self._declared or word in _KEYWORDS:
                continue
            if word in ("test", "it") and self._is_test(token):
                self.tests += 1
            self._use(token, word)

    def _use(self, token: int, word: str) -> None:
        """Note the name at [token] among those used, unless it is a key or is declared here."""
        optional = self._sign(token + 1, "?") and self._sign(token + 2, ":")
        if optional or (self._sign(token + 1, ":") and self._sign(token - 1, "{", ",", "(")):
            self.uses.add(f".{word}")
            return
        if self._sign(token + 1, "(") and self._sign(self.tokens.after(token + 1), "{"):
            # A method of an object: refund() { ... }
            return
        if token:
            before = token - 1 - self._sign(token - 1, "*")
            if self._is(before, _NAME, *_DECLARES) and not self.tokens.fresh(token):
                return
            if word in _BETWEEN and self._begins(token, -1) and not self.tokens.fresh(token):
                return
        following = self.kinds[token + 1] == _NAME and self.words[token + 1] not in _BETWEEN
        if following and not self.tokens.fresh(token + 1):
            # Two names side by side: the first is a word such as "type", "async" or "get".
            return
        self.uses.add(word)
        if self._sign(token - 1, "{", ",") and self._sign(token + 1, "}", ",", "="):
            # A key and a name at once: { refund }
            self.uses.add(f".{word}")
        after = token + 1
        # No name that a question asks about is longer, and a chain of thousands is data.
        for _ in range(_LONGEST_CHAIN):
            after += self._sign(after, "!")
            if not self._sign(after, ".", "?.") or self.kinds[after + 1] != _PROPERTY:
                return
            word += f".{self.words[after + 1]}"
            self.uses.add(word)
            after += 2

    def _is_test(self, token: int) -> bool:
        """Whether [token] calls ``test`` or ``it``, or the like of ``it.only`` and ``it.each``."""
        after = token + 1
        while self._sign(after, ".") and self.words[after + 1] in _TEST_WORDS:
            made = self.words[after + 1] in _MAKES_TESTS
            after += 2
            if made and self._sign(after, "<"):
                after = self._angles(after) or after
            if made and self._sign(after, "(", "`"):
                after = self.tokens.after(after)
            elif made and self.kinds[after] == _TEXT:
                after += 1
        # A method called "test" is followed by its body, or by the type of what it returns.
        called = self._sign(after, "(") and not self._sign(after + 1, ")")
        body = self._sign(self.tokens.after(after), "{", ":") and self.kinds[after + 1] != _TEXT
        return called and not body

    def _required(self, token: int) -> None:
        """Note the module that ``require("./money")`` or ``import("./money")`` at [token] names,
        with what the code takes from it as far as it says so on the spot."""
        dynamic = self.words[token] == "import"
        after = self.tokens.after(token + 1)
        first = token
        while first:
            if self._is(first - 1, _NAME, "await"):
                first -= 1
            elif self._sign(first - 1, "(") and not self._begins(first - 1, -1):
                if self.tokens.closing[first - 1] != after:
                    break
                first, after = first - 1, after + 1
            else:
                break
        names: list[tuple[str, str | None]] = []
        whole = None
        target = first - 2 if first > 1 and self._sign(first - 1, "=", "??=", "||=") else None
        if self._sign(after, ".") and self.kinds[after + 1] == _PROPERTY:
            taken = self.words[after + 1]
            if dynamic and taken == "then" and self._sign(after + 2, "("):
                whole = self._given(after + 3, names)
            else:
                here = target is not None and self.kinds[target] == _NAME and self._ends(after + 2)
                names.append((taken, self.words[target] if here else None))
        elif target is not None and self._ends(after):
            whole = self._given(target, names)
            if whole and not dynamic:
                names.append((MODULE, whole))
        elif dynamic and first == token and self._sign(token - 1, "=>"):
            # () => import("./Page"), which a router or lazy() calls for the module's default.
            names.append(("default", None))
        self.imports.append((self.words[token + 2], names, self.tokens.line_of(token), whole))

    def _given(self, token: int, names: list[tuple[str, str | None]]) -> str | None:
        """What the code calls the module given to the variable, pattern or function at [token];
        for a pattern, each name it takes is added to [names] instead."""
        token = self.tokens.opening.get(token, token)
        if self._is(token, _NAME, "async") and not self._sign(token + 1, "="):
            token += 1
        if self._sign(token, "("):
            token += 1
        if self._sign(token, "{"):
            names += self._taken(token)
            return None
        return self.words[token] if self.kinds[token] == _NAME else None

    def _taken(self, opening: int):
        """``(name taken, name here)`` for each name a pattern takes: ``{ refund, total: sum }``."""
        closing = self.tokens.closing[opening]
        token = opening + 1
        while token < closing:
            if self.kinds[token] in (_NAME, _TEXT):
                called = token + 2 if self._sign(token + 1, ":") else token
                name = self.words[called] if self.kinds[called] == _NAME else None
                yield self.words[token], name
            token = self._expression(token, closing) + 1


_KEYWORDS = _BEFORE_A_VALUE - {"of"} | {
    *("break", "catch", "class", "const", "continue", "debugger", "enum", "export", "extends"),
    *("false", "finally", "for", "function", "if", "import", "let", "null", "static", "super"),
    *("switch", "this", "true", "try", "undefined", "var", "while", "with"),
}
_DECLARES = frozenset(
    {"class", "const", "enum", "function", "interface", "let", "namespace", "var"}
)
_BETWEEN = frozenset({"as", "extends", "from", "in", "instanceof", "is", "of", "satisfies"})
"""The words that stand between two names."""
_TEST_WORDS = frozenset(
    {"concurrent", "each", "fail", "failing", "fails", "fixme", "for", "only", "runIf"}
    | {"sequential", "skip", "skipIf", "slow", "todo"}
)
_MAKES_TESTS = frozenset({"each", "for", "runIf", "skipIf"})
"""What is called first, and gives back what takes the test's name."""
_LONGEST_CHAIN = 16
"""How many names after a dot are read as one dotted name."""
_IDENTIFIER = re.compile(r"(?!\d)[\w$]+")


_FOLDERS_LEFT_OUT = frozenset({"node_modules", "dist"})
"""Other people's code, and a build's output, whether git tracks them or not."""
_MINIFIED = re.compile(r"[-.]min\.[cm]?js$")
_DENSE = 60
"""How many tokens a line may hold, over the whole of a long file, before the file is taken for
minified.  Code that people write has some 5 to 25, and minified code has hundreds."""
_LARGE = 100_000
"""How many characters make a file large enough to be counted before it is read, by the signs that
are on every line of code: the tokens of a megabyte on one line take seconds, and a hundred times
the file's size in memory."""
_GENERATED = re.compile(
    r"\W*(?:this (?:file|code) (?:is|was) |code )?generated (?:by|from|with|using)\b"
    r"|.*?(?:@generated|\bauto(?:matically)?[- ]?generated)\b",
    re.IGNORECASE,
)
_SAID_TWICE = (
    re.compile(r"\bgenerated\b", re.IGNORECASE),
    re.compile(r"\bdo not (?:edit|modify)\b", re.IGNORECASE),
)
"""What a line says, one and the other, of a file that nobody should change by hand."""


def _generated(comment: str) -> bool:
    """Whether [comment], which a file starts with, says that a tool made the file.

    Read line by line: one pattern over a long comment takes time that grows with its square.
    """
    return any(
        _GENERATED.match(line) or all(said.search(line) for said in _SAID_TWICE)
        for line in comment.splitlines()
    )


def read(path: str, source: bytes) -> _File:
    """What the file [path], whose bytes are [source], holds.  Raises Unreadable or LeftOut."""
    if not _FOLDERS_LEFT_OUT.isdisjoint(path.split("/")):
        raise LeftOut("built or installed")
    if _MINIFIED.search(path):
        raise LeftOut("minified")
    try:
        text = source.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise Unreadable(f"line {source[: error.start].count(10) + 1}: not UTF-8") from None
    if "\r" in text:
        # A line may end with a return alone, which would otherwise make one comment of the rest.
        text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.count("\n") + 1
    if len(text) > _LARGE and sum(map(text.count, "(){}[];,")) > _DENSE * lines:
        raise LeftOut("minified")
    # In a file that can hold no JSX, a "<" where a value may start opens type parameters.
    tokens = _Tokens(text, jsx=not path.endswith((".ts", ".mts", ".cts")))
    # A generator says so in the comment a file starts with.
    if _generated(text[: tokens.starts[0]]):
        raise LeftOut("generated")
    if tokens.count > 500 and tokens.count > _DENSE * lines:
        raise LeftOut("minified")
    return _File(tokens)


# The languages

SECTION = "javascript"
LANGUAGES = {
    "JavaScript": (".js", ".mjs", ".cjs", ".jsx"),
    "TypeScript": (".ts", ".mts", ".cts", ".tsx"),
}
ENDINGS = (*LANGUAGES["JavaScript"], *LANGUAGES["TypeScript"])
SEPARATOR = "/"
UNSEEN = (
    "An import whose path is worked out at run time is not seen, nor is one in a page or a "
    "component file, such as .html, .vue, .svelte or .astro."
)
UNIMPORTED = "without an import"
CAUTIOUS = True
SIGNS = (".",)
TWICE = frozenset({"class", "function"})
FOLLOWED = False
# A star and the module it is taken from are nearly always on one line; so is a package that is the
# whole of what a file gives.
GIVING = r"(\*|module\.exports[[:space:]]*=).*(from|require)"


# Names, with --since

_WORD = re.compile(r"\w+")
# What defines something in a comment: its name may stand behind a long description.
_DEFINED_IN_A_COMMENT = re.compile(
    r"@(?:callback|class|enum|event|func(?:tion)?|interface|memberof|method|mixin|name|namespace"
    r"|prop(?:erty)?|typedef)\b"
)
# What a module is called without: "./money" is "./money.ts", "./money.d.ts" or "./money/index.ts".
_ENDING = re.compile(r"(?:\.d)?\.[cm]?[jt]sx?$")


def definitions(path: str, source: bytes) -> dict[tuple[str, ...], bool] | None:
    """The names [source] defines at its top, and the methods of its classes, each with whether it
    is a class or holds names as one does.  None when [source] cannot be read."""
    try:
        file = read(path, source)
    except LeftOut:
        return {}
    except Unreadable:
        return None
    found: dict[tuple[str, ...], bool] = {}
    for name, kind, _ in file.defines:
        if kind != "field":
            parts = tuple(name.split("."))
            found[parts] = kind in HOLDS_NAMES or found.get(parts, False)
    return found


def bindings(path: str, source: bytes) -> set[tuple[str, ...]] | None:
    """The names [source] defines, and every word in it outside its comments.

    A scanner cannot tell every way in which a name is made: a key of an object, a function
    inside another, the text that names an event.  So a word that is there at all may be the name.
    So may one in a comment that defines a type, as ``@typedef`` does where the code has none.
    None when [source] cannot be read, is not what somebody wrote, or gives on all of a package.
    """
    try:
        file = read(path, source)
    except (LeftOut, Unreadable):
        return None
    given_on = [module for _, name, module in file.exports if name == "*" and module]
    if not all(module.startswith(".") for module in given_on):
        return None
    found = {tuple(name.split(".")) for name, _, _ in file.defines}
    tokens = file.tokens
    for kind, word in zip(tokens.kinds, tokens.words, strict=True):
        if kind != _SIGN:
            found.update((part,) for part in _WORD.findall(word))
    end = 0
    for tag in _DEFINED_IN_A_COMMENT.finditer(tokens.text):
        # From the tag to the code after it, however long the comments between are.
        if tag.start() >= end:
            end = tokens.starts[bisect.bisect_left(tokens.starts, tag.start())]
            found.update((part,) for part in _WORD.findall(tokens.text, tag.start(), end))
    return found


_GIVEN_ON = re.compile(
    r"""^\s*(?:export\s*\*\s*from\s*|module\.exports\s*=\s*require\s*\(\s*)["'](?![./])([^"']+)["']""",
    re.MULTILINE,
)


def given_on(text: str) -> set[str]:
    """The packages that [text], lines of code, gives on the whole of."""
    return set(_GIVEN_ON.findall(text))


def prefixes(path: str) -> frozenset[str]:
    """What can come before a name defined in the file at [path]: ``money`` for
    ``src/money.ts`` and ``src/money/index.ts``, and the folder it is in, whose ``index`` may give
    the name on: ``shop`` for ``src/shop/money.ts``."""
    parts = _module(path).split("/")
    return frozenset(
        ".".join(held[start:]) for held in (parts, parts[:-1]) for start in range(len(held))
    )


def called(root: Path, path: str, source: bytes) -> frozenset[str]:
    return frozenset()


def _module(path: str) -> str:
    """What an import calls the file at [path], from the root: ``src/money``, with no ending."""
    module = _ENDING.sub("", path)
    return module.removesuffix("/index")


# The atlas: one file

_CONFIG = re.compile(r"[jt]sconfig(?:\.[\w-]+)*\.json")
_OPTIONS = ("baseUrl", "outDir", "paths", "rootDir")
"""What the options in a ``tsconfig.json`` say of where an import leads."""
_PACKAGE = "package.json"
_MAINS = ("source", "module", "main", "types", "typings")
"""What in a ``package.json`` without ``exports`` names the file its importers reach."""
_NEEDS = ("peerDependencies", "optionalDependencies", "devDependencies", "dependencies")
"""Where a ``package.json`` names the packages its own files may import, the last to be believed."""


def indexed(path: str) -> bool:
    """The files of code outside ``node_modules`` and ``dist``, and each ``tsconfig.json`` and
    ``package.json``."""
    *folders, name = path.split("/")
    if not _FOLDERS_LEFT_OUT.isdisjoint(folders):
        return False
    return name.endswith(ENDINGS) or name == _PACKAGE or _CONFIG.fullmatch(name) is not None


def entry(path: str, source: bytes) -> dict:
    """What the file [path], whose bytes are [source], defines, imports, exports and uses."""
    try:
        if not path.endswith(ENDINGS):
            return (_package_entry if posixpath.basename(path) == _PACKAGE else _config_entry)(
                source
            )
        file = read(path, source)
    except LeftOut as why:
        return {"left out": str(why)}
    except Unreadable as error:
        return {"error": str(error)}
    types_only = {"declares": True} if re.search(r"\.d\.[cm]?ts$", path) else {}
    return {
        **types_only,
        "defines": sorted([list(found) for found in file.defines], key=lambda item: item[2]),
        "exports": [list(found) for found in file.exports],
        "imports": [
            [module, [list(name) for name in names], line, whole]
            for module, names, line, whole in sorted(file.imports, key=lambda item: item[2])
        ],
        "tests": file.tests,
        "uses": sorted(file.uses),
    }


def _config_entry(source: bytes) -> dict:
    """What a ``tsconfig.json`` says of where imports lead: JSON that may hold comments."""
    try:
        tokens = _Tokens(source.decode("utf-8-sig"), jsx=False)
    except UnicodeDecodeError:
        raise Unreadable("line 1: not UTF-8") from None
    said = _literal(tokens, 0)
    if not isinstance(said, dict):
        return {}
    options = said.get("compilerOptions")
    options = options if isinstance(options, dict) else {}
    found = {key: options[key] for key in _OPTIONS if options.get(key)}
    extends = said.get("extends")
    found["extends"] = [extends] if isinstance(extends, str) else extends or []
    references = said.get("references")
    found["references"] = [
        other["path"]
        for other in (references if isinstance(references, list) else [])
        if isinstance(other, dict) and isinstance(other.get("path"), str)
    ]
    return {key: value for key, value in found.items() if value}


def _package_entry(source: bytes) -> dict:
    """What a ``package.json`` says of its package: its name and version, the files that ``shop``
    and ``shop/money`` reach, each path under every condition it is written for, the packages it
    needs, each with where that is to come from, and the folders of its workspace."""
    try:
        said = json.loads(source.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        return {}
    if not isinstance(said, dict):
        return {}
    needs: dict[str, str] = {}
    for key in _NEEDS:
        named = said.get(key)
        if isinstance(named, dict):
            needs |= {name: where for name, where in named.items() if isinstance(where, str)}
    held = said.get("workspaces")
    held = held.get("packages") if isinstance(held, dict) else held
    folders = [path for path in held if isinstance(path, str)] if isinstance(held, list) else []
    version = said.get("version") if isinstance(said.get("version"), str) else ""
    found: dict = {"needs": needs, "version": version, "workspaces": folders}
    found = {key: value for key, value in found.items() if value}
    name = said.get("name")
    if not isinstance(name, str):
        return found
    exports = said.get("exports")
    if exports:
        found["exports"] = True
    if not isinstance(exports, dict) or not all(key.startswith(".") for key in exports):
        exports = {".": exports}
    gives = {key: list(_paths(value)) for key, value in exports.items()}
    gives.setdefault(".", []).extend(said[key] for key in _MAINS if isinstance(said.get(key), str))
    return {**found, "name": name, "gives": {key: paths for key, paths in gives.items() if paths}}


def _paths(value: object):
    """Each path in [value], a path, or a list or an object that holds more."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict | list):
        for held in value.values() if isinstance(value, dict) else value:
            yield from _paths(held)


def _literal(tokens: _Tokens, token: int) -> object:
    """The text, list or object at [token]; None for any other value, which nothing here needs."""
    word = tokens.words[token]
    if tokens.kinds[token] == _TEXT:
        return word
    if token not in tokens.closing:
        return None
    closing = tokens.closing[token]
    items: list = []
    held: dict = {}
    token += 1
    while token < closing:
        if word == "{":
            held[tokens.words[token]] = _literal(tokens, token + 2)
            token += 2
        else:
            items.append(_literal(tokens, token))
        token = tokens.after(token) + 1
    return held if word == "{" else items


# The atlas: the files together

_TRIED = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".d.ts", ".d.mts", ".d.cts")
"""What an import may leave out of a file's name, the source before what was built from it."""
_WRITTEN_FOR = {
    ".js": (".ts", ".tsx", ".d.ts"),
    ".jsx": (".tsx", ".d.ts"),
    ".mjs": (".mts", ".d.mts"),
    ".cjs": (".cts", ".d.cts"),
}
"""What TypeScript finds for an import that names the file the source is built to."""
_NODES_OWN = frozenset(
    {"assert", "async_hooks", "buffer", "child_process", "cluster", "console", "constants"}
    | {"crypto", "dgram", "diagnostics_channel", "dns", "domain", "events", "fs", "http", "http2"}
    | {"https", "inspector", "module", "net", "os", "path", "perf_hooks", "process", "punycode"}
    | {"querystring", "readline", "repl", "stream", "string_decoder", "sys", "timers", "tls"}
    | {"trace_events", "tty", "url", "util", "v8", "vm", "wasi", "worker_threads", "zlib"}
)
"""The modules that come with Node, which no package of the same name stands in for."""
_IN_THE_REPOSITORY = re.compile(r"(workspace|file|link|portal):")
"""What says in a ``package.json`` that a package it needs is a folder beside it."""


def link(entries: dict[str, dict], settings: Settings) -> tuple[dict[str, str], list[Edge]]:
    """The path of each file without its ending, and each import that reaches a file."""
    linker = _Linker(entries)
    return linker.modules, linker.edges()


class _Linker:
    """Which file each import reaches."""

    def __init__(self, entries: dict[str, dict]) -> None:
        self.entries = entries
        self.files = {name for name in entries if name.endswith(ENDINGS)}
        self.modules = {name: _module(name) for name in self.files}
        self._configs: dict[str, dict] = {}
        self._built = self._built_folders()
        self._packages = {
            posixpath.dirname(name): said
            for name, said in entries.items()
            if posixpath.basename(name) == _PACKAGE
        }
        self._called: dict[str, list[str]] = {}
        """The folders of the packages that have each name."""
        for folder, said in self._packages.items():
            self._called.setdefault(said.get("name", ""), []).append(folder)

    def edges(self) -> list[Edge]:
        edges: list[Edge] = []
        for importer in sorted(self.files):
            read = self.entries[importer]
            for module, names, line, whole in read.get("imports", ()):
                target = self._target(importer, module)
                if target is not None and target != importer:
                    edges.append(self._edge(importer, target, module, names, line, whole))
        return edges

    def _edge(
        self, importer: str, target: str, module: str, names: list, line: int, whole: str | None
    ) -> Edge:
        given = {name for name, _, _ in self.entries[target].get("exports", ())}
        taken: list[tuple[str, str | None]] = []
        for name, here in names:
            if name == "default" and "default" not in given:
                # What CommonJS's module.exports sets is the default of an "import" statement.
                if MODULE not in given:
                    whole = whole or here
                    continue
                name = MODULE
            taken.append((name, here))
        passes: list[tuple[str, str]] = []
        for name, own, source in self.entries[importer].get("exports", ()):
            if source == module:
                taken.append((own, None))
                if own != "*":
                    passes.append((own, name))
            elif source is None:
                passes += [(there, name) for there, here in taken if here == own]
        return Edge(
            importer,
            target,
            line,
            tuple(dict.fromkeys(name for name, _ in taken)),
            module,
            whole,
            tuple(passes),
        )

    def _target(self, importer: str, module: str) -> str | None:
        """The file that importing [module] in [importer] reaches, if the repository has it.

        What starts with a dot is read from the importing file's folder.  Anything else is a
        package, unless ``paths`` or ``baseUrl`` in the nearest ``tsconfig.json`` says otherwise;
        and a package may be a folder of the repository, as in a workspace.
        """
        # A bundler reads what follows a "?" as how to import the file: "./worker.js?worker".
        module = module.split("?")[0]
        if module in (".", "..") or module.startswith(("./", "../")):
            return self._reached(posixpath.join(posixpath.dirname(importer), module))
        for path in _aliased(self._config_for(posixpath.dirname(importer)), module):
            found = self._reached(path)
            if found is not None:
                return found
        return self._in_package(importer, module)

    def _in_package(self, importer: str, module: str) -> str | None:
        """The file that [module] reaches when it is a package whose folder is in the repository,
        or a path in one: ``@shop/money`` or ``@shop/money/rates``."""
        parts = module.split("/")
        size = 2 if module.startswith("@") else 1
        name, inner = "/".join(parts[:size]), "/".join(parts[size:])
        folder = self._folder_of(importer, name)
        if folder is None:
            return None
        gives = self._packages[folder].get("gives", {})
        paths = list(_matched(gives, f"./{inner}" if inner else "."))
        # What it gives is often built, and then in no file here: the source has the same name.
        paths += [inner, f"src/{inner}"]
        reached = [self._reached(posixpath.join(folder, path)) for path in paths]
        found = [name for name in reached if name is not None]
        written = [name for name in found if ".d." not in posixpath.basename(name)]
        return next(iter(written or found), None)

    def _folder_of(self, importer: str, name: str) -> str | None:
        """The folder of the package that [importer] gets when it imports [name].

        That the repository holds a package of that name is not enough: one in test data may be
        called ``react``.  It is the one that a ``package.json`` above the importer says is a folder
        beside it, as ``workspace:*`` and ``file:../money`` do; or one of the workspace the importer
        is in, unless the version asked for is another; or the importer's own, which Node reads by
        its name when it has ``exports``.  When that leaves two, it says nothing.
        """
        folders = self._called.get(name)
        if not folders or name in _NODES_OWN:
            return None
        above = _above(posixpath.dirname(importer))
        held = [folder for folder in above if folder in self._packages]
        own = self._packages[held[0]] if held else {}
        if own.get("name") == name and own.get("exports") and name not in own.get("needs", {}):
            return held[0]
        for folder in held:
            where = self._packages[folder].get("needs", {}).get(name)
            if where is None:
                continue
            by = _IN_THE_REPOSITORY.match(where)
            if by is None:
                folders = [there for there in folders if self._suits(there, where)]
            elif by.group(1) == "workspace":
                return folders[0] if len(folders) == 1 else None
            else:
                path = posixpath.normpath(posixpath.join(folder, where[by.end() :]))
                return path if path in folders else None
            break
        folders = [there for there in folders if any(self._holds(top, there) for top in held)]
        return folders[0] if len(folders) == 1 else None

    def _suits(self, folder: str, where: str) -> bool:
        """Whether the package in [folder] may be the version that [where] asks for: ``*``, or one
        that starts with the same number, as ``^2.1.0`` and 2.4.0 do."""
        asked = re.fullmatch(r"[\^~>=v ]*(\d+)\b[^:/]*", where)
        version = self._packages[folder].get("version", "")
        return where in ("*", "") or (
            asked is not None and version.partition(".")[0] == asked.group(1)
        )

    def _holds(self, top: str, folder: str) -> bool:
        """Whether the package in [folder] is one of the workspace that [top]'s says it has."""
        within = f"{top}/" if top else ""
        if folder == top or not folder.startswith(within):
            return False
        inner = folder[len(within) :]
        inside = False
        for pattern in self._packages[top].get("workspaces", ()):
            if _covers(pattern.removeprefix("!"), inner):
                inside = not pattern.startswith("!")
        return inside

    def _reached(self, path: str) -> str | None:
        """The file at [path], as an import names it, or the source it is built from."""
        path = posixpath.normpath(path)
        found = self._file(path)
        if found is not None:
            return found
        for built, sources in self._built:
            if path.startswith(built + "/"):
                for source in sources:
                    found = self._file(posixpath.join(source, path[len(built) + 1 :]))
                    if found is not None:
                        return found
        return None

    def _file(self, path: str) -> str | None:
        if path in self.files:
            return path
        stem, ending = posixpath.splitext(path)
        candidates = [stem + other for other in _WRITTEN_FOR.get(ending, ())]
        candidates += [path + ending for ending in _TRIED]
        candidates += [posixpath.join(path, "index" + ending) for ending in _TRIED]
        return next(
            (name for name in map(posixpath.normpath, candidates) if name in self.files), None
        )

    def _built_folders(self) -> list[tuple[str, list[str]]]:
        """Each folder TypeScript builds to, with where its source may be: tests often import the
        built file, which git does not track."""
        found = []
        for name in sorted(set(self.entries) - self.files):
            config = self._config(name)
            if "outDir" in config:
                folder = posixpath.dirname(name)
                sources = [config.get("rootDir") or posixpath.join(folder, "src"), folder]
                found.append((config["outDir"], sources[:1] if "rootDir" in config else sources))
        return found

    def _config_for(self, folder: str) -> dict:
        """What the nearest ``tsconfig.json`` or ``jsconfig.json`` above [folder]'s files says."""
        if folder not in self._configs:
            names = [posixpath.join(folder, name) for name in ("tsconfig.json", "jsconfig.json")]
            held = [name for name in names if name in self.entries]
            if held:
                self._configs[folder] = self._config(held[0])
            else:
                above = posixpath.dirname(folder)
                self._configs[folder] = self._config_for(above) if folder else {}
        return self._configs[folder]

    def _config(self, name: str, below: tuple[str, ...] = ()) -> dict:
        """What the config [name] says, with what the ones it extends say where it does not.

        A folder in it is read from the config's own, so each comes back as a path from the root.
        """
        said = self.entries.get(name)
        if said is None or name in below:
            return {}
        folder = posixpath.dirname(name)
        found: dict = {}
        # A config may do no more than name the ones beside it, each for some of the files:
        # tsconfig.app.json and tsconfig.node.json.  A folder among them is another project.
        beside = [other for other in said.get("references", ()) if other.endswith(".json")]
        for other in (*beside, *said.get("extends", ())):
            if isinstance(other, str) and other.startswith("."):
                other = posixpath.normpath(posixpath.join(folder, other))
                other += "" if other.endswith(".json") else ".json"
                found.update(self._config(other, (*below, name)))
        for key in ("baseUrl", "outDir", "rootDir"):
            if isinstance(said.get(key), str):
                found[key] = posixpath.normpath(posixpath.join(folder, said[key]))
        if isinstance(said.get("paths"), dict):
            found["paths"] = said["paths"]
            found["folder"] = folder
        return found


def _above(folder: str):
    """[folder], and each folder above it up to the root, which is ``""``."""
    while folder:
        yield folder
        folder = posixpath.dirname(folder)
    yield ""


def _covers(pattern: str, folder: str) -> bool:
    """Whether [pattern] of a workspace, such as ``packages/*`` or ``apps/**``, is for [folder]."""
    parts = pattern.removeprefix("./").strip("/").split("/")
    written = "/".join(
        "(?:[^/]+/)*[^/]+" if part == "**" else re.escape(part).replace(r"\*", "[^/]*")
        for part in parts
    )
    return re.fullmatch(written, folder) is not None


def _aliased(config: dict, module: str):
    """Where ``paths`` and ``baseUrl`` of a ``tsconfig.json`` say that [module] may be."""
    start = config.get("baseUrl", config.get("folder", ""))
    for path in _matched(config.get("paths", {}), module):
        yield posixpath.join(start, path)
    if "baseUrl" in config:
        yield posixpath.join(config["baseUrl"], module)


def _matched(patterns: dict, module: str):
    """The paths that the pattern closest to [module] leads to, each ``*`` in them replaced by
    what the pattern's own stands for."""
    best: tuple[int, str, list] | None = None
    for pattern, targets in patterns.items():
        before, star, after = pattern.partition("*")
        if not star:
            fits = module == pattern
        else:
            fits = module.startswith(before) and module.endswith(after)
            fits = fits and len(module) >= len(before) + len(after)
        if fits and (best is None or len(before) > best[0]) and isinstance(targets, list):
            matched = module[len(before) : len(module) - len(after)] if star else ""
            best = (len(before), matched, targets)
    if best:
        for target in best[2]:
            if isinstance(target, str):
                yield target.replace("*", best[1], 1)


def given(entry: dict, name: str) -> list[str]:
    """The names under which the file of [entry] exports its own [name]."""
    exports = entry.get("exports", ())
    return [exported for exported, own, source in exports if own == name and source is None]


def in_star(entry: dict, name: str) -> bool:
    """``export * from`` takes every name but the default."""
    return name not in ("default", MODULE)


def is_test(path: str) -> bool:
    *folders, name = path.split("/")
    return (
        not {"__tests__", "test", "tests"}.isdisjoint(folders)
        or re.search(r"(?:^|[._-])(?:test|spec)\.[cm]?[jt]sx?$", name) is not None
    )


def test_count(entry: dict) -> int:
    """How many tests are written with ``test("...")`` or ``it("...")``."""
    return entry.get("tests", 0)
