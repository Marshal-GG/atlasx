"""Which page could describe the code that none describes yet: the one that speaks most of it.

In a repository that has docs already, somebody has to say once which page belongs to which code.
The docs hold most of the answer, as they name files and folders all the time.
"""

from __future__ import annotations

import posixpath
import re
from collections import Counter, defaultdict
from collections.abc import Collection
from dataclasses import dataclass

from atlasx.check import _plain
from atlasx.names import about_the_past
from atlasx.pages import Pages, _folders_above

# A word with the signs that file names have, and what leads to it: `src/shop/refunds.py`.
_PLACE = re.compile(r"(?:\.{1,2}/)*[\w@+-][\w.@+-]*(?:/[\w.@+-]+)*/?")
_BY_PATH = 3
"""How much it counts when a page names a file with a folder of its path."""
_BY_NAME = 2
"""And with its name alone, when no other file is called so."""
_BY_FOLDER = 1
"""And when it names the folder that the file is in."""
_TOGETHER = 1
"""How much the other files in its folder count, on average, beside the file itself: one page for a
folder reads better than one for each file in it."""
_WIDTH = 100

# Docs that name code and are not kept up with it: what was planned, decided or found out one day,
# and what tells a coding agent how to work.
_DATED = re.compile(r"(?:19|20)\d\d[-_]?(?:0[1-9]|1[0-2])(?:\D|$)")
_OF_ITS_TIME = frozenset(
    {"adr", "adrs", "decisions", "investigations", "meetings", "minutes", "planning", "plans"}
    | {"postmortems", "proposals", "rfc", "rfcs", "roadmap", "todo", "agentreports"}
)
_FOR_AGENTS = frozenset({"agents", "claude", "copilotinstructions", "gemini", "skill"})


@dataclass(frozen=True)
class Suggestion:
    """A page, and the code that it speaks most of."""

    doc: str
    paths: tuple[str, ...]
    """Files, and folders with a slash after them, as the page would name them."""
    files: tuple[str, ...]
    """The code files that they hold and no page describes yet."""

    @property
    def marker(self) -> str:
        """The comment for the page, ready to be pasted."""
        written = [f'"{path}"' if " " in path else path for path in self.paths]
        line = f"<!-- atlasx: describes {' '.join(written)} -->"
        if len(line) <= _WIDTH:
            return line
        return "\n".join(["<!-- atlasx: describes", *(f"  {path}" for path in written), "-->"])


def suggest(known: Pages, records: Collection[str] = ()) -> tuple[list[Suggestion], list[str]]:
    """The page that speaks most of each code file that has none, and the files no page names.

    The docs [records] are not asked, nor are others that are plainly of their time.
    """
    without = [finding.target for finding in known.undescribed()]
    docs = [doc for doc in known.docs if doc not in records and _is_kept_up(doc)]
    best = _spoken_of_most(known, docs, without)
    by_doc: dict[str, list[str]] = defaultdict(list)
    for name in without:
        if name in best:
            by_doc[best[name]].append(name)
    folders = _whole_folders(without, best)
    found: list[Suggestion] = []
    given: set[str] = set()
    for doc, names in sorted(by_doc.items()):
        mine = sorted(folder for folder, owner in folders.items() if owner == doc)
        inside = [name for name in without if any(name.startswith(folder) for folder in mine)]
        alone = [name for name in names if name not in inside]
        given.update(inside, alone)
        found.append(Suggestion(doc, (*mine, *alone), tuple(sorted({*inside, *alone}))))
    return found, [name for name in without if name not in given]


def _is_kept_up(doc: str) -> bool:
    """Whether [doc] can be a page that changes with the code, as far as its path tells."""
    *folders, name = doc.split("/")
    words = [
        _plain(re.sub(r"^\d+[-_. ]+", "", part)) for part in (*folders, name.rsplit(".", 1)[0])
    ]
    return not (
        about_the_past(doc)
        or _DATED.search(doc)
        or any(word in _OF_ITS_TIME for word in words)
        or words[-1] in _FOR_AGENTS
        or any(folder.startswith(".") for folder in folders)
    )


def _spoken_of_most(known: Pages, docs: list[str], code: list[str]) -> dict[str, str]:
    """For each file of [code] that one of [docs] names, the one that speaks most of it.

    A page that names many files, as an index of them all does, says little of each.
    """
    ends: dict[str, list[str]] = defaultdict(list)
    for name in known.code():
        parts = name.split("/")
        for start in range(len(parts)):
            ends["/".join(parts[start:])].append(name)
    held: dict[str, list[str]] = defaultdict(list)
    for name in code:
        held[posixpath.dirname(name)].append(name)
    scores: dict[str, dict[str, float]] = defaultdict(dict)
    for doc in docs:
        said: Counter[str] = Counter()
        near = posixpath.dirname(doc)
        for match in _PLACE.finditer(known.tree.text(doc) or ""):
            place = match.group(0).rstrip(".")
            if place.startswith("."):
                place = posixpath.normpath(posixpath.join(near, place))
            named = ends.get(place, ())
            if len(named) == 1:
                said[named[0]] += _BY_PATH if "/" in place else _BY_NAME
            for name in held.get(place.rstrip("/"), ()) if "/" in place else ():
                said[name] += _BY_FOLDER
        for name, count in said.items():
            scores[name][doc] = count / len(said) ** 0.5
    best: dict[str, str] = {}
    for names in held.values():
        together: Counter[str] = Counter()
        for name in names:
            together.update({doc: score / len(names) for doc, score in scores[name].items()})
        for name in names:
            own = scores[name]
            if own:
                best[name] = max(
                    own, key=lambda doc: (own[doc] + _TOGETHER * together[doc], -len(doc), doc)
                )
    return best


def _whole_folders(code: list[str], best: dict[str, str]) -> dict[str, str]:
    """The folders, with a slash after them, whose [code] one page can have as a whole.

    That is when it speaks most of more than half the files in it, and no other page does of any.
    """
    inside: dict[str, list[str]] = defaultdict(list)
    for name in code:
        for folder in _folders_above(name):
            inside[folder].append(name)
    # A folder that holds nothing but another folder says less than that one does.
    around = {
        above
        for folder, names in inside.items()
        if (above := posixpath.dirname(folder)) and len(inside[above]) == len(names)
    }
    whole: dict[str, str] = {}
    for folder, names in sorted(inside.items()):
        if folder in around or any(folder.startswith(above) for above in whole):
            continue
        owners = Counter(best[name] for name in names if name in best)
        if len(names) > 1 and len(owners) == 1 and 2 * owners.total() > len(names):
            whole[f"{folder}/"] = next(iter(owners))
    return whole
