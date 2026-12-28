"""What C and C++ files define, include and use, and which file each name comes from.

A file sees the names of every file it includes, and of those that they include.  What a function
does stands in another file than the one which says that there is such a function, so a name leads
from the file that uses it, over what it includes, to the one that defines it.

Neither language can be read for certain without the way it is built: macros may write any code, and
a condition may leave a part out.  Every part is read here, but where the parts do not fit together,
as where each has the start of the same block; and a file that then does not come out even is not
read.
"""

from __future__ import annotations

import posixpath
import re
from collections import defaultdict
from collections.abc import Collection, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

from atlasx.javascript import _generated
from atlasx.preprocessor import Written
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

_SYNTAX = syntax(
    names=r"(?!\d)[\w$]+",
    signs=r"\.\.\.|->|::|&&|\|\||\+\+|--|<<|[-+*/%&|^=!<>]=|[^\w\s'\"\\]",
    texts=r"(?:u8|[uUL])?(?:\"(?:[^\"\\\n]|\\[\s\S])*+\"|'(?:[^'\\\n]|\\[\s\S])*+')",
    values=r"\.?\d(?:(?<=[eEpP])[-+]|'?[\w.])*",
    line_comment="(?!)",
    nested=False,
)

# The code

_TYPES = frozenset(
    {"_Bool", "_Complex", "__int128", "auto", "bool", "char", "char16_t", "char32_t", "char8_t"}
    | {"double", "float", "int", "long", "short", "signed", "unsigned", "void", "wchar_t"}
)
_BESIDE_A_TYPE = frozenset(
    {"__cdecl", "__const", "__extension__", "__fastcall", "__forceinline", "__inline"}
    | {"__inline__", "__restrict", "__restrict__", "__signed__", "__stdcall", "__thread"}
    | {"__volatile__", "_Noreturn", "_Thread_local", "const", "consteval", "constexpr"}
    | {"constinit", "export", "extern", "final", "inline", "mutable", "override", "register"}
    | {"restrict", "static", "thread_local", "typename", "virtual", "volatile"}
)
_AFTER_WHAT_IT_TAKES = frozenset(
    {"_Noexcept", "__const", "__restrict", "__volatile__", "const", "final", "mutable", "override"}
    | {"restrict", "volatile"}
)
_WITH_BRACKETS = frozenset(
    {"_Alignas", "__asm", "__asm__", "__attribute", "__attribute__", "__declspec", "__pragma"}
    | {"_Pragma", "alignas", "asm", "explicit", "noexcept", "throw"}
)
_TYPE_OF = frozenset({"_Atomic", "__typeof", "__typeof__", "decltype", "typeof"})
_STATEMENTS = frozenset(
    {"break", "case", "catch", "continue", "co_await", "co_return", "co_yield", "default"}
    | {"delete", "do", "else", "for", "goto", "if", "new", "return", "sizeof", "switch", "try"}
    | {"while"}
)
_TAGS = frozenset({"class", "enum", "struct", "union"})
_KEYWORDS = frozenset(
    _TYPES
    | _BESIDE_A_TYPE
    | _WITH_BRACKETS
    | _TYPE_OF
    | _STATEMENTS
    | _TAGS
    | {"_Alignof", "_Generic", "_Static_assert", "alignof", "and", "concept", "const_cast"}
    | {"defined", "dynamic_cast", "false", "friend", "namespace", "not", "nullptr", "operator"}
    | {"or", "private", "protected", "public", "reinterpret_cast", "requires", "static_assert"}
    | {"static_cast", "template", "this", "true", "typedef", "typeid", "using", "__VA_ARGS__"}
)
_ONLY_IN_C_PLUS_PLUS = frozenset(
    {"and", "class", "concept", "delete", "explicit", "export", "final", "friend", "mutable"}
    | {"namespace", "new", "not", "operator", "or", "override", "private", "protected"}
    | {"public", "requires", "template", "this", "throw", "try", "typename", "using", "virtual"}
    | {"catch"}
)
_SEEN_ONLY_IN_C_PLUS_PLUS = frozenset(
    {"class", "namespace", "operator", "private", "protected", "public", "template"}
)
_STARTS_ANOTHER = frozenset(
    {"_Static_assert", "concept", "friend", "namespace", "static_assert", "template", "typedef"}
    | {"using"}
)
_ACCESS = frozenset({"Q_SIGNALS", "private", "protected", "public", "signals"})
_NEVER_IN_A_TYPE = frozenset({";"})
_MACRO_NAME = re.compile(r"_*[A-Z][A-Z0-9_]*")
_TESTED = re.compile(
    r"(?:TYPED_)?TEST(?:_[FGP]|_CASE\w*)?|SCENARIO\w*|BOOST_\w*TEST_CASE\w*|TEST_METHOD"
)
_TEST_FUNCTION = re.compile(r"test_\w+|\w+_test")
_LONGEST = 20
"""How many tokens may say the type of one thing that an old function takes."""
_AFTER_A_NAME = ("=", ";", ",", ")", "[", "(", "{", ":")
"""What may stand after a name where a function declares it."""


class _File(Reading):
    """What one C or C++ file defines and uses."""

    def __init__(
        self,
        tokens: Tokens,
        plain: bool | None,
        tested: bool,
        uses: bool = True,
        naming: Collection[str] = (),
    ) -> None:
        super().__init__(tokens)
        self.naming = naming
        """The macros that write what they are given first as it is."""
        self.plain = not self._is_c_plus_plus() if plain is None else plain
        """Whether it is C, where every word of C++ is a name like another."""
        self.tested = tested
        self.tests = 0
        self.closed: set[str] = set()
        """The functions and variables that only this file sees: the ``static`` ones."""
        self.declares: set[str] = set()
        """What the file says there is, and does not define."""
        self.supers: dict[str, list[str]] = {}
        self.spaces: dict[str, str] = {}
        """The namespace of each name at the top, when it is in one."""
        self.opens: set[str] = set()
        """Every namespace whose names the file sees without saying it."""
        self._parts: set[str] = set()
        """The names of those namespaces, each by itself."""
        self.within: set[str] = set()
        """The classes that functions here, written after ``Page::``, belong to."""
        self._own_types: set[str] = set()
        """The structs, and the like, that a function declares for itself."""
        self._tag = ""
        """The struct, or the like, that was last named without saying what it holds."""
        self._space: list[str] = []
        self._bodies: list[tuple[int, int]] = []
        self._aside: set[int] = set()
        self._passed: set[int] = set()
        """Where a statement was read for more names than its first."""
        self._beside: dict[tuple[int, str | None], bool] = {}
        """What was found of each macro that may stand after a declared name."""
        self._items(0, tokens.count, "")
        if uses:
            self._locals()
            self._reads()

    def _is_c_plus_plus(self) -> bool:
        """Whether a header holds what only C++ has."""
        if "::" in self.words:
            return True
        return any(
            (word == "template" and self.sign(token + 1, "<"))
            or (word == "namespace" and (self.sign(token + 1, "{") or self.sign(token + 2, "{")))
            or (word == "operator" and self.kinds[token + 1] == SIGN)
            or (word == "class" and self.sign(token + 2, "{", ":", ";"))
            or (word in ("private", "protected", "public") and self.sign(token + 1, ":"))
            for token, word in enumerate(self.words)
            if word in _SEEN_ONLY_IN_C_PLUS_PLUS
        )

    def _word(self, token: int) -> str:
        """The word at [token] if it is one of the language, or nothing."""
        word = self.words[token]
        if self.kinds[token] != NAME or word not in _KEYWORDS:
            return ""
        if word in ("final", "override") and not self._ends_a_head(token):
            return ""
        return "" if self.plain and word in _ONLY_IN_C_PLUS_PLUS else word

    def _ends_a_head(self, token: int) -> bool:
        """Whether the ``final`` or ``override`` at [token] says something of the function or the
        class before it, and is not its name."""
        before = token - 1
        if self.sign(before, ")", "&", "&&", "]", ">"):
            return True
        return self.words[before] in ("const", "final", "noexcept", "override", "volatile") or (
            self.words[token] == "final" and self.sign(token + 1, "{", ":")
        )

    def _is_free(self, token: int) -> bool:
        """Whether [token] is a name that the language does not give a meaning of its own."""
        return self.kinds[token] == NAME and not self._word(token)

    def _is_macro(self, token: int) -> bool:
        word = self.words[token]
        return self.kinds[token] == NAME and (
            bool(_MACRO_NAME.fullmatch(word)) or (word[:2] == "__" and self._is_free(token))
        )

    # Declarations

    def _items(self, token: int, end: int, owner: str | None) -> None:
        """Read the declarations from [token] to [end], in the class [owner], or in one that
        nothing can name when it is None."""
        while token < end:
            token = self._item(token, end, owner)

    def _item(self, token: int, end: int, owner: str | None) -> int:
        word, after = self._word(token), token + 1
        if self.sign(token, ";"):
            return after
        if self.sign(token, "[") and self.sign(after, "["):
            return self.tokens.after(token)
        if self.sign(token, "{"):
            self._bodies.append((token, self.tokens.closing[token]))
            return self.tokens.after(token)
        if self.sign(token, ":") and self.sign(token - 1, "}") and not self.plain:
            # Another way to start what is made, under another condition than the one before.
            return self.tokens.after(self._after_what_it_starts(token, end))
        if word == "extern" and self.kinds[after] == TEXT and self.sign(after + 1, "{"):
            self._items(after + 2, self.tokens.closing[after + 1], owner)
            return self.tokens.after(after + 1)
        if word == "inline" and self._word(after) == "namespace":
            return self._namespace(after, end, owner, hidden=True)
        if word == "namespace":
            return self._namespace(token, end, owner)
        if word == "template" and self.sign(after, "<"):
            return self._template(token, end, owner)
        if self._is_access(token):
            return token + 2 + (not self.sign(after, ":"))
        if word == "using":
            return self._using(token, end, owner)
        if word == "concept" and self.kinds[after] == NAME:
            self._name(after, "type", owner)
            return self._to_the_end(after, end)
        if word in ("friend", "static_assert", "_Static_assert"):
            return self._to_the_end(after, end)
        if not self.plain and self._is_module(token):
            return self._to_the_end(after, end)
        return self._declaration(token, end, owner)

    def _is_access(self, token: int) -> bool:
        """Whether ``public:`` or the like is at [token]."""
        if self.kinds[token] != NAME or self.words[token] not in _ACCESS or self.plain:
            return False
        after = token + 1
        after += self.is_name(after, "slots", "Q_SLOTS")
        return self.sign(after, ":")

    def _is_module(self, token: int) -> bool:
        token += self._word(token) == "export"
        return self.is_name(token, "module", "import") and (
            self.sign(token + 1, ";", ":", "<")
            or (self.kinds[token + 1] in (NAME, TEXT) and self.sign(token + 2, ";", ".", ":"))
        )

    def _to_the_end(self, token: int, end: int) -> int:
        """The token after the ``;`` or the block that ends what is at [token]."""
        while token < end and not self.sign(token, ";"):
            if self.sign(token, "{") and not self.sign(token - 1, "=", ","):
                closes = self.tokens.closing[token]
                self._bodies.append((token, closes))
                return closes + 1 + self.sign(closes + 1, ";")
            token = self.tokens.after(token)
        return token + 1

    def _name(self, token: int, kind: str, owner: str | None) -> None:
        """Note what the name at [token] defines, in the class [owner]."""
        self.declared.add(token)
        word = self.words[token]
        if owner is None:
            return
        self.define(f"{owner}.{word}" if owner else word, kind, token)
        if not owner and self._space:
            self.spaces.setdefault(word, "::".join(self._space))

    def _namespace(self, token: int, end: int, owner: str | None, hidden: bool = False) -> int:
        at, names = token + 1, []
        while not self.sign(at, "{", ";", "="):
            if at >= end:
                raise self.not_read(token)
            if self._word(at) == "inline" or (self._is_macro(at) and not self.sign(at + 1, "{")):
                self._aside.add(at)
            elif self.kinds[at] == NAME:
                if names and self.words[at - 1] not in ("::", "inline"):
                    raise self.not_read(at)
                self._aside.add(at)
                names.append(self.words[at])
            at = self.tokens.after(at)
        if not self.sign(at, "{"):
            return self._to_the_end(at, end)
        self._parts.update(names)
        before = list(self._space)
        self._space += [] if hidden else names
        self.opens.update("::".join(self._space[:n]) for n in range(1, len(self._space) + 1))
        self._items(at + 1, self.tokens.closing[at], owner)
        self._space = before
        return self.tokens.after(at)

    def _template(self, token: int, end: int, owner: str | None) -> int:
        """Read what is after ``template <...>``: what it takes holds in that alone."""
        opens = token + 1
        at = self.angles(opens, _NEVER_IN_A_TYPE)
        if at is None:
            raise self.not_read(opens)
        names = self._parameters(opens, at - 1)
        if self._word(at) == "requires":
            at = self._constraint(at)
        after = self._item(at, end, owner) if at < end else at
        for name in names:
            self.scopes.add(self.words[name], opens, after - 1)
        return after

    def _constraint(self, at: int) -> int:
        """The token after the ``requires`` clause at [at]."""
        at += 1
        while True:
            while self.sign(at, "!"):
                at += 1
            if self._word(at) == "requires":
                at += 1
                at = self.tokens.after(at) if self.sign(at, "(") else at
                at = self.tokens.after(at)
            elif self.sign(at, "("):
                at = self.tokens.after(at)
            else:
                while self.kinds[at] == NAME or self.sign(at, "::"):
                    at += 1
                    if self.sign(at, "<"):
                        at = self.angles(at, _NEVER_IN_A_TYPE) or at + 1
                    if not self.sign(at, "::") and not self.sign(at - 1, "::"):
                        break
            if not self.sign(at, "&&", "||"):
                return at
            at += 1

    def _using(self, token: int, end: int, owner: str | None) -> int:
        name = token + 1
        if self._word(name) == "namespace":
            at, names = name + 1, []
            while at < end and not self.sign(at, ";"):
                if self.kinds[at] == NAME:
                    self._aside.add(at)
                    names.append(self.words[at])
                at += 1
            self.opens.add("::".join(names))
            self._parts.update(names)
            return at + 1
        at = name + 1
        while self.sign(at, "[") or self._word(at) in _WITH_BRACKETS:
            at += self.kinds[at] == NAME
            at = self.tokens.after(at)
        if self._is_free(name) and self.sign(at, "="):
            self._name(name, "type", owner)
            return self._declared_in(at + 1, end)
        while at < end and not self.sign(at, ";"):
            at += 1
        return at + 1

    def _declared_in(self, token: int, end: int) -> int:
        while token < end and not self.sign(token, ";"):
            token = self.tokens.after(token)
        return token + 1

    def _declaration(self, start: int, end: int, owner: str | None) -> int:
        """Read what is declared at [start]: a type, functions or variables."""
        at, typed, named, sure = start, False, None, False
        """[named] is the last name, which is what is declared if no other follows; it is [sure]
        when a type is before it, and not a macro alone."""
        words: set[str] = set()
        while True:
            word = self._word(at)
            if at >= end:
                if typed and not self._is_macro(end - 1) and not self.sign(end - 1, ")"):
                    raise self.not_read(at)
                return end
            if self.sign(at, ";"):
                if named is not None and typed:
                    self._variable(named, words, owner)
                return at + 1
            if at > start and (word in _STARTS_ANOTHER or self._is_access(at)) and not words:
                # What was before is a macro that needs no ";".
                return at
            if word == "extern" and self.kinds[at + 1] == TEXT and self.sign(at + 2, "{"):
                return at
            if word == "namespace" or (word in _STATEMENTS and word not in ("new", "delete")):
                raise self.not_read(at)
            if word == "typedef":
                words.add(word)
                at += 1
            elif word in _TAGS:
                at = self._tagged(at, end, owner, "typedef" in words)
                typed, named, sure = True, None, True
            elif word == "operator":
                return self._operator(at, end, owner)
            elif word in _WITH_BRACKETS or word in _TYPE_OF:
                typed = typed or word in _TYPE_OF
                at = self.tokens.after(at + 1) if self.sign(at + 1, "(") else at + 1
            elif word == "requires":
                at = self._constraint(at)
            elif word in _TYPES:
                typed, named, sure = True, None, True
                at += 1
            elif word:
                words.add(word)
                at += 1 + (word == "extern" and self.kinds[at + 1] == TEXT)
            elif sure and named is not None and self._is_beside(at, owner):
                # int count GUARDED_BY(lock);
                at = self.tokens.after(at + 1) if self.sign(at + 1, "(") else at + 1
            elif self.kinds[at] == NAME:
                if not self.sign(at - 1, "::") or at == start:
                    typed = typed or named is not None
                    sure = sure or (typed and (named is None or not self._is_macro(named)))
                named = at
                at += 1
            elif self.sign(at, "<") and named is not None:
                after = self.angles(at, _NEVER_IN_A_TYPE)
                if after is None:
                    raise self.not_read(at)
                at = after
                if typed and self.sign(at, "=", "{"):
                    # constexpr bool is_page<Page> = true; says more of what is there already.
                    return self._more(at, end, words, owner)
                if not self.sign(at, "::", "("):
                    typed, named, sure = True, None, True
            elif self.sign(at, "[") and self.sign(at + 1, "["):
                at = self.tokens.after(at)
            elif self.sign(at, "*", "&", "&&", "^"):
                typed, named, sure = typed or named is not None, None, True
                at += 1
            elif self.sign(at, "::", "...", "~"):
                at += 1
            elif self.sign(at, ".", "->") and self.sign(at - 1, ")"):
                # FUZZ_TEST(Ledger, Posts).WithSeeds({1});
                return self._to_the_end(at, end)
            elif self.sign(at, "("):
                if named is not None and self._is_macro(named):
                    # CATALOG_ENTRY PAGE(1, 2) { ... } is what macros make of it.
                    typed = typed and sure
                found = self._bracket(at, end, owner, words, typed, named)
                if found is None:
                    at, typed, named = self.tokens.after(at), True, None
                else:
                    return found
            elif self.sign(at, "=", ",", "[", ":", "{"):
                if named is not None and typed:
                    self._variable(named, words, owner)
                    return self._more(at, end, words, owner)
                if self.sign(at, ":") and typed:
                    # int : 3; keeps three bits free.
                    return self._more(at, end, words, owner)
                if self.sign(at, "{") and named is not None and self._is_macro(named):
                    self._bodies.append((at, self.tokens.closing[at]))
                    return self.tokens.after(at)
                raise self.not_read(at)
            else:
                raise self.not_read(at)

    def _is_beside(self, token: int, owner: str | None) -> bool:
        """Whether the macro at [token] stands after the name that is declared, in [owner]."""
        run: list[tuple[int, str | None]] = []
        while (token, owner) not in self._beside:
            run.append((token, owner))
            after = self._after_a_mark(token, owner)
            if after is None or self.sign(after, ";", "=", ",", "{", "["):
                self._beside[token, owner] = after is not None
                break
            token = after
        # Each of a long row of them has the answer of the last.
        self._beside.update(dict.fromkeys(run, self._beside[token, owner]))
        return self._beside[token, owner]

    def _after_a_mark(self, token: int, owner: str | None) -> int | None:
        """Where the macro at [token] ends, when it may stand after the name that is declared."""
        if self.kinds[token] != NAME or self.sign(token - 1, "::"):
            return None
        # A struct of C holds no function: int count checked(not_null);
        called = self.plain and owner != "" and self.sign(token + 1, "(")
        if not self._is_macro(token) and not (called and self._is_free(token)):
            return None
        return self.tokens.after(token + 1) if self.sign(token + 1, "(") else token + 1

    def _variable(self, token: int, words: set[str], owner: str | None) -> None:
        """Note the variable, field or type that the name at [token] is."""
        word = self.words[token]
        if self.sign(token - 1, "::"):
            # int Page::count = 0; is said to be there where the class is.
            return
        if "typedef" in words:
            if word == self._tag and self.kinds[token - 1] == NAME:
                # typedef struct page page;
                self.declared.add(token)
            else:
                self._name(token, "type", owner)
        elif owner == "":
            if "extern" in words:
                self.declared.add(token)
                self.declares.add(word)
                return
            self._name(token, "variable", owner)
            if "static" in words:
                self.closed.add(word)
        else:
            self._name(token, "field", owner)

    def _more(self, at: int, end: int, words: set[str], owner: str | None) -> int:
        """Read on after the name of a variable: what it starts as, and each more of its kind."""
        while at < end:
            if self.sign(at, ";"):
                return at + 1
            if self.sign(at, ","):
                at += 1
                while self.sign(at, "*", "&", "&&", "^") or self._word(at) in _BESIDE_A_TYPE:
                    at += 1
                if self.sign(at, "("):
                    token = self._inner(at)[0]
                    if token is not None:
                        self._variable(token, words, owner)
                    at = self.tokens.after(at)
                elif self._is_free(at) and (
                    self.sign(at + 1, "=", ",", ";", "[", ":", "{", "(") or self._is_macro(at + 1)
                ):
                    if self.sign(at + 1, "(") and not self._is_built(at + 1):
                        self._said(at, words, owner)
                    else:
                        self._variable(at, words, owner)
                    at += 1
            elif self.sign(at, "=", ":"):
                at += 1
                while at < end and not self.sign(at, ",", ";"):
                    # is_one_of<Page, Row> holds a comma that ends nothing; a < b, c > d is rare.
                    typed = self.sign(at, "<") and self.kinds[at - 1] == NAME and not self.plain
                    after = self.angles(at, _NEVER_IN_A_TYPE) if typed else None
                    at = after or self.tokens.after(at)
            else:
                at = self.tokens.after(at)
        return at

    def _said(self, token: int, words: set[str], owner: str | None) -> None:
        """Note the function at [token] that has no body here."""
        if "typedef" in words:
            self._name(token, "type", owner)
        elif owner == "":
            self.declared.add(token)
            if "static" not in words:
                self.declares.add(self.words[token])
        else:
            self._name(token, "method", owner)

    # Classes

    def _tagged(self, token: int, end: int, owner: str | None, typedef: bool) -> int:
        """Read the ``struct``, ``class``, ``union`` or ``enum`` at [token], and its body if it
        has one; the token after it."""
        kind, at = self.words[token], token + 1
        scoped = kind == "enum" and self._word(at) in ("class", "struct")
        at += scoped or self.is_name(at, "class")
        name, first, special = None, None, False
        while at < end:
            if self.sign(at, "[") and self.sign(at + 1, "["):
                at = self.tokens.after(at)
            elif self._word(at) in _WITH_BRACKETS or (
                self._is_macro(at)
                and self.sign(at + 1, "(")
                and first is None
                and self.kinds[self.tokens.after(at + 1)] == NAME
            ):
                at = self.tokens.after(at + 1)
            elif self.sign(at, "::"):
                at += 1
            elif self.sign(at, "<") and name is not None:
                after = self.angles(at, _NEVER_IN_A_TYPE)
                if after is None:
                    break
                at, special = after, True
                first = after if first == name + 1 else first
            elif self._word(at) == "final" or (self.is_name(at, "final") and name is not None):
                self._aside.add(at)
                at += 1
            elif self._is_free(at):
                name, special = at, False
                at += 1
                if first is None or (self.sign(name - 1, "::") and first == name - 1):
                    first = at
            else:
                break
        opens = at
        apart = first is not None and name >= first and not self._is_macro(first - 1)
        if apart and kind != "class" and self.sign(at, "{"):
            # struct page front{1, 2};
            return first
        if self.sign(at, ":"):
            while opens < end and not self.sign(opens, "{", ";", ",", "="):
                after = self.angles(opens, _NEVER_IN_A_TYPE) if self.sign(opens, "<") else None
                opens = after or self.tokens.after(opens)
                if self.sign(opens, ",") and self._is_base(opens + 1, kind):
                    opens += 1
        if not self.sign(opens, "{"):
            # struct page *next(struct page *held);
            after = first or at
            alone = kind == "class" or (not self.plain and not owner)
            if alone and name is not None and name >= after and self.sign(at, ";"):
                # class EXPORTED Ledger;
                after = at if self._is_macro(after - 1) else after
            if name is not None:
                self._tag = self.words[after - 1]
                says = typedef or (self.sign(after, ";") and not owner)
                if says and self.kinds[after - 1] == NAME and not self.sign(after - 2, "::"):
                    # struct page; or typedef struct page page_t; says that there is one.
                    self.declares.add(self._tag)
                if self.sign(after, ";"):
                    self._aside.add(name)
            return after
        closes = self.tokens.closing[opens]
        inner: str | None = None
        within = "" if self.plain and owner is not None else owner
        if name is not None and not special:
            if self.sign(name - 1, "::") and within is not None:
                # struct Ledger::Row { ... };
                inner = self._path_to(name)
                self.define(inner, kind, name)
            else:
                self._name(name, kind, within)
                inner = within and f"{within}.{self.words[name]}"
                inner = self.words[name] if within == "" else inner
        elif name is None:
            inner = self._unnamed(closes, owner, typedef)
            called = self._after_marks(closes + 1)
            if typedef and inner and self.sign(called + 1, ";", ","):
                # typedef struct { ... } page;
                self._name(called, kind, within)
        if inner and self.sign(at, ":") and kind != "enum":
            self.supers[inner] = self._bases(at, opens)
        if kind == "enum":
            self._constants(opens, inner if scoped else within)
        else:
            self._items(opens + 1, closes, inner)
            if inner and not self.plain:
                self._hold_members(inner, opens, closes)
        return closes + 1

    def _is_base(self, token: int, kind: str) -> bool:
        return kind != "enum" and (self.kinds[token] == NAME or self.sign(token, "::"))

    def _bases(self, at: int, opens: int) -> list[str]:
        """The classes named from [at] to the ``{`` at [opens], each by its own name."""
        found: list[str] = []
        while at < opens:
            after = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
            if self._is_free(at) and not self.sign(at + 1, "::"):
                found.append(self.words[at])
            at = after or self.tokens.after(at)
        return found

    def _unnamed(self, closes: int, owner: str | None, typedef: bool) -> str | None:
        """What holds the members of a struct without a name whose body ends at [closes]."""
        at = self._after_marks(closes + 1)
        if self.sign(at, ";"):
            # What it holds belongs to what is around it.
            return owner or None
        if typedef and self._is_free(at) and self.sign(at + 1, ";", ","):
            return f"{owner}.{self.words[at]}" if owner else self.words[at]
        return None

    def _after_marks(self, at: int) -> int:
        """The token after any ``__attribute__((packed))`` at [at]."""
        while self._word(at) in _WITH_BRACKETS and self.sign(at + 1, "("):
            at = self.tokens.after(at + 1)
        return at

    def _hold_members(self, owner: str, opens: int, closes: int) -> None:
        start = f"{owner}."
        for name, _, _ in reversed(self.defines):
            if not name.startswith(start):
                if name == owner:
                    break
                continue
            if "." not in name[len(start) :]:
                self.scopes.add(name[len(start) :], opens, closes, True)

    def _constants(self, opens: int, owner: str | None) -> None:
        at, closes = opens + 1, self.tokens.closing[opens]
        while at < closes:
            if self.kinds[at] != NAME:
                raise self.not_read(at)
            if not self.sign(at + 1, "("):
                self._name(at, "constant", owner)
            elif self.words[at] in self.naming and self.kinds[at + 2] == NAME:
                # ROW(PAID, 2), after #define ROW(name, at) name = at
                self._name(at + 2, "constant", owner)
            while at < closes and not self.sign(at, ","):
                at = self.tokens.after(at)
            at += 1

    # Functions

    def _bracket(
        self, at: int, end: int, owner: str | None, words: set[str], typed: bool, named: int | None
    ) -> int | None:
        """Read the ``(`` at [at] in a declaration, and what is after it; None when it belongs to
        what is before a name, as in ``ALIGNED(8) int size;``."""
        after = self.tokens.after(at)
        if named is None or self._holds_a_name(at, named):
            token, function = self._inner(at)
            if token is None:
                if named is None and self.sign(after, "("):
                    raise self.not_read(at)
                return None
            if function:
                # int (post)(int amount); and int (post(int amount));
                takes = after if self.sign(after, "(") else at
                return self._function(token, takes, end, owner, words, True)
            if self.sign(after, "(", "["):
                after = self.tokens.after(after)
            self._variable(token, words, owner)
            return self._more(after, end, words, owner)
        if self.sign(after, "("):
            # static int NAME(post)(struct ledger *held): a macro makes the name.
            return self._function(None, after, end, owner, words, typed)
        if typed and self._is_macro(named) and self._holds_names_alone(at):
            # int PRIVATE(size)[8]; or void PRIVATE(post) { ... }
            if self.sign(after, "{"):
                return self._function(None, at, end, owner, words, typed)
            if self.sign(after, "[", ";", "=", ":", ","):
                return self._more(after, end, words, owner)
        if self._head(after, end, at) is None:
            return None
        if typed and self._is_built(at) and not self.sign(self._head(after, end, at), "{"):
            self._variable(named, words, owner)
            return self._more(after, end, words, owner)
        return self._function(named, at, end, owner, words, typed)

    def _is_built(self, opens: int) -> bool:
        """Whether the bracket at [opens] holds what a variable is made from, as in
        ``Page front(1, "a");``, and not what a function takes."""
        if self.plain:
            return False
        at, closes = opens + 1, self.tokens.closing[opens]
        while at < closes and not self.sign(at, "="):
            if self.kinds[at] in (TEXT, VALUE) or self.sign(at, ".", "->", "+", "{"):
                return True
            at = self.tokens.after(at)
            if self.sign(at, "<"):
                at = self.angles(at, _NEVER_IN_A_TYPE) or at
        return False

    def _holds_names_alone(self, opens: int) -> bool:
        """Whether the bracket at [opens] holds names, each without a type."""
        closes = self.tokens.closing[opens]
        return closes > opens + 1 and all(
            self.sign(token, ",") if (token - opens) % 2 == 0 else self._is_free(token)
            for token in range(opens + 1, closes)
        )

    def _holds_a_name(self, opens: int, named: int) -> bool:
        """Whether the bracket at [opens] is around the name that is declared, as in
        ``int (*post)(int)``, after the type at [named]."""
        after = self.tokens.after(opens)
        if not self.sign(after, "(", "["):
            return False
        held = opens + 1
        while self.sign(held + 1, "::") or self._word(held) in _BESIDE_A_TYPE:
            held += 1 + self.sign(held + 1, "::")
        held += self.sign(held + 1, "*") and self._is_macro(held)
        if self.sign(held, "*", "^", "&"):
            return True
        return held + 1 == self.tokens.closing[opens] and not self._is_macro(named)

    def _inner(self, opens: int) -> tuple[int | None, bool]:
        """The name declared in the bracket at [opens], and whether it is a function's."""
        at, closes, points = opens + 1, self.tokens.closing[opens], False
        name = None
        while at < closes:
            if self.sign(at, "*", "^", "&", "&&"):
                points = True
                name = None
            elif self.sign(at, "(") and name is None:
                found, function = self._inner(at)
                return found, function and not self.sign(self.tokens.after(at), "[")
            elif self.sign(at, "(", "["):
                return name, self.sign(at, "(")
            elif self._is_free(at):
                name = at
            elif self.sign(at, "=") or self.kinds[at] in (TEXT, VALUE):
                return None, False
            at += 1
        return name, not points and self.sign(closes + 1, "(")

    def _operator(self, token: int, end: int, owner: str | None) -> int:
        """Read ``operator+(...)``, which has no name that a doc could cite."""
        at = token + 1
        at = self.tokens.after(at) if self.sign(at, "(", "[") else at
        while at < end and not self.sign(at, "("):
            after = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
            at = after or at + 1
        if at >= end:
            raise self.not_read(token)
        return self._function(None, at, end, owner, set(), True)

    def _head(self, at: int, end: int, takes: int) -> int | None:
        """What is after all that may stand between what a function takes and its body, from [at]:
        a ``{``, ``;``, ``=``, ``,`` or ``:``, or None where that is no function."""
        while at < end:
            word = self._word(at)
            if word in _WITH_BRACKETS or word in _AFTER_WHAT_IT_TAKES:
                at += 1
                if self.sign(at, "("):
                    at = self.tokens.after(at)
            elif word == "requires":
                at = self._constraint(at)
            elif word == "try":
                at += 1
            elif self.sign(at, "[") and self.sign(at + 1, "["):
                at = self.tokens.after(at)
            elif self.sign(at, "&", "&&"):
                at += 1
            elif self.sign(at, "->") and not self.plain:
                at += 1
                while at < end and not self.sign(at, "{", ";", "=", ","):
                    after = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
                    at = after or self.tokens.after(at)
            elif self._is_macro(at):
                called = self.sign(at + 1, "(")
                at = self.tokens.after(at + 1) if called else at + 1
                if called and not self._is_macro(takes - 1) and self._starts(at, end):
                    # auto size(T&& held) const RETURNS(held.size())
                    return at
            elif self.sign(at, "{", ";", "=", ",") or (
                self.sign(at, ":") and not self.plain and not self._is_access(at - 1)
            ):
                return at
            elif self._is_old(takes, at):
                while not self.sign(at, "{"):
                    at = self.tokens.after(at)
                return at
            else:
                return None
        return at if at == end and self.sign(at - 1, ")") else None

    def _starts(self, at: int, end: int) -> bool:
        """Whether a declaration starts at [at], after a macro that needs no ``;``."""
        return at >= end or (
            self.kinds[at] == NAME
            and not self._is_macro(at)
            and (self._word(at) not in _BESIDE_A_TYPE or self._word(at) in ("static", "inline"))
        )

    def _is_old(self, takes: int, at: int) -> bool:
        """Whether what is at [at] says the types of what a function takes, as C was first written:
        ``int post(held, amount) struct ledger *held; int amount; {``."""
        closes = self.tokens.closing[takes]
        if not self.plain or closes == takes + 1 or self.kinds[at] != NAME:
            return False
        if any(
            self.kinds[token] != NAME if (token - takes) % 2 else not self.sign(token, ",")
            for token in range(takes + 1, closes)
        ):
            return False
        start, last = at, min(at + _LONGEST * (closes - takes), self.tokens.count)
        while at < last and not self.sign(at, "{", "}", "="):
            at = self.tokens.after(at)
        if not self.sign(at, "{") or not self.sign(at - 1, ";"):
            return False
        return set(self.words[takes + 1 : closes : 2]) <= set(self.words[start:at])

    def _function(
        self,
        name: int | None,
        takes: int,
        end: int,
        owner: str | None,
        words: set[str],
        typed: bool,
    ) -> int:
        """Read the function called as [name] says, which takes what is in the bracket at
        [takes]."""
        after = self.tokens.after(takes)
        at = self._head(after, end, takes)
        if at is None:
            raise self.not_read(after)
        if self.kinds[at] == NAME:
            self._parameters(takes, self.tokens.closing[takes])
            self._defined(name, takes, owner, words, typed)
            return at
        opens = self._after_what_it_starts(at, end) if self.sign(at, ":") else at
        held = self._parameters(takes, self.tokens.closing[takes])
        if not self.sign(opens, "{"):
            if name is not None and typed and not self._is_maker(name, owner):
                self._said(name, words, owner)
            for token in held:
                self.scopes.add(self.words[token], takes, opens)
            return self._more(at, end, words, owner)
        last = self.tokens.closing[opens]
        self._bodies.append((opens, last))
        self._defined(name, opens, owner, words, typed)
        while self._word(last + 1) == "catch":
            opens = self.tokens.after(last + 2)
            last = self.tokens.closing.get(opens, last)
            self._bodies.append((opens, last))
        for token in held:
            self.scopes.add(self.words[token], takes, last)
        return last + 1

    def _after_what_it_starts(self, at: int, end: int) -> int:
        """The ``{`` of the constructor whose ``: name_(1), rows{} {`` starts at [at]."""
        at += 1
        while at < end:
            while at < end and not self.sign(at, "(", "{"):
                after = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
                at = after or at + 1
            at = self.tokens.after(at)
            at += self.sign(at, "...")
            if self.sign(at, "{"):
                return at
            if self.sign(at, ","):
                at += 1
            elif self.kinds[at] != NAME:
                break
        raise self.not_read(at)

    def _is_maker(self, name: int, owner: str | None) -> bool:
        """Whether the function at [name] makes or ends one of its class, and is called so."""
        if self.sign(name - 1, "~"):
            return True
        if self.sign(name - 1, "::"):
            before = name - 2
            if self.sign(before, ">"):
                before = self._start_of(before) - 1
            return self.words[before] == self.words[name]
        return bool(owner) and owner.rpartition(".")[2] == self.words[name]

    def _start_of(self, closes: int) -> int:
        """The ``<`` that the ``>`` at [closes] closes."""
        deep, at = 0, closes
        while at > 0:
            deep += self.sign(at, ">") - self.sign(at, "<")
            if not deep:
                break
            at = self.tokens.opening.get(at, at) - 1
        return at

    def _path_to(self, name: int) -> str:
        """The name at [name] after those before it, ``Page.turn`` for ``shop::Page<T>::turn``, but
        for the namespaces that the file is in."""
        names = [self.words[name]]
        while self.sign(name - 1, "::"):
            name -= 2
            if self.sign(name, ">"):
                name = self._start_of(name) - 1
            if self.kinds[name] != NAME:
                break
            names.append(self.words[name])
        while len(names) > 1 and names[-1] in self._parts:
            names.pop()
        return ".".join(reversed(names))

    def _defined(
        self, name: int | None, opens: int, owner: str | None, words: set[str], typed: bool
    ) -> None:
        """Note the function with a body at [opens]."""
        if name is None:
            return
        word = self.words[name]
        called = self._is_macro(name) or not self.plain or owner
        if called and not typed and not self.sign(name - 1, "::", "~"):
            # TEST(Ledger, Posts) { ... }
            self.tests += self.tested and bool(_TESTED.fullmatch(word))
            return
        if self._is_maker(name, owner):
            self.declared.add(name)
            return
        if self.sign(name - 1, "::"):
            self.declared.add(name)
            path = self._path_to(name)
            self.define(path, "method" if "." in path else "function", name)
            if "." in path:
                self.within.add(path.rpartition(".")[0])
            return
        self._name(name, "method" if owner else "function", owner)
        if owner == "":
            self.tests += self.tested and bool(_TEST_FUNCTION.fullmatch(word))
            if "static" in words:
                self.closed.add(word)

    def _parameters(self, opens: int, closes: int) -> list[int]:
        """The names that are given to what a function, or a template, takes."""
        found = []
        at = opens + 1
        while at < closes:
            start, name, stopped = at, None, False
            while at < closes and not self.sign(at, ","):
                if self.sign(at, "="):
                    stopped = True
                after = self.angles(at, _NEVER_IN_A_TYPE) if self.sign(at, "<") else None
                if not stopped:
                    if self.sign(at, "(") and self.sign(self.tokens.after(at), "("):
                        name = self._inner(at)[0]
                        stopped = name is not None
                        takes = self.tokens.after(at)
                        self._parameters(takes, self.tokens.closing[takes])
                    elif name is not None and self._is_macro(at) and not self._is_macro(name):
                        # void *held UNUSED
                        pass
                    elif self._is_free(at):
                        name = at if self._can_name(start, at) else None
                    elif not self.sign(at, "[") and not self._is_macro(at):
                        name = None
                at = after or self.tokens.after(at)
            if name is not None:
                self.declared.add(name)
                found.append(name)
            at += 1
        return found

    def _can_name(self, start: int, token: int) -> bool:
        """Whether the name at [token] is one that is given, after a type, and not the type."""
        before = token - 1
        if self.sign(before, "::") or self.sign(token + 1, "::", "<"):
            return False
        while self._word(before) in _BESIDE_A_TYPE and before >= start:
            if self._word(before) == "typename":
                return True
            before -= 1
        if before < start:
            return False
        return self._word(before) not in _TAGS or self._word(before) == "class"

    # Names that a function declares for itself

    def _locals(self) -> None:
        reached = -1
        for opens, closes in sorted(self._bodies):
            if closes > reached:
                self._locals_of(max(opens, reached + 1), closes)
                reached = closes

    def _locals_of(self, opens: int, closes: int) -> None:
        """Note each name that is declared in the function whose body is at [opens]."""
        blocks = []
        types = self._type_ends(opens, closes)
        for token in range(opens, closes):
            if self.sign(token, "{"):
                blocks.append(self.tokens.closing[token])
                continue
            if blocks and token == blocks[-1]:
                blocks.pop()
                continue
            last = blocks[-1] if blocks else closes
            if self.kinds[token] != NAME:
                if self.sign(token, "[") and self._binds(token):
                    for name in range(token + 1, self.tokens.closing[token], 2):
                        self._local(name, token, last)
                continue
            word = self._word(token)
            if word in _TAGS:
                self._local_type(token, last)
            elif word == "using" and self.sign(token + 2, "="):
                self._local(token + 1, token, last)
            elif not word and token not in self.declared and self._is_local(token, types):
                self._local(token, token, last)
                self._more_locals(token, last)

    def _type_ends(self, first: int, last: int) -> set[int]:
        """Every ``>`` that ends a type, from [first] to [last]."""
        found = set()
        for token in range(first, last):
            if self.sign(token, "<") and self.kinds[token - 1] == NAME:
                after = self.angles(token, _NEVER_IN_A_TYPE)
                if after is not None and not self._compares(token, after):
                    found.add(after - 1)
        return found

    def _compares(self, token: int, end: int) -> bool:
        """Whether what is between ``<`` and ``>`` is code: ``a < b && c > d``."""
        while token < end:
            if self.sign(token, "&&", "||", "?", "==", "!="):
                return True
            token = self.tokens.after(token)
        return False

    def _binds(self, token: int) -> bool:
        """Whether the ``[`` at [token] is that of ``auto [row, cell] = ...``."""
        before = token - 1
        while self.sign(before, "&", "&&"):
            before -= 1
        return self._word(before) == "auto"

    def _local(self, name: int, first: int, last: int) -> None:
        if self.kinds[name] == NAME:
            self.declared.add(name)
            self.scopes.add(self.words[name], first, last)

    def _local_type(self, token: int, last: int) -> None:
        name = token + 1
        name += self._word(name) in ("class", "struct")
        named = self._is_free(name)
        opens = name + named
        if self.sign(opens, ":"):
            while not self.sign(opens, "{", ";", ")") and opens < last:
                opens += 1
        if not self.sign(opens, "{"):
            return
        # struct page { ... } front, *back;
        after = self.tokens.after(opens)
        while self.sign(after, "*"):
            after += 1
        if self._is_free(after) and self.sign(after + 1, "=", ";", ",", "["):
            self._local(after, after, last)
            self._more_locals(after, last)
        if named:
            self._local(name, token, last)
            self._own_types.add(self.words[name])
        if self._word(token) == "enum":
            at, closes = opens + 1, self.tokens.closing[opens]
            while at < closes:
                self._local(at, token, last)
                while at < closes and not self.sign(at, ","):
                    at = self.tokens.after(at)
                at += 1

    def _is_local(self, token: int, types: set[int]) -> bool:
        """Whether the name at [token] is declared there: it stands after a type."""
        if not self.sign(token + 1, *_AFTER_A_NAME) and not self._is_macro(token + 1):
            return False
        before = token - 1
        points = False
        points_to = ("*",) if self.plain else ("*", "&", "&&")
        while self.sign(before, *points_to) or self._word(before) in ("const", "restrict"):
            points = points or self.kinds[before] != NAME
            before -= 1
        word = self._word(before)
        if word in _TYPES or before in types:
            return True
        if before in self.tokens.opening and self.is_name(
            self.tokens.opening[before] - 1, *_TYPE_OF
        ):
            return True
        if self.kinds[before] != NAME or (word and word not in _BESIDE_A_TYPE):
            return False
        if not points:
            return not self.sign(before - 1, ".", "->") and not self._is_label(before)
        # page * size: a type only where a statement starts with it.
        while self.sign(before - 1, "::") and self.kinds[before - 2] == NAME:
            before -= 2
        if self._word(before - 1) in _TAGS or self._word(before - 1) in _BESIDE_A_TYPE:
            return True
        if self.sign(before - 1, ";", "{", "}", ":"):
            return True
        if not self.sign(before - 1, "("):
            return False
        # if (row & LAST) asks, and for (Row &row : rows) declares.
        starts = self._word(before - 2) in ("for", "if", "while", "switch")
        if starts and self.sign(token + 1, "=", ":"):
            return True
        return self._word(before - 2) == "catch" or self.sign(before - 2, "]")

    def _is_label(self, token: int) -> bool:
        return self.sign(token - 1, "::") and not self._is_free(token - 2)

    def _more_locals(self, token: int, last: int) -> None:
        """Note each more name that the statement of the one at [token] declares."""
        at = token + 1
        while at < last and at not in self.tokens.opening and not self.sign(at, ";"):
            if at in self._passed:
                # The one before it in the same statement has noted the rest.
                return
            self._passed.add(at)
            if not self.sign(at, ","):
                at = self.tokens.after(at)
                continue
            at += 1
            while self.sign(at, "*", "&") or self._word(at) == "const":
                at += 1
            if self._is_free(at) and self.sign(at + 1, "=", ",", ";", "[", "{"):
                self._local(at, token, last)

    # Uses

    def _reads(self) -> None:
        """Read every token: the names used, one after a dot with its dot."""
        for token in range(self.tokens.count):
            if self.kinds[token] != NAME or token in self.declared or token in self._aside:
                continue
            word = self.words[token]
            if self._word(token):
                continue
            if self.sign(token - 1, ".", "->"):
                self.uses.add(f".{word}")
                continue
            if self._word(token - 1) == "goto":
                continue
            if self.sign(token + 1, ":") and self.sign(token - 1, ";", "{", "}", ":"):
                # again: is where a goto goes to.
                continue
            if self.sign(token - 1, "::") and token > 1:
                before = token - 2
                if self.sign(before, ">"):
                    before = self._start_of(before) - 1
                if self.kinds[before] == NAME and not self._word(before):
                    self.uses.add(f".{word}")
                    self.uses.add(f"{self.words[before]}.{word}")
                    continue
            tagged = self._word(token - 1) in _TAGS and word not in self._own_types
            if tagged or self.scopes.of(word, token) is None:
                # In struct page page; the first is no field and no variable.
                self.uses.add(word)


# The language

SECTION = "c"
_HEADERS = (".h", ".hh", ".hpp", ".hxx", ".h++", ".inl", ".ipp", ".tcc")
LANGUAGES = {
    "C": (".c", ".h"),
    "C++": (".cc", ".cpp", ".cxx", ".c++", *_HEADERS[1:]),
}
ENDINGS = (".c", ".cc", ".cpp", ".cxx", ".c++", *_HEADERS)
SEPARATOR = "/"
UNSEEN = (
    "In C and C++, a file that uses a member without naming the class or struct is not seen, nor "
    "is what a macro makes, nor an include that the build finds in a folder of its own."
)
UNIMPORTED = "through an include"
CAUTIOUS = True
SIGNS = ("::", ".", "#")
TWICE = frozenset({"class", "enum", "struct", "union"})
FOLLOWED = False


def _text_of(source: bytes) -> str:
    """The text of a file; what is not UTF-8 stands in the comments of an old one."""
    try:
        return decoded(source)
    except Unreadable:
        return decoded(source.decode("utf-8-sig", "replace").encode())


_TRIES = 3
"""How many parts of a file that are no code are left out."""


def _is_header(path: str) -> bool:
    return path.endswith(_HEADERS)


def _plain(path: str) -> bool | None:
    """Whether the file at [path] is C and not C++; None for a header, whose name does not tell."""
    return None if path.endswith(".h") else path.endswith(".c")


def _read(path: str, source: bytes, uses: bool) -> tuple[Written, _File]:
    text = _text_of(source)
    written = Written(text, _is_header(path))
    try:
        tokens = Tokens(written.text, _SYNTAX)
    except Unreadable:
        written = Written(text, _is_header(path), even=False)
        tokens = Tokens(written.text, _SYNTAX)
    if _generated(text[: min(tokens.starts[0], written.first)]):
        raise LeftOut("generated")
    file = None
    for again in range(_TRIES, -1, -1):
        try:
            file = _File(tokens, _plain(path), is_test(path), uses, written.naming)
            break
        except RecursionError:
            raise Unreadable("line 1: nested too deeply") from None
        except Unreadable as error:
            if not again or not written.without(int(str(error).split(":")[0][5:])):
                raise
            tokens = Tokens(written.text, _SYNTAX)
    for name, at in written.macros:
        if name not in file._seen:
            file._seen.add(name)
            file.defines.append((name, "macro", tokens.line(at)))
    file.uses |= {name for name in written.uses if name not in _KEYWORDS}
    return written, file


def read(path: str, source: bytes, uses: bool = True) -> _File:
    """What the file [path], whose bytes are [source], holds, the names it [uses] too or not.
    Raises Unreadable or LeftOut."""
    return _read(path, source, uses)[1]


_WORD = re.compile(r"[\w$]+")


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
    """The names [source] defines, and every word in it outside its comments, in what a condition
    leaves out too: a scanner cannot tell every way in which a name is made."""
    try:
        file = read(path, source, uses=False)
    except (LeftOut, Unreadable):
        return None
    found = {tuple(name.split(".")) for name, _, _ in file.defines}
    code = _COMMENT_OR_TEXT.sub(lambda part: part.group(1) or " ", _text_of(source))
    found.update((word,) for word in set(_WORD.findall(code)))
    return found


_COMMENT_OR_TEXT = re.compile(
    r"(\"(?:[^\"\\\n]|\\[\s\S])*+\"|'(?:[^'\\\n]|\\[\s\S])*+')|//(?:[^\\\n]|\\\n?)*+|/\*[\s\S]*?\*/"
)

GIVING = r"^[[:space:]]*[A-Z][A-Z0-9_]*[(]"
"""What a line holds that may define a name which no file has: a macro, which may write a part of a
name after another."""
_CALL = re.compile(r"^\s*([A-Z][A-Z0-9_]*)\(([^)\n]*)", re.MULTILINE)


def given_on(text: str) -> set[str]:
    """The macros that lines of [text] start with, each with the names it is given."""
    return {
        f"@{macro} {word}"
        for macro, given in _CALL.findall(text)
        for word in _WORD.findall(given)
        if len(word) > 2
    }


def prefixes(path: str) -> frozenset[str]:
    """What can come before a name defined in the file at [path]: nothing that its path tells."""
    return frozenset()


_NAMESPACE = re.compile(r"^[ \t]*(?:inline[ \t]+)?namespace[ \t]+([\w:]+)", re.MULTILINE)


def called(root: Path, path: str, source: bytes) -> frozenset[str]:
    """What else can come before a name of the file at [path]: the namespaces that [source] opens,
    each by itself and after those that it opens before."""
    names = [found.split("::") for found in _NAMESPACE.findall(source.decode("utf-8", "replace"))]
    opened = list(dict.fromkeys(tuple(filter(None, parts)) for parts in names))[:8]
    held = {tail for parts in opened for tail in tails(parts)}
    for at, parts in enumerate(opened):
        for before in opened[:at]:
            held |= tails((*before, *parts))
    return frozenset(held)


# The atlas: one file


def indexed(path: str) -> bool:
    return path.endswith(ENDINGS)


def entry(path: str, source: bytes) -> dict:
    """What the file [path], whose bytes are [source], defines, includes and uses."""
    try:
        written, file = _read(path, source, uses=True)
    except LeftOut as why:
        return {"left out": str(why)}
    except Unreadable as error:
        return {"error": str(error)}
    line = file.tokens.line
    here = {name for name, _, _ in file.defines}
    return {
        "closed": sorted(file.closed),
        "declared": sorted(file.declares - here),
        "defines": sorted([list(found) for found in file.defines], key=lambda item: item[2]),
        "imports": [[name, quoted, line(at)] for name, quoted, at in written.includes],
        "opens": sorted(file.opens),
        "spaces": file.spaces,
        "supers": file.supers,
        "tests": file.tests,
        "uses": sorted(file.uses),
        "within": sorted(file.within),
    }


# The atlas: the files together

_ROOTS = frozenset({"inc", "include", "includes", "src", "source", "lib"})
"""The folders from which a build mostly finds what is included."""
_OF_THE_SYSTEM = frozenset(
    {"aio", "arpa", "asm", "assert", "complex", "ctype", "dirent", "dlfcn", "errno", "fcntl"}
    | {"fenv", "float", "fnmatch", "ftw", "getopt", "glob", "grp", "iconv", "inttypes", "io"}
    | {"iso646", "langinfo", "libgen", "limits", "linux", "locale", "mach", "machine", "malloc"}
    | {"math", "memory", "net", "netdb", "netinet", "poll", "pthread", "pwd", "regex", "sched"}
    | {"search", "semaphore", "setjmp", "signal", "spawn", "stdalign", "stdarg", "stdatomic"}
    | {"stdbool", "stddef", "stdint", "stdio", "stdlib", "stdnoreturn", "string", "strings"}
    | {"sys", "syslog", "termios", "tgmath", "threads", "time", "uchar", "unistd", "utime"}
    | {"wchar", "wctype", "windows", "wordexp"}
)
"""The headers, and the folders of them, that come with the system: a repository that has one of
the same name keeps it for a system without."""


def link(entries: dict[str, dict], settings: Settings) -> tuple[dict[str, str], list[Edge]]:
    """What each file is included as, and each name that a file takes from another."""
    linker = _Linker(entries)
    return linker.modules, linker.edges()


class _Linker:
    """Which file each name comes from: one that the user's file includes, or the one that defines
    what such a file declares."""

    def __init__(self, entries: dict[str, dict]) -> None:
        self.entries = entries
        self.modules = {name: _included_as(name) for name in entries}
        self.by_name: dict[str, list[str]] = defaultdict(list)
        """The files with each name, without their folders."""
        for name in entries:
            self.by_name[posixpath.basename(name)].append(name)
        self.numbers = {name: number for number, name in enumerate(entries)}
        self.included = {
            name: [
                (found, written, line)
                for written, quoted, line in held.get("imports", ())
                if (found := self._find(name, written, quoted)) not in (None, name)
            ]
            for name, held in entries.items()
        }
        self.defined: dict[str, list[tuple[str, str]]] = defaultdict(list)
        """The files that define each name at the top, with its kind."""
        self.members: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        """The members of each class, by its name, that each file defines."""
        self.says: dict[str, int] = defaultdict(int)
        """The files that declare each name, a bit for each."""
        for name, held in entries.items():
            for qualname, kind, _ in held.get("defines", ()):
                owner, _, last = qualname.rpartition(".")
                if owner:
                    self.members[owner][name].add(last)
                else:
                    self.defined[qualname].append((name, kind))
            for declared in held.get("declared", ()):
                self.says[declared] |= 1 << self.numbers[name]
        self.reach = self._reaches()

    def _find(self, user: str, written: str, quoted: bool) -> str | None:
        """The file that ``#include "[written]"`` in [user] takes, if one alone can be it."""
        if quoted:
            beside = posixpath.normpath(posixpath.join(posixpath.dirname(user), written))
            if beside in self.entries:
                return beside
        path = posixpath.normpath(written)
        while path.startswith("../"):
            path = path[3:]
        ending = f"/{path}"
        found = [
            name
            for name in self.by_name.get(posixpath.basename(path), ())
            if name == path or name.endswith(ending)
        ]
        if not quoted:
            if path.partition("/")[0].removesuffix(".h") in _OF_THE_SYSTEM:
                return None
            if "/" in path:
                found = [name for name in found if self._root_of(name, path) in _ROOTS | {""}]
        if len(found) > 1:
            # A copy of a library within another has its own files.
            near = [name for name in found if _shares(name, user, path)]
            found = near or found
        return found[0] if len(found) == 1 else None

    @staticmethod
    def _root_of(name: str, path: str) -> str:
        return posixpath.basename(name[: -len(path)].rstrip("/"))

    def _reaches(self) -> dict[str, int]:
        """Every file that each file includes, or that those include, a bit for each."""
        reach = {
            name: sum(1 << self.numbers[found] for found in {one[0] for one in held})
            for name, held in self.included.items()
        }
        # Files that include each other have the same reach, so go on until nothing is added.
        order = self._deepest_first()
        changed = True
        while changed:
            changed = False
            for name in order:
                whole = reach[name]
                for found, _, _ in self.included[name]:
                    whole |= reach[found]
                if whole != reach[name]:
                    reach[name] = whole
                    changed = True
        return reach

    def _deepest_first(self) -> list[str]:
        order: list[str] = []
        seen: set[str] = set()
        for start in self.included:
            stack = [(start, iter(self.included[start]))] if start not in seen else []
            seen.add(start)
            while stack:
                name, rest = stack[-1]
                for found, _, _ in rest:
                    if found not in seen:
                        seen.add(found)
                        stack.append((found, iter(self.included[found])))
                        break
                else:
                    order.append(name)
                    stack.pop()
        return order

    def edges(self) -> list[Edge]:
        return [edge for name in self.entries for edge in self._edges_of(name)]

    def _edges_of(self, user: str) -> Iterator[Edge]:
        held = self.entries[user]
        lines: dict[str, tuple[int, str]] = {}
        for found, written, line in self.included[user]:
            lines.setdefault(found, (line, written))
        taken: dict[str, set[str]] = {found: set() for found in lines}
        if "uses" in held:
            for name, files in self._names_of(user, held).items():
                for file in files:
                    taken.setdefault(file, set()).add(name)
        for file, names in sorted(taken.items()):
            line, written = lines.get(file, (0, ""))
            yield Edge(user, file, line, tuple(sorted(names)), written, None, ())

    def _names_of(self, user: str, held: dict) -> dict[str, list[str]]:
        """Each name that [user] takes, with the files that it takes it from."""
        own = {name for name, _, _ in held["defines"] if "." not in name}
        hidden = self._members_seen(user, held)
        found: dict[str, list[str]] = {}
        for name in held["uses"]:
            space, _, last = name.rpartition(".")
            if last in found:
                continue
            if name[0] == ".":
                # A macro takes the place of its name wherever that stands: address->first_part.
                files = [file for file, _ in self.defined.get(last, ())]
                if len(files) == 1 and files[0] != user and self._is_macro_near(user, last):
                    found[last] = files
                continue
            if space or (name not in own and name not in hidden):
                files = self._files_of(user, held, last, space)
                if files:
                    found[last] = files
        uses = set(held["uses"])
        for name in list(found):
            found[name] += self._bodies_of(user, name, found[name], uses)
        return found

    def _is_macro_near(self, user: str, name: str) -> bool:
        file, kind = self.defined[name][0]
        return kind == "macro" and bool(self.reach[user] >> self.numbers[file] & 1)

    def _files_of(self, user: str, held: dict, name: str, space: str) -> list[str]:
        """The files that [user] takes [name] from, which it reads in [space] or by itself."""
        reach = self.reach[user]
        near = [
            file
            for file, kind in self.defined.get(name, ())
            if file != user
            and reach >> self.numbers[file] & 1
            and self._sees(held, file, name, space, kind)
        ]
        if len(near) > 1:
            direct = {one[0] for one in self.included[user]}
            near = [file for file in near if file in direct]
        if near or self._is_defined_near(user, name):
            return near if len(near) == 1 else []
        said = self.says.get(name, 0)
        if not said & (reach | 1 << self.numbers[user]):
            return []
        # Another file says that there is such a function, and one defines it.
        far = [
            file
            for file, kind in self.defined.get(name, ())
            if kind not in ("constant", "macro", "type")
            and file != user
            and name not in self.entries[file]["closed"]
            and self._sees(held, file, name, space, kind)
        ]
        if len(far) > 1:
            said &= reach
            far = [file for file in far if self.reach[file] & said]
        if len(far) > 1:
            # A test may have a function of its own in place of the real one.
            far = [file for file in far if not is_test(file)]
        return far if len(far) == 1 else []

    def _is_defined_near(self, user: str, name: str) -> bool:
        reach = self.reach[user]
        return any(reach >> self.numbers[file] & 1 for file, _ in self.defined.get(name, ()))

    def _sees(self, held: dict, file: str, name: str, space: str, kind: str) -> bool:
        """Whether [name] of [file], read in [space] or by itself, is what a file with the entry
        [held] means."""
        if kind == "macro":
            return not space
        within = self.entries[file]["spaces"].get(name, "")
        if space:
            return within.rpartition("::")[2] == space
        if not within or within in held["opens"]:
            return True
        return any(within.endswith(f"::{opened}") for opened in held["opens"])

    def _members_seen(self, user: str, held: dict) -> set[str]:
        """The members of the classes that [user] writes functions of, and of what those extend:
        in there, a name is theirs first."""
        reach = self.reach[user] | 1 << self.numbers[user]
        found: set[str] = set()
        queue = {*held["within"], *held["supers"]}
        seen: set[str] = set()
        while queue:
            owner = queue.pop()
            if owner in seen:
                continue
            seen.add(owner)
            for file, members in self.members.get(owner, {}).items():
                if reach >> self.numbers[file] & 1:
                    found |= members
                    queue |= set(self.entries[file]["supers"].get(owner, ()))
        return found

    def _bodies_of(self, user: str, name: str, files: list[str], uses: set[str]) -> list[str]:
        """The files that hold the functions of the class [name], of one of [files], which are
        used in [user]."""
        found = []
        for file, members in self.members.get(name, {}).items():
            if file in files or file == user:
                continue
            if any(self.reach[file] >> self.numbers[one] & 1 for one in files) and any(
                f".{member}" in uses for member in members
            ):
                found.append(file)
        return found


def _included_as(name: str) -> str:
    """What the file [name] is mostly included as: its path from an ``include`` folder."""
    folders = name.split("/")
    for at in range(len(folders) - 2, -1, -1):
        if folders[at] in ("include", "inc"):
            return "/".join(folders[at + 1 :])
    return name


def _shares(name: str, user: str, path: str) -> bool:
    """Whether [name], found as [path], is in the folder that a part of the path of [user] is."""
    root = name[: -len(path)].rstrip("/")
    while posixpath.basename(root) in _ROOTS:
        root = posixpath.dirname(root)
    return bool(root) and user.startswith(f"{root}/")


def given(entry: dict, name: str) -> list[str]:
    return [name]


def in_star(entry: dict, name: str) -> bool:
    return False


_TEST_FOLDER = re.compile(r"(?:unit|gtest)?[-_]?tests?(?:uite)?|t|spec", re.IGNORECASE)
_TEST_FILE = re.compile(
    r"(?:test[-_]\w[\w-]*|[\w-]+[-_](?:unit)?tests?|\w+Tests?|Test[A-Z]\w*|t-[\w-]+)"
    r"\.(?:c|cc|cpp|cxx|c\+\+)"
)


def is_test(path: str) -> bool:
    *folders, name = path.split("/")
    return any(map(_TEST_FOLDER.fullmatch, folders)) or bool(_TEST_FILE.fullmatch(name))


def test_count(entry: dict) -> int:
    """How many tests the file of [entry] has: each ``TEST(...) { }`` and what is like it, and each
    function of a test whose name starts with ``test_``."""
    return entry.get("tests", 0)
