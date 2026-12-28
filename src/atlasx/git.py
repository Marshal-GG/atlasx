"""What git says of a repository.  Each question is one run of the ``git`` command."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path


class RevisionError(Exception):
    """The revision given to compare with cannot be used."""


# What ``git rev-parse --local-env-vars`` lists.
_OF_ONE_REPOSITORY = frozenset(
    {"GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_CONFIG", "GIT_CONFIG_COUNT"}
    | {"GIT_CONFIG_PARAMETERS", "GIT_DIR", "GIT_GRAFT_FILE", "GIT_IMPLICIT_WORK_TREE"}
    | {"GIT_INDEX_FILE", "GIT_NO_REPLACE_OBJECTS", "GIT_OBJECT_DIRECTORY", "GIT_PREFIX"}
    | {"GIT_REPLACE_REF_BASE", "GIT_SHALLOW_FILE", "GIT_WORK_TREE"}
)


def elsewhere() -> dict[str, str]:
    """The environment to ask git of another repository with.

    git tells its hooks where the repository and its index are, in variables that every git command
    started from them follows, wherever it is run.
    """
    return {name: value for name, value in os.environ.items() if name not in _OF_ONE_REPOSITORY}


def _git(root: Path, *args: str) -> str | None:
    """What ``git`` prints for [args] in [root], or None when it fails."""
    output = _git_bytes(root, *args)
    return None if output is None else output.decode("utf-8", "replace")


def _git_bytes(root: Path, *args: str) -> bytes | None:
    try:
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=False)
    except OSError:
        return None
    return done.stdout if done.returncode == 0 else None


def _git_said(root: Path, *args: str, given: str = "") -> str:
    """What ``git`` prints for [args], with [given] on its standard input.

    Raises RevisionError when it fails: a comparison that was not made must never pass for one
    that found nothing.
    """
    try:
        done = subprocess.run(
            ["git", "-C", str(root), *args],
            input=given.encode("utf-8"),
            capture_output=True,
            check=False,
        )
    except OSError as error:
        raise RevisionError(f"git cannot be run: {error}") from error
    if done.returncode != 0:
        why = done.stderr.decode("utf-8", "replace").strip().splitlines() or ["it did not say why"]
        raise RevisionError(f"git {args[0]} failed: {why[0]}")
    return done.stdout.decode("utf-8", "replace")


def _blobs(root: Path, objects: list[str], kind: bytes = b"blob") -> list[bytes | None]:
    """The content of each of [objects], such as ``<commit>:<path>``, from one git process.

    It is None for one that is not there, or that is not of this [kind].
    """
    try:
        done = subprocess.run(
            ["git", "-C", str(root), "cat-file", "--batch"],
            input="".join(name + "\n" for name in objects).encode("utf-8"),
            capture_output=True,
            check=False,
        )
    except OSError:
        return [None] * len(objects)
    if done.returncode != 0:
        return [None] * len(objects)
    output, at = done.stdout, 0
    blobs: list[bytes | None] = []
    for _ in objects:
        end = output.find(b"\n", at)
        if end < 0:
            blobs.append(None)
            continue
        header = output[at:end].split()
        at = end + 1
        if len(header) == 3 and header[1] == kind:
            size = int(header[2])
            blobs.append(output[at : at + size])
            at += size + 1
        elif len(header) == 3:
            # A folder or a submodule where a file was: no names to read, skip its content.
            at += int(header[2]) + 1
            blobs.append(None)
        else:
            blobs.append(None)
    return blobs


def _changed(root: Path, *compared: str) -> dict[str, str]:
    """The files that ``git diff`` with [compared] lists, each with its letter: A, D, M or T."""
    listed = _git_said(
        root, "diff", "--name-status", "--no-renames", "--relative", "-z", *compared, "--"
    )
    parts = listed.split("\0")
    return {name: letter[:1] for letter, name in zip(parts[::2], parts[1::2], strict=False)}


# The commit being made

_RIGHT_NOW = 2
"""How many seconds ago the commit being made can have been begun, when nobody was asked."""


def parents(root: Path) -> list[str]:
    """The commits that the one being made comes after: the last one, and those it merges."""
    place = _git(root, "rev-parse", "--git-path", "MERGE_HEAD")
    try:
        merged = (root / place.strip()).read_text(encoding="utf-8").split() if place else []
    except OSError:
        merged = []
    return ["HEAD", *merged]


def amends(root: Path) -> bool:
    """Whether the commit being made takes the place of the last one, as with ``--amend``.

    git does not say so.  It does give its hooks the commit's author and time, and an amended
    commit keeps those it had.
    """
    name, email, date = (
        os.environ.get(f"GIT_AUTHOR_{what}", "") for what in ("NAME", "EMAIL", "DATE")
    )
    last = (_git(root, "cat-file", "commit", "HEAD") or "").partition("\n\n")[0].splitlines()
    if not date or f"author {name} <{email}> {date.removeprefix('@')}" not in last:
        return False
    # A new commit begun in the very second in which the last one was begun and finished has the
    # same author and time too.  That one is being made right now.
    begun, finished = (
        next(int(line.split()[-2]) for line in last if line.startswith(f"{role} "))
        for role in ("author", "committer")
    )
    return finished != begun or time.time() - begun >= _RIGHT_NOW
