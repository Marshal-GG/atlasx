"""The hook that checks each commit: adding it to a repository, and seeing whether one has it.

A check that nobody switched on finds nothing, and nothing says so.  A repository can miss the hook
in more than one way, and each looks the same from the outside: the commits go through.
"""

from __future__ import annotations

import os
import posixpath
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from atlasx.git import _blobs, _git
from atlasx.pages import Pages, Settings, described_in

LINE = 'atlasx check --staged --new-only --message "$1"'
"""What a commit-msg hook runs."""
_NAME = "commit-msg"
_SCRIPT = """\
#!/bin/sh
# Code and the page about it change in the same commit, or the message says why not, on a line of
# its own: Docs: none, <why, in 3 words or more>.  https://github.com/Marshal-GG/atlasx
PATH="$PATH:$HOME/.local/bin" # where pipx and uv put it, for a program that does not look there
command -v atlasx >/dev/null || {
  echo "atlasx was not found, so nothing compared the docs with the code." >&2
  echo "To install it: pipx install atlasx" >&2
  exit 1
}
exec """


def script(folder: str = "") -> str:
    """The hook, which checks the repository or, when it is given, its [folder]."""
    line = LINE.replace(" --staged", f' --root "{folder}" --staged') if folder else LINE
    return f"{_SCRIPT}{line}\n"


SCRIPT = script()

_RUNS = re.compile(r"^(?!\s*#).*\batlasx\b.*\bcheck\b.*--staged\b", re.MULTILINE)
"""A line of a hook that runs the check, and is not a comment."""
_BY_ITSELF = re.compile(r"[/\\]atlasx\b|-m atlasx\b|\b(?:pipx|uvx|uv) (?:tool )?(?:run )?")
"""A hook that names the program's place, or has another program fetch it."""
_HOOKS = (
    "commit-msg",
    "pre-commit",
    "pre-push",
    "prepare-commit-msg",
    "post-commit",
    "post-checkout",
    "post-merge",
)
"""Hooks of git's that a repository may keep among its files."""
_EXAMPLES = re.compile(r"(?:^|/)(?:tests?|fixtures?|examples?|samples?|templates?)(?:/|$)", re.I)
_ALSO_THERE = ".local/bin"
"""Where pipx and uv put a program, in the person's own folder."""


@dataclass(frozen=True)
class _Manager:
    """A program that runs a repository's hooks, and is told of them in a file of its own."""

    name: str
    files: tuple[str, ...]
    """Where it is told of them: the first is the one to write when none is there."""
    word: str
    """What stands in that file when it runs the check."""
    mark: str
    """What stands in the hooks that it writes for git."""
    lines: str
    """What to put into its file."""
    install: str
    """The command that has it write them."""


_MANAGERS = (
    _Manager("husky", (".husky/commit-msg",), "atlasx", '/h"', LINE, "npx husky"),
    _Manager(
        "lefthook",
        tuple(
            f"{start}lefthook.{ending}"
            for start in ("", ".", ".config/")
            for ending in ("yml", "yaml", "toml", "json", "jsonc")
        ),
        "atlasx",
        "lefthook",
        "commit-msg:\n  commands:\n    atlasx:\n      run: " + LINE.replace('"$1"', "{1}"),
        "lefthook install",
    ),
    _Manager(
        "pre-commit",
        (".pre-commit-config.yaml", ".pre-commit-config.yml"),
        "atlasx-commit",
        "pre-commit",
        "  - repo: https://github.com/Marshal-GG/atlasx\n"
        "    rev: <version>\n    hooks:\n      - id: atlasx-commit",
        f"pre-commit install --hook-type {_NAME}",
    ),
)


@dataclass(frozen=True)
class State:
    """Whether the commits of a repository are checked."""

    on: bool
    said: str
    """What to say of it, in a few words."""
    missing: bool = False
    """Whether there is no hook at all yet, so that one can be added."""
    todo: str = ""
    """What to do about it, in one line or more."""


def state(root: Path, settings: Settings | None = None) -> State:
    """Whether git runs atlasx on each commit of the repository at [root], and if not, why."""
    folder = _folder(root)
    if folder is None:
        return State(False, "not a git repository")
    path = folder / _NAME
    held = _bytes(path)
    text = None if held is None else held.decode("utf-8", "replace")
    top = _top(root)
    manager, told = _manager(top)
    # Of a manager's own hook only the manager can say whether it finds what it runs.
    managed = bool(told) and manager is not None and manager.mark in (text or "")
    if text is None or not (managed or _runs(text)):
        return _off(root, top, folder, text, manager, told)
    if not managed and not _finds(text):
        return State(
            False,
            "off: its hook cannot find atlasx, which is not in the PATH",
            todo="To install it: pipx install atlasx",
        )
    broken = _broken(top, path, held or b"")
    if broken is not None and not broken.on:
        return broken
    if not Pages(root, settings).described:
        return State(
            False,
            "on, but no page says yet what code it describes",
            todo="See which page speaks of which code: atlasx pages --suggest",
        )
    return broken or State(True, "on")


def add(root: Path, settings: Settings | None = None) -> State:
    """Add the hook to the repository at [root], which has none."""
    folder = _folder(root)
    if folder is None:
        return State(False, "not a git repository")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / _NAME
    inside = (_git(root, "rev-parse", "--show-prefix") or "").strip().rstrip("/")
    path.write_text(script(inside), encoding="utf-8", newline="\n")
    path.chmod(0o755)
    now = state(root, settings)
    top = _top(root)
    kept = _kept_at(top, path)
    todo = now.todo
    if kept and _git(top, "check-ignore", "-q", "--", kept) is None:
        told = [f"It is a file of the repository, to be committed: git add --chmod=+x {kept}"]
        if not (_git(top, "check-attr", "eol", "--", kept) or "").rstrip().endswith(": lf"):
            told += ["Its line endings stay as they are with this line in .gitattributes:"]
            told += [f"{posixpath.dirname(kept)}/* text eol=lf"]
        todo = "\n".join([*told, *([todo] if todo else [])])
    where = kept or (path.relative_to(top).as_posix() if path.is_relative_to(top) else str(path))
    return State(now.on, f"added {where}; {now.said}", todo=todo)


def _off(
    root: Path,
    top: Path,
    folder: Path,
    text: str | None,
    manager: _Manager | None,
    told: str,
) -> State:
    """Why the commits of [root] are not checked, when the hook in [folder] holds [text]."""
    if manager is not None:
        if told:
            return State(
                False,
                f"off: {told} runs atlasx, but {manager.name}'s hooks are not installed here",
                todo=f"Install them, once in each clone: {manager.install}",
            )
        file = next((name for name in manager.files if (top / name).is_file()), manager.files[0])
        return State(
            False,
            f"off: {manager.name} runs its hooks, and is not told of atlasx",
            todo=f"Put this in {file}, then run {manager.install}:\n{manager.lines}",
        )
    kept = _switched_off(top, folder)
    if kept:
        return State(
            False,
            f"off: {kept} runs the check, but git does not take its hooks from there",
            todo="Switch the repository's hooks on, once in each clone:\n"
            f"git config core.hooksPath {posixpath.dirname(kept) or '.'}",
        )
    place = f"{folder.as_posix()}/{_NAME}"
    if _is_everyones(root):
        lines = f"[ ! -f atlasx.toml ] || {LINE} || exit 1"
        return State(
            False,
            "off: your own git settings have every repository take its hooks from "
            + folder.as_posix(),
            todo=f"Put this in {place}. It checks each repository that has an atlasx.toml:\n"
            + (lines if text is not None else f"#!/bin/sh\n{lines}"),
        )
    others = [] if text is not None or _kept_at(top, folder / _NAME) else _folders_of_others(top)
    if others:
        which = "Switch them on" if len(others) == 1 else "Switch on those in use"
        lines = [f"git config core.hooksPath {name}" for name in others]
        return State(
            False,
            f"off: the repository keeps hooks in {' and in '.join(others)}, and git does not look "
            "there",
            todo="\n".join(
                [f"{which}, once in each clone, and then run atlasx hook again:", *lines]
            ),
        )
    if text is None:
        return State(False, f"off: no {_NAME} hook", missing=True)
    return State(
        False,
        f"off: its {_NAME} hook does not run atlasx check --staged",
        todo=f"Put this line in {place}, before any line that starts with exec:\n{LINE} || exit 1",
    )


def _broken(top: Path, path: Path, held: bytes) -> State | None:
    """What keeps the hook at [path], which holds [held], from running, here or for others."""
    if os.name == "posix" and not os.access(path, os.X_OK):
        return State(
            False,
            f"off: git skips its {_NAME} hook, which is not executable",
            todo=f"chmod +x {path.as_posix()}",
        )
    kept = _kept_at(top, path)
    lines = "Windows line endings, which a shell on macOS and Linux cannot read"
    todo = "Save it with the line endings of Linux (LF)"
    if kept:
        folder = posixpath.dirname(kept)
        todo += f", and keep them so with this line in .gitattributes:\n{folder}/* text eol=lf"
    if os.name == "posix" and b"\r\n" in held:
        return State(False, f"off: its {_NAME} hook has {lines}", todo=todo)
    if not kept:
        return None
    if b"\r\n" in (_blobs(top, [f":{kept}"])[0] or b""):
        return State(True, f"on here, but its hook has {lines}", todo=todo)
    if (_git(top, "ls-files", "-s", "--", kept) or "").startswith("100644 "):
        return State(
            True,
            "on here, but git skips it on macOS and Linux, as it is not executable",
            todo=f"git update-index --chmod=+x {kept}",
        )
    return None


# A commit made up to see what happens to it


def tried(root: Path, settings: Settings | None = None) -> State:
    """What becomes of a commit that changes code without its page, when the hook runs on it.

    Nobody makes that commit: it is in an index and a store of its own, which are thrown away.
    """
    now = state(root, settings)
    if not now.on:
        return now
    top = _top(root)
    inside = (_git(root, "rev-parse", "--show-prefix") or "").strip()
    known = Pages(root, settings)
    listed = _git(root, "ls-tree", "-r", "-z", "--name-only", "HEAD") or ""
    names = sorted(name for name in listed.split("\0") if name and name not in known.docs)
    # What a page says only on the disk is not in the commit that this one comes after.
    docs = sorted({each.doc for each in known.described})
    texts = _blobs(root, [f"HEAD:./{doc}" for doc in docs])
    said_then = {
        doc: described_in(doc, (text or b"").decode("utf-8", "replace"), known.folders)
        for doc, text in zip(docs, texts, strict=True)
    }
    changed = next(
        (
            (name, page)
            for name in names
            for page in {each.doc: None for each in known.closest(name)}
            if any(each.holds(name) for each in said_then[page])
        ),
        None,
    )
    if changed is None:
        return State(
            False,
            "on, but nothing can be tried: no page that is committed says what code it describes",
            todo="Commit the pages, and then run atlasx hook --try again",
        )
    name, page = changed
    with tempfile.TemporaryDirectory() as made_up:
        said, status = _with_a_change(top, inside + name, Path(made_up))
    tried_with = f"a commit that changed {name} without {page} was"
    if status and page in said and name in said:
        return State(True, f"{now.said}: {tried_with} refused", todo=now.todo)
    why = "let through" if not status else "stopped, but not for that"
    shown = "\n".join(line for line in said.splitlines() if line.strip())
    return State(False, f"off: {tried_with} {why}", todo=shown)


def _with_a_change(top: Path, name: str, folder: Path) -> tuple[str, int]:
    """What the hook says of a commit that changes the file [name] of the repository at [top], and
    how it ends.  All that git writes for it goes into [folder]."""
    index = _git(top, "rev-parse", "--git-path", "index")
    objects = _git(top, "rev-parse", "--git-path", "objects")
    entry = (_git(top, "ls-tree", "HEAD", "--", name) or "").split()
    content = _blobs(top, [f"HEAD:{name}"])[0]
    if index is None or objects is None or len(entry) < 3 or content is None:
        return "git cannot be read", 2
    env = {
        **os.environ,
        "GIT_INDEX_FILE": str(folder / "index"),
        "GIT_OBJECT_DIRECTORY": str(folder / "objects"),
        "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(top / objects.strip()),
    }
    (folder / "objects").mkdir()
    shutil.copyfile(top / index.strip(), folder / "index")
    message = folder / "message"
    message.write_text("A made-up commit, to see whether it is refused\n", encoding="utf-8")

    def run(*args: str, given: bytes = b"") -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            ["git", "-C", str(top), *args], input=given, capture_output=True, check=False, env=env
        )

    run("read-tree", "--reset", "HEAD")
    made = run("hash-object", "-w", "--stdin", given=content + b"\n").stdout.decode().strip()
    run("update-index", "--cacheinfo", f"{entry[0]},{made},{name}")
    done = run("hook", "run", _NAME, "--", message.as_posix())
    return (done.stdout + done.stderr).decode("utf-8", "replace"), done.returncode


# Where the hooks are


def _folder(root: Path) -> Path | None:
    """The folder git takes its hooks from, which a setting can name, or None outside git."""
    said = _git(root, "rev-parse", "--git-path", "hooks") if root.is_dir() else None
    return None if said is None else (root.resolve() / said.strip()).resolve()


def _is_everyones(root: Path) -> bool:
    """Whether that folder is the one of every repository here, from a setting that is no
    repository's own."""
    said = _git(root, "config", "--show-scope", "--get", "core.hooksPath") or ""
    return said.partition("\t")[0] in ("global", "system")


def _top(root: Path) -> Path:
    """The top of the repository that [root] is in."""
    return Path((_git(root, "rev-parse", "--show-toplevel") or "").strip() or root).resolve()


def _switched_off(top: Path, folder: Path) -> str:
    """A hook that runs the check, among the files of the repository, outside the [folder] that git
    looks in: a new clone has the file, and nothing in it switches it on."""
    listed = _git(top, "ls-files", "-z", "--", _NAME, f":(glob)**/{_NAME}") or ""
    found = [
        name
        for name in listed.split("\0")
        if name and (top / name).parent.resolve() != folder and _runs(_text(top / name) or "")
    ]
    return min(found, key=lambda name: (name.count("/"), name), default="")


def _folders_of_others(top: Path) -> list[str]:
    """The folders of hooks among the files of the repository, when git looks in none of them.

    One that is added in git's own folder would be left behind on the day these are switched on.
    """
    listed = _git(top, "ls-files", "-z", "--", *(f":(glob)**/{name}" for name in _HOOKS)) or ""
    found = {posixpath.dirname(name) for name in listed.split("\0") if name}
    return sorted(
        name
        for name in found
        if "hook" in posixpath.basename(name).lower() and not _EXAMPLES.search(name)
    )


def _kept_at(top: Path, path: Path) -> str:
    """The hook at [path] by its path from the [top], when it lies among the repository's files
    and not in git's own folder; otherwise nothing."""
    own = (top / (_git(top, "rev-parse", "--git-common-dir") or ".git").strip()).resolve()
    if not path.is_relative_to(top) or path.is_relative_to(own):
        return ""
    return path.relative_to(top).as_posix()


def _manager(top: Path) -> tuple[_Manager | None, str]:
    """The program that runs the repository's hooks, if one does, and its file that names atlasx."""
    present = None
    for manager in _MANAGERS:
        texts = {name: _text(top / name) for name in manager.files}
        told = next((name for name, text in texts.items() if manager.word in (text or "")), "")
        if told:
            return manager, told
        # husky has a folder of its own, with no file in it for a hook that nobody wrote yet.
        folder = posixpath.dirname(manager.files[0])
        if any(text is not None for text in texts.values()) or (folder and (top / folder).is_dir()):
            present = present or manager
    return present, ""


# What a hook holds


def _runs(text: str) -> bool:
    """Whether the hook that holds [text] runs the check, also through a variable of its own."""
    if _RUNS.search(text):
        return True
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    return "atlasx" in "\n".join(lines) and any("check" in x and "--staged" in x for x in lines)


def _finds(text: str) -> bool:
    """Whether the hook that holds [text] can find atlasx when git runs it as it does here."""
    if _BY_ITSELF.search(text) or shutil.which("atlasx") is not None:
        return True
    there = str(Path.home() / _ALSO_THERE)
    return _ALSO_THERE in text and shutil.which("atlasx", path=there) is not None


def _text(path: Path) -> str | None:
    held = _bytes(path)
    return None if held is None else held.decode("utf-8", "replace")


def _bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None
