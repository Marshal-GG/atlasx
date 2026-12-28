"""The hook that checks each commit: adding it to a repository, and seeing whether one has it.

A check that nobody switched on finds nothing, and nothing says so.  A repository can miss the hook
in more than one way, and each looks the same from the outside: the commits go through.
"""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from atlasx.names import _git
from atlasx.pages import Pages, Settings

SCRIPT = """\
#!/bin/sh
# Code and the page about it change in the same commit, or the message says why not, on a line of
# its own: Docs: none, <why, in 3 words or more>.  https://github.com/Marshal-GG/atlasx
exec atlasx check --staged --new-only --message "$1"
"""
_NAME = "commit-msg"
_RUNS = re.compile(r"^(?!\s*#).*\batlasx\b.*\bcheck\b.*--staged\b", re.MULTILINE)
"""A line of a hook that runs the check, and is not a comment."""
_ELSEWHERE = {
    ".pre-commit-config.yaml": "atlasx-commit",
    ".husky/commit-msg": "atlasx",
    "lefthook.yml": "atlasx",
}
"""Where the programs that manage hooks are told of atlasx, and by what word."""
_BY_ITSELF = re.compile(r"[/\\]atlasx\b|-m atlasx\b|\b(?:pipx|uvx|uv) (?:tool )?(?:run )?")
"""A hook that names the program's place, or has another program fetch it."""


@dataclass(frozen=True)
class State:
    """Whether the commits of a repository are checked."""

    on: bool
    said: str
    """What to say of it, in a few words."""
    missing: bool = False
    """Whether there is no hook at all yet, so that one can be added."""


def state(root: Path) -> State:
    """Whether git runs atlasx on each commit of the repository at [root], and if not, why."""
    folder = _folder(root)
    if folder is None:
        return State(False, "not a git repository")
    path = folder / _NAME
    text = _text(path)
    managed = next(
        (name for name, word in _ELSEWHERE.items() if word in (_text(root / name) or "")), ""
    )
    if text is None:
        if managed:
            return State(False, f"off: {managed} names atlasx, but no {_NAME} hook is installed")
        return State(False, f"off: no {_NAME} hook", missing=True)
    if not managed and not _runs(text):
        return State(False, f"off: its {_NAME} hook does not run atlasx check --staged")
    if not managed and not _BY_ITSELF.search(text) and shutil.which("atlasx") is None:
        return State(False, "off: its hook cannot find atlasx, which is not in the PATH")
    if os.name == "posix" and not os.access(path, os.X_OK):
        return State(False, f"off: git skips its {_NAME} hook, which is not executable")
    if not _asks_for_pages(root):
        return State(False, "on, but no page says yet what code it describes: see atlasx pages")
    return State(True, "on")


def add(root: Path) -> State:
    """Add the hook to the repository at [root], which has none."""
    folder = _folder(root)
    if folder is None:
        return State(False, "not a git repository")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / _NAME
    path.write_text(SCRIPT, encoding="utf-8", newline="\n")
    path.chmod(0o755)
    now = state(root)
    where = path.relative_to(root.resolve()) if path.is_relative_to(root.resolve()) else path
    return State(now.on, f"added {where.as_posix()}; {now.said}")


def _folder(root: Path) -> Path | None:
    """The folder git takes its hooks from, which a setting can name, or None outside git."""
    said = _git(root, "rev-parse", "--git-path", "hooks") if root.is_dir() else None
    return None if said is None else (root.resolve() / said.strip()).resolve()


def _runs(text: str) -> bool:
    """Whether the hook that holds [text] runs the check, also through a variable of its own."""
    if _RUNS.search(text):
        return True
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    return "atlasx" in "\n".join(lines) and any("check" in x and "--staged" in x for x in lines)


def _asks_for_pages(root: Path) -> bool:
    """Whether a page says what it describes: without one the hook has nothing to compare."""
    return bool(Pages(root, Settings()).described)


def _text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
