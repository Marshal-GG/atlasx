import sys
from pathlib import Path

import pytest

from atlasx import git


@pytest.fixture(scope="session")
def program(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A folder with the command `atlasx`, for a hook to find."""
    home = tmp_path_factory.mktemp("bin")
    run = f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" -m atlasx "$@"\n'
    (home / "atlasx").write_text(run, encoding="utf-8", newline="\n")
    (home / "atlasx").chmod(0o755)
    # What Windows itself takes for a program, where the shell of the hooks takes the one above
    (home / "atlasx.bat").write_text("@exit /b 1\n", encoding="utf-8")
    return home


@pytest.fixture(autouse=True)
def plain_output(monkeypatch):
    """Tests read the plain output, whatever colour settings the shell running them has."""
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)


@pytest.fixture(autouse=True)
def patience(monkeypatch):
    """On a busy machine git can take longer to say where a file went than atlasx waits for it."""
    monkeypatch.setattr(git, "_LONGEST", None)


# A repository the atlas's tests ask questions of: its own tests are not atlasx's.
collect_ignore = ["demo"]
