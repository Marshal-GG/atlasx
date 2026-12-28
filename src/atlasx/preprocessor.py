"""What the lines for the preprocessor say in a file of C or C++, and the text without them.

A condition may leave a part of the file out, and which one is not known here.  Every part is read,
but where the parts do not fit together, as where each has the start of the same block.
"""

from __future__ import annotations

import re

from atlasx.scanner import LeftOut, Unreadable

_PART = re.compile(
    r"""(?P<comment>//(?:[^\\\n]|\\\n?)*+|/\*[\s\S]*?\*/)
    |(?P<raw>\b(?:u8|[uUL])?R"(?P<end>[^()\\\s"]{0,16})\([\s\S]*?\)(?P=end)")
    |(?P<open>/\*|\b(?:u8|[uUL])?R"[^()\\\s"]{0,16}\()
    |(?P<text>"(?:[^"\\\n]|\\[\s\S])*+"|'(?:[^'\\\n]|\\[\s\S])*+')
    |\b\d(?:'?\w)*+
    |^(?P<mark>[ \t]*\#)
    |(?P<sign>[(){}\[\]])
    |(?P<joined>\\[ \t]*\n)
    |^[ \t]*@(?P<objective>interface|implementation|protocol|class|import)\b""",
    re.MULTILINE | re.VERBOSE,
)
_TO_ITS_END = re.compile(
    r"(?:[^\n\\/\"]++|\\[ \t]*\n|\\|//(?:[^\\\n]|\\\n?)*+"
    r"|/\*[\s\S]*?\*/|/|\"(?:[^\"\\\n]|\\.)*+\"|\")*+"
)
_INSTRUCTION = re.compile(r"[ \t]*#[ \t]*(\w*)")
COMMENT = re.compile(r"/\*[\s\S]*?\*/|//(?:[^\\\n]|\\\n?)*+|\\[ \t]*\n")
_DEFINED = re.compile(r"(!?)\s*(?:defined\b\s*)?\(?\s*(?:defined\b\s*)?\(?\s*(\w+)[\s)]*")
_INCLUDED = re.compile(r"\s*(?:\"([^\"\n]+)\"|<([^>\n]+)>)")
_MACRO = re.compile(r"\s*([\w$]+)(\([^)]*\))?")
_WORD = re.compile(r"[\w$]+")
_READ = re.compile(
    r"\"(?:[^\"\\\n]|\\.)*+\"|'(?:[^'\\\n]|\\.)*+'|\b\d[\w.]*|(\.|->)?\s*\b([^\W\d][\w$]*)"
)
_NOT_A_NEWLINE = re.compile(r"[^\n]+")
_SMALL = 12
"""How many lines a part may have that is no code."""
_CLOSED_BY = {"(": ")", "[": "]", "{": "}"}


class Branch:
    """A part of the file that a condition may leave out."""

    def __init__(self, start: int, about: str, holds: bool, never: bool = False) -> None:
        self.start = start
        self.end = start
        self.about = about
        """What the condition asks, and whether the part is there when it [holds] or when not."""
        self.holds = holds
        self.never = never
        self.last = False
        """Whether it is what is there when nothing before it is."""
        self.signs: list[str] = []
        """The brackets in it that pair with none in it."""

    def add(self, sign: str) -> None:
        if self.signs and _CLOSED_BY.get(self.signs[-1]) == sign:
            self.signs.pop()
        else:
            self.signs.append(sign)


class Written:
    """The text of a file as the compiler reads it, each part at its place, and what the lines for
    the preprocessor say."""

    def __init__(self, text: str, header: bool, even: bool = True) -> None:
        self.source = text
        self._even = even
        """Whether a part whose brackets pair in it is taken before one where they do not."""
        self.includes: list[tuple[str, bool, int]] = []
        """``(path, whether it stands in quotes, where)``."""
        self.macros: list[tuple[str, int]] = []
        self.naming: set[str] = set()
        """The macros that write what they are given first as it is: ``#define ROW(name, at) name =
        at``."""
        self.uses: set[str] = set()
        self.first = len(text)
        """Where the first line for the preprocessor starts."""
        self._gone: list[tuple[int, int]] = []
        self._raw: list[tuple[int, int]] = []
        self._never: list[tuple[int, int]] = []
        self.parts: list[tuple[int, int]] = []
        """Every part of the file that a condition may leave out."""
        self._held: dict[str, bool] = {}
        """What was taken to hold, by what a condition asks, where the parts do not fit together."""
        self._whole = Branch(0, "", True)
        self._open: list[list[Branch]] = []
        self._guard: str | None = None if header else ""
        """What the first line of a header asks, so that it is read once: ``LEDGER_H``."""
        self._split()
        while self._open:
            self._end_if(len(text))
        self._leave_out_what_never_is()
        self.text = self._blanked()

    def without(self, line: int) -> bool:
        """Leave out the small part that has [line] in it, as it is no code; whether there is one.
        It may say why the file cannot be built so: ``Sorry, only 8 x 8 is done.``"""
        lines = [found.end() for found in re.finditer("\n", self.source)]
        start = lines[line - 2] if line > 1 else 0
        held = [part for part in self.parts if part[0] <= start < part[1]]
        if not held:
            return False
        first, end = max(held)
        if self.source.count("\n", first, end) > _SMALL:
            return False
        self._gone.append((first, end))
        self.text = self._blanked()
        return True

    def _unreadable(self, at: int, why: str) -> Unreadable:
        return Unreadable(f"line {self.source.count(chr(10), 0, at) + 1}: {why}")

    def _split(self) -> None:
        at, text = 0, self.source
        while found := _PART.search(text, at):
            kind = found.lastgroup
            start, at = found.span()
            if kind == "sign":
                branches = self._open[-1] if self._open else [self._whole]
                branches[-1].add(found.group())
            elif kind == "mark":
                at = _TO_ITS_END.match(text, start).end()
                self.first = min(self.first, start)
                self._instruction(start, at)
                self._gone.append((start, at))
            elif kind in ("comment", "joined"):
                self._gone.append((start, at))
            elif kind == "raw":
                self._raw.append((start, at))
            elif kind == "open":
                raise self._unreadable(start, "a comment or a text is never closed")
            elif kind == "objective":
                raise LeftOut("Objective-C")

    def _instruction(self, start: int, end: int) -> None:
        found = _INSTRUCTION.match(self.source, start)
        if self._guard is None and found.group(1) not in ("if", "ifndef", "pragma"):
            self._guard = ""
        word, said = found.group(1), COMMENT.sub(" ", self.source[found.end() : end])
        if word in ("if", "ifdef", "ifndef"):
            self._open.append([self._branch(word, said, end)])
        elif word in ("elif", "elifdef", "elifndef", "else"):
            if not self._open:
                raise self._unreadable(start, f"#{word} follows no #if")
            branches = self._open[-1]
            branches[-1].end = start
            if word == "else":
                last = branches[-1]
                branches.append(Branch(end, last.about, not last.holds, last.about == "1"))
                branches[-1].last = True
            else:
                branches.append(self._branch(word[2:], said, end))
        elif word == "endif":
            if not self._open:
                raise self._unreadable(start, "#endif follows no #if")
            self._end_if(start)
        elif word in ("include", "import", "include_next"):
            path = _INCLUDED.match(said)
            if path is not None:
                self.includes.append((path.group(1) or path.group(2), bool(path.group(1)), start))
        elif word == "define":
            self._define(said, start)

    def _branch(self, word: str, said: str, at: int) -> Branch:
        said = " ".join(said.split())
        self._read(said)
        found = _DEFINED.fullmatch(said)
        holds = True
        if found is not None and (word != "if" or "defined" in said):
            said, holds = found.group(2), not found.group(1)
        if word in ("ifndef", "fndef"):
            holds = not holds
            if self._guard is None:
                self._guard = said
        return Branch(at, said, holds, said == "0" and holds)

    def _define(self, said: str, at: int) -> None:
        found = _MACRO.match(said)
        if found is None:
            return
        name, takes = found.groups()
        body = said[found.end() :]
        if name != self._guard or body.strip():
            self.macros.append((name, at))
        first = _WORD.match((takes or "").lstrip(" ("))
        if first and re.match(rf"\s*{re.escape(first.group())}\b(?!\s*##)", body):
            self.naming.add(name)
        self._read(body, frozenset(_WORD.findall(takes or "")))

    def _read(self, said: str, own: frozenset[str] = frozenset()) -> None:
        """Note the names in what a line for the preprocessor says, but its [own]."""
        for dot, name in _READ.findall(said):
            if name and name not in own:
                self.uses.add(f".{name}" if dot else name)

    def _end_if(self, at: int) -> None:
        """Keep every part of the condition that ends at [at] whose brackets pair in it, and where
        none is so, as where each has the start of the same block, one part."""
        branches = self._open.pop()
        branches[-1].end = at
        self.parts += [(branch.start, branch.end) for branch in branches]
        always = next((n for n, branch in enumerate(branches) if branch.about == "1"), None)
        kept = [branch for branch in branches if not branch.never]
        if always is not None:
            kept = branches[: always + 1]
        self._never += [(one.start, one.end) for one in branches if one not in kept]
        whole = [branch for branch in kept if not branch.signs]
        if self._even and (whole or not branches[-1].last):
            kept = whole
        elif len(whole) < len(kept):
            kept = [branch for branch in kept if branch.signs]
            fits = [one for one in kept if self._held.get(one.about, one.holds) == one.holds]
            sure = [one for one in fits if one.about in self._held]
            kept = (sure or fits)[:1]
            for branch in kept:
                self._held[branch.about] = branch.holds
                around = self._open[-1][-1] if self._open else self._whole
                for sign in branch.signs:
                    around.add(sign)
        self._gone += [(one.start, one.end) for one in branches if one not in kept]

    def _leave_out_what_never_is(self) -> None:
        def is_there(at: int) -> bool:
            return not any(start <= at < end for start, end in self._never)

        if self._never:
            self.includes = [held for held in self.includes if is_there(held[2])]
            self.macros = [held for held in self.macros if is_there(held[1])]

    def _blanked(self) -> str:
        text, parts, at = self.source, [], 0
        raw = [(start, end, '"') for start, end in self._raw]
        for start, end, quote in sorted([*((*one, "") for one in self._gone), *raw]):
            if end <= at:
                continue
            start = max(start, at)
            piece = _NOT_A_NEWLINE.sub(lambda found: " " * len(found.group()), text[start:end])
            parts += (text[at:start], f'""{piece[2:]}' if quote else piece)
            at = end
        return "".join((*parts, text[at:]))
