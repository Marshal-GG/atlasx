"""What the scanners of several languages share: tokens, brackets that pair, and scopes.

Python's standard library reads none of these languages.  Each has a scanner of its own, built on
this one: it tells code from text and comments, pairs every bracket, and reads the declarations
from what is left.  A file whose quotes or brackets do not come out even cannot be read, and
nothing is said about the names in it.
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from itertools import accumulate

# What a token is.  A bracket, an operator and a comma are all signs.
NAME = "name"
TEXT = "text"
"""A string, or a piece of one that holds code."""
VALUE = "value"
"""A number, or anything else that names nothing."""
SIGN = "sign"
END = "end"

_CLOSES = {")": "(", "]": "[", "}": "{"}
_COMMENT_PART = re.compile(r"/\*|\*/")
_LARGE = 100_000
"""How many characters make a file large enough to ask whether somebody wrote it."""
_DENSE = 60
"""How many brackets and commas a line may hold, over the whole of a large file."""


class Unreadable(Exception):
    """A file this reader cannot follow: not the language, or more than it knows."""


class LeftOut(Exception):
    """A file that nobody wrote as it is: what a generator made."""


@dataclass(frozen=True)
class Syntax:
    """How the text of a language is cut into tokens."""

    token: re.Pattern
    """What a token is, after any space and comments of one line.  Its groups, by number: a name,
    a sign, a whole text, a value, the start of a comment, the start of a text that may hold code,
    and the end."""
    text: Callable[[Tokens, int], int] | None = None
    """What reads the text that starts at a place and may hold code; where it ends."""
    nested: bool = True
    """Whether a comment may hold another."""


def syntax(
    names: str,
    signs: str,
    texts: str,
    values: str = r"\d[\w.]*",
    quotes: str = "(?!)",
    line_comment: str = r"//[^\n]*+",
    text: Callable[[Tokens, int], int] | None = None,
    nested: bool = True,
) -> Syntax:
    """The Syntax of a language from the patterns of its parts.

    What is tried first is what may be mistaken for a name: a text with a letter before it.  What
    may take long to find the end of, over and over, is for [quotes], and [text] to read.
    """
    space = rf"[\s\ufeff]*+(?:{line_comment}[\s\ufeff]*+)*+"
    pattern = (
        rf"{space}(?:(?P<text>{texts})|(?P<quote>{quotes})|(?P<name>{names})|(?P<comment>/\*)"
        rf"|(?P<value>{values})|(?P<sign>{signs})|(?P<end>\Z))"
    )
    return Syntax(re.compile(pattern), text, nested)


class Tokens:
    """The tokens of a file, in order, and which bracket closes which.

    The tokens inside a bracket, or in the code that a text holds, come between the two that
    enclose it, so whatever is not looked into can be stepped over.
    """

    def __init__(self, text: str, written: Syntax) -> None:
        self.text = text
        self.syntax = written
        self.kinds: list[str] = []
        self.words: list[str] = []
        self.starts: list[int] = []
        self.ends: list[int] = []
        self.closing: dict[int, int] = {}
        """The token that closes each bracket, by the token that opens it."""
        self.opening: dict[int, int] = {}
        self._newlines: list[int] | None = None
        # A script may name its interpreter on its first line.
        script = text.startswith("#!") and not text.startswith("#![")
        try:
            self.code((text + "\n").find("\n") if script else 0, inside=False)
        except RecursionError:
            raise Unreadable("line 1: nested too deeply") from None
        self.count = len(self.kinds)
        # What looks a few tokens ahead need not ask whether there are any.
        for _ in range(6):
            self.add(END, "", len(text), len(text))

    def line(self, at: int) -> int:
        """The line of the character [at], counted from 1."""
        if self._newlines is None:
            self._newlines = [found.start() for found in re.finditer("\n", self.text)]
        return bisect.bisect_left(self._newlines, at) + 1

    def line_of(self, token: int) -> int:
        return self.line(self.starts[token])

    def fresh(self, token: int) -> bool:
        """Whether [token] is the first on its line."""
        return token == 0 or "\n" in self.text[self.ends[token - 1] : self.starts[token]]

    def touches(self, token: int) -> bool:
        """Whether nothing stands between [token] and the one before it."""
        return token > 0 and self.ends[token - 1] == self.starts[token]

    def after(self, token: int) -> int:
        """The token after [token], and after all it encloses when it opens a bracket."""
        return self.closing.get(token, token) + 1

    def unreadable(self, at: int, why: str) -> Unreadable:
        return Unreadable(f"line {self.line(at)}: {why}")

    def add(self, kind: str, word: str, start: int, end: int) -> int:
        self.kinds.append(kind)
        self.words.append(word)
        self.starts.append(start)
        self.ends.append(end)
        return len(self.kinds) - 1

    def pair(self, opens: int, closes: int) -> None:
        self.closing[opens] = closes
        self.opening[closes] = opens

    def held(self, start: int, at: int, sign: str) -> int:
        """Read the code that a text holds, from [at] to its ``}`` or ``)``; where that ends.
        [sign], which opens it, starts at [start]."""
        opens = self.add(SIGN, sign, start, at)
        end = self.code(at, inside=True, closes=")" if sign[-1] == "(" else "}")
        self.pair(opens, len(self.kinds) - 1)
        return end

    def comment(self, at: int) -> int:
        """Where the comment that starts at [at] ends."""
        if not self.syntax.nested:
            end = self.text.find("*/", at + 2)
            if end < 0:
                raise self.unreadable(at, "a comment is never closed")
            return end + 2
        depth, end = 0, at
        while True:
            part = _COMMENT_PART.search(self.text, end)
            if part is None:
                raise self.unreadable(at, "a comment is never closed")
            depth += 1 if part.group() == "/*" else -1
            end = part.end()
            if not depth:
                return end

    def code(self, at: int, inside: bool, closes: str = "}") -> int:
        """Read code from [at] to the end, or to what [closes] it when it is [inside] a text;
        where that ends."""
        text = self.text
        match = self.syntax.token.match
        stack: list[int] = []
        kinds, words, starts, ends = self.kinds, self.words, self.starts, self.ends
        while True:
            found = match(text, at)
            if found is None:
                at = re.compile(r"\s*").match(text, at).end()
                raise self.unreadable(at, f"{text[at]!r} is not read as code")
            kind = found.lastgroup
            start, end = found.span(kind)
            at = end
            if kind == SIGN:
                word = found.group(kind)
                if word in _CLOSES:
                    if not stack:
                        if inside and word == closes:
                            self.add(SIGN, word, start, end)
                            return end
                        raise self.unreadable(start, f"{word} closes nothing")
                    opened = stack.pop()
                    if words[opened][-1] != _CLOSES[word]:
                        raise self.unreadable(start, f"{word} closes a {words[opened]}")
                    self.pair(opened, len(kinds))
                elif word[-1] in "([{":
                    stack.append(len(kinds))
            elif kind == "comment":
                at = self.comment(start)
                continue
            elif kind == "quote":
                at = self.syntax.text(self, start)
                continue
            elif kind == END:
                if stack:
                    opened = stack[-1]
                    raise self.unreadable(starts[opened], f"{words[opened]} is never closed")
                if inside:
                    raise self.unreadable(start, f"a {closes} is missing")
                return end
            else:
                word = found.group(kind)
            kinds.append(kind)
            words.append(word)
            starts.append(start)
            ends.append(end)


class Scopes:
    """Where names that are not the file's own top are declared, such as parameters: a name read
    inside one of its scopes is that one, and none that another file gives."""

    def __init__(self) -> None:
        self._held: dict[str, list[tuple[int, int, bool]]] = {}
        self._reach: dict[str, list[int]] = {}
        """How far each scope of a name, and any before it, goes."""

    def add(self, name: str, first: int, last: int, member: bool = False) -> None:
        self._held.setdefault(name, []).append((first, last, member))
        self._reach.pop(name, None)

    def of(self, name: str, token: int) -> bool | None:
        """Whether [name], read at [token], is a member of what is around it; False when it is a
        local name, and None when it is neither.  The scope that starts last says so."""
        held = self._held.get(name)
        if held is None:
            return None
        reach = self._reach.get(name)
        if reach is None:
            held.sort()
            reach = self._reach[name] = list(accumulate((last for _, last, _ in held), max))
        at = bisect.bisect_right(held, (token, float("inf"), True)) - 1
        while at >= 0 and reach[at] >= token:
            _, last, member = held[at]
            if last >= token:
                return member
            at -= 1
        return None


class Reading:
    """A file's tokens, with what every language asks of them."""

    def __init__(self, tokens: Tokens) -> None:
        self.tokens = tokens
        self.kinds, self.words = tokens.kinds, tokens.words
        self.defines: list[tuple[str, str, int]] = []
        """``(qualified name, kind, line)`` of each definition."""
        self.uses: set[str] = set()
        """Every name the code reads; one read after a dot, or as a key, is there with its dot."""
        self.declared: set[int] = set()
        """The tokens that name something where it is declared, which is not a use of it."""
        self.scopes = Scopes()
        self._seen: set[str] = set()
        self._closed: dict[int, int | None] = {}
        self._around: list[int | None] | None = None

    def is_name(self, token: int, *words: str) -> bool:
        return self.kinds[token] == NAME and (not words or self.words[token] in words)

    def sign(self, token: int, *signs: str) -> bool:
        return self.kinds[token] == SIGN and self.words[token] in signs

    def define(self, name: str, kind: str, token: int) -> None:
        """Note a definition; what has the same name in the same place, as a getter and its setter
        or two overloads do, is one."""
        self.declared.add(token)
        if name not in self._seen:
            self._seen.add(name)
            self.defines.append((name, kind, self.tokens.line_of(token)))

    def unreadable(self, token: int, why: str) -> Unreadable:
        return self.tokens.unreadable(self.tokens.starts[token], why)

    def not_read(self, token: int) -> Unreadable:
        word = self.words[token] or "the end"
        return self.unreadable(token, f"{word[:30]!r} is not read in a declaration")

    def angles(self, token: int, never: frozenset[str]) -> int | None:
        """The token after the ``>`` that closes the ``<`` at [token], or None if none does.

        One closes it only inside the brackets that hold it, and before any sign that is [never]
        in a type.
        """
        if token not in self._closed:
            # Each "<" on the way is answered too, so that no row of them is read once for each.
            opened: list[int] = []
            at = token
            while self.kinds[at] != END and at not in self.tokens.opening:
                if self.kinds[at] == SIGN:
                    word = self.words[at]
                    if word == "<":
                        opened.append(at)
                    elif word == ">":
                        self._closed[opened.pop()] = at + 1
                        if not opened:
                            break
                    elif word in never:
                        break
                at = self.tokens.after(at)
            self._closed.update(dict.fromkeys(opened))
        return self._closed[token]

    def around(self) -> list[int | None]:
        """The bracket that each token is in, worked out once."""
        if self._around is None:
            self._around = self._find_around()
        return self._around

    def _find_around(self) -> list[int | None]:
        around: list[int | None] = []
        stack: list[int] = []
        for token in range(self.tokens.count):
            if token in self.tokens.opening:
                stack.pop()
            around.append(stack[-1] if stack else None)
            if token in self.tokens.closing:
                stack.append(token)
        return around

    def every_word(self, pattern: re.Pattern) -> set[tuple[str, ...]]:
        """Every definition, and every word outside the comments, each as a qualified name."""
        found = {tuple(name.split(".")) for name, _, _ in self.defines}
        found.update((word,) for word in set(pattern.findall(self._outside_comments())))
        return found

    def _outside_comments(self) -> str:
        return "\n".join(
            word for kind, word in zip(self.kinds, self.words, strict=True) if kind != SIGN
        )


def decoded(source: bytes) -> str:
    """The text of a file, with every line ended the same way.  Raises Unreadable or LeftOut."""
    try:
        text = source.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise Unreadable(f"line {source[: error.start].count(10) + 1}: not UTF-8") from None
    if "\r" in text:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.count("\n") + 1
    if len(text) > _LARGE and sum(map(text.count, "(){}[];,")) > _DENSE * lines:
        raise LeftOut("minified")
    return text


def tails(parts: Iterable[str]) -> frozenset[str]:
    """What can be written, with dots, before a name in the module of these [parts]: the whole,
    and every end of it."""
    held = list(parts)
    return frozenset(".".join(held[start:]) for start in range(len(held)))
