"""Read many files with several processes at once, so that a first index does not take minutes.

Reading a file of code is work for the processor, and one Python process does it on one core.  So
a large repository is shared out: other processes of the same Python read the files, a few at a
time each, and hand back what this one would have read.  A small repository is read here, as
starting the others takes longer than reading it.

What comes out is the same with one process and with many: each entry comes from its file alone,
the entries are put back in the order that was asked for, and whatever another process could not
hand back is read here.
"""

from __future__ import annotations

import contextlib
import os
import pickle
import subprocess
import sys
from collections import deque
from collections.abc import Callable
from pathlib import Path
from threading import Thread

Wanted = tuple[str, str]
"""A part of the index, and the file whose entry belongs there."""
Read = Callable[[Path, str, str], "dict | None"]
"""What reads one file under a root: its entry, or None when it is not there."""

FOR_EACH = 1_000_000
"""How many bytes are worth another process: it takes a moment to start, and more on Windows."""
MOST = 16
"""However many cores there are: this process takes in what all the others read."""
_PIECE = 200_000
"""The bytes that a process is given at once, so that none waits long for the last to end."""
_FILES = 50

_START = (
    "import sys; sys.path.append(sys.argv[1]); from atlasx import atlas, workers; "
    "workers.serve(atlas.read_one)"
)


def read_all(root: Path, wanted: list[Wanted], read: Read) -> list[dict | None]:
    """What [read] gives for each of [wanted] under [root], in the same order."""
    if not wanted:
        return []
    sizes = [_size(root / name) for _, name in wanted]
    count = _processes(sum(sizes))
    found = _by_others(root, wanted, sizes, count) if count > 1 else {}
    rest = [at for at in range(len(wanted)) if at not in found]
    found.update(zip(rest, _read_here(root, [wanted[at] for at in rest], read), strict=True))
    return [found[at] for at in range(len(wanted))]


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _processes(size: int) -> int:
    """How many processes to read [size] bytes with: other ones only when it is two or more."""
    if not sys.executable or getattr(sys, "frozen", False):
        # In a program made with atlasx inside, sys.executable is that program, and no Python.
        return 1
    try:
        cores = len(os.sched_getaffinity(0))
    except AttributeError:
        # Not on Windows or macOS.
        cores = os.cpu_count() or 1
    return min(cores, size // FOR_EACH, MOST)


def _read_here(root: Path, wanted: list[Wanted], read: Read) -> list[dict | None]:
    """What [read] gives for each of [wanted], read by this process.

    In a thread of its own, in which every process is as deep in calls as any other: a file nested
    so deeply that only some could read it is read by all of them, or by none.
    """
    entries: list[dict | None] = []
    failed: list[BaseException] = []

    def work() -> None:
        try:
            for section, name in wanted:
                entries.append(read(root, section, name))
        except BaseException as error:
            failed.append(error)

    if wanted:
        thread = Thread(target=work, daemon=True)
        thread.start()
        _wait_for([thread])
    if failed:
        raise failed[0]
    return entries


def _wait_for(threads: list[Thread]) -> None:
    """Wait until all of [threads] have ended, in a way that Ctrl+C is heard on Windows too."""
    for thread in threads:
        while thread.is_alive():
            thread.join(0.2)


def _by_others(
    root: Path, wanted: list[Wanted], sizes: list[int], count: int
) -> dict[int, dict | None]:
    """The entries that [count] other processes read, each by its place in [wanted]."""
    pieces = deque(_pieces(sizes))
    found: dict[int, dict | None] = {}

    def feed(process: subprocess.Popen) -> None:
        """Give [process] one piece after the other, until none is left or it has ended."""
        with contextlib.suppress(OSError, EOFError, ValueError, pickle.UnpicklingError):
            _send(process.stdin, (root, sys.getrecursionlimit()))
            while pieces:
                try:
                    piece = pieces.popleft()
                except IndexError:
                    return
                _send(process.stdin, [wanted[at] for at in piece])
                entries = pickle.load(process.stdout)
                # What it did not find is looked for once more here.
                found.update(
                    (at, entry)
                    for at, entry in zip(piece, entries, strict=True)
                    if entry is not None
                )

    processes: list[subprocess.Popen] = []
    threads: list[Thread] = []
    try:
        while pieces and len(processes) < count:
            # Each has work while the next one starts, and none starts when no work is left.
            try:
                processes.append(_start())
            except OSError:
                break
            threads.append(Thread(target=feed, args=(processes[-1],), daemon=True))
            threads[-1].start()
        _wait_for(threads)
    finally:
        for process in processes:
            process.kill()
        _wait_for(threads)
        for process in processes:
            for pipe in (process.stdin, process.stdout):
                with contextlib.suppress(OSError):
                    pipe.close()
            process.wait()
    return found


def _pieces(sizes: list[int]) -> list[list[int]]:
    """The places of the files, in pieces of about as many bytes, the largest files first."""
    pieces: list[list[int]] = []
    held = _PIECE
    for at in sorted(range(len(sizes)), key=lambda at: (-sizes[at], at)):
        if held >= _PIECE or len(pieces[-1]) >= _FILES:
            pieces.append([])
            held = 0
        pieces[-1].append(at)
        held += sizes[at]
    return pieces


def _start() -> subprocess.Popen:
    """Another process of this Python, which reads what it is sent.

    It takes its modules from Python itself and atlasx, and never from the folder it starts in: a
    repository may well hold a ``json.py``.
    """
    command = [sys.executable, "-I", "-S", "-X", f"utf8={sys.flags.utf8_mode}"]
    command += ["-B"] if sys.dont_write_bytecode else []
    return subprocess.Popen(
        [*command, "-c", _START, str(Path(__file__).resolve().parent.parent)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        # A program without a window of its own, as an editor may start, opens none for these.
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _send(pipe, value: object) -> None:
    pickle.dump(value, pipe, pickle.HIGHEST_PROTOCOL)
    pipe.flush()


def serve(read: Read) -> None:
    """Read what the process that started this one asks for, until it asks no more."""
    asked, answers = sys.stdin.buffer, sys.stdout.buffer
    # Nothing but the answers may be written there.
    sys.stdout = sys.stderr
    root, limit = pickle.load(asked)
    sys.setrecursionlimit(limit)
    while True:
        try:
            wanted = pickle.load(asked)
        except EOFError:
            return
        _send(answers, _read_here(root, wanted, read))
