"""``atlasx hook``: adding the hook, and seeing whether a repository's commits are checked."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from test_pages import PAGE, a_while_ago, commit, git, needs_git, write

from atlasx import hook
from atlasx.cli import main

pytestmark = needs_git

CHECKS = '#!/bin/sh\nexec atlasx check --staged --message "$1"\n'


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository with a page that describes its code, and no hook."""
    monkeypatch.setattr(hook.shutil, "which", lambda name, path=None: f"/bin/{name}")
    git(tmp_path, "init", "-q", "-b", "main")
    commit(tmp_path, {"docs/refunds.md": PAGE, "src/refunds.py": "r = 1\n"})
    return tmp_path


def install(root: Path, text: str, folder: str = ".git/hooks") -> Path:
    write(root, {f"{folder}/commit-msg": text})
    path = root / folder / "commit-msg"
    path.chmod(0o755)
    return path


def test_a_repository_without_the_hook_is_named(root, capsys):
    assert main(["hook", "--check", str(root)]) == 1
    assert f"{root}: off: no commit-msg hook" in capsys.readouterr().out
    assert not (root / ".git/hooks/commit-msg").exists()


def test_the_hook_is_added_and_then_on(root, capsys):
    assert main(["hook", str(root)]) == 0
    assert f"{root}: added .git/hooks/commit-msg; on" in capsys.readouterr().out
    assert main(["hook", "--check", str(root)]) == 0
    assert (root / ".git/hooks/commit-msg").read_text(encoding="utf-8") == hook.SCRIPT


def test_it_goes_where_git_takes_its_hooks_from(root, capsys):
    git(root, "config", "core.hooksPath", "tools/hooks")
    assert main(["hook", str(root)]) == 0
    assert "added tools/hooks/commit-msg" in capsys.readouterr().out
    assert (root / "tools/hooks/commit-msg").is_file()


def test_one_of_their_own_is_left_as_it_is(root, capsys):
    path = install(root, "#!/bin/sh\n# atlasx check --staged would go here\nexit 0\n")
    before = path.read_text(encoding="utf-8")
    assert main(["hook", str(root)]) == 1
    assert "off: its commit-msg hook does not run atlasx check --staged" in capsys.readouterr().out
    assert path.read_text(encoding="utf-8") == before


@pytest.mark.parametrize(
    "text",
    [
        CHECKS,
        '#!/bin/sh\natlasx="../atlasx/bin/atlasx"\nexec "$atlasx" check --root . --staged\n',
        '#!/bin/sh\npython -m atlasx check --staged --new-only --message "$1" || exit 1\n',
    ],
)
def test_a_hook_that_runs_the_check_is_on(root, text):
    install(root, text)
    assert hook.state(root) == hook.State(True, "on")


def test_a_hook_that_cannot_find_atlasx_is_off(root, monkeypatch):
    monkeypatch.setattr(hook.shutil, "which", lambda name, path=None: None)
    install(root, CHECKS)
    assert "cannot find atlasx" in hook.state(root).said
    # One that says where it is, or has it fetched, needs no PATH
    install(root, '#!/bin/sh\nexec ../atlasx/.venv/bin/atlasx check --staged --message "$1"\n')
    assert hook.state(root).on
    install(root, '#!/bin/sh\nexec pipx run atlasx check --staged --message "$1"\n')
    assert hook.state(root).on


def test_a_hook_with_nothing_to_compare_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(hook.shutil, "which", lambda name, path=None: name)
    git(tmp_path, "init", "-q", "-b", "main")
    commit(tmp_path, {"README.md": "# x\n", "a.py": "x = 1\n"})
    install(tmp_path, CHECKS)
    said = hook.state(tmp_path)
    assert not said.on
    assert "no page says yet what code it describes" in said.said


@pytest.mark.skipif(os.name != "posix", reason="Windows has no such permission")
def test_a_hook_that_is_not_executable_is_off(root):
    install(root, CHECKS).chmod(0o644)
    assert "not executable" in hook.state(root).said


def test_folders_can_be_named_as_a_shell_would_fill_them_in(tmp_path, capsys, monkeypatch):
    """PowerShell hands on `~/code/*` as it was typed."""
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    write(tmp_path, {"code/notes.txt": "no folder\n", "code/plain/a.txt": "no repository\n"})
    (tmp_path / "code/shop").mkdir()
    git(tmp_path / "code/shop", "init", "-q")
    assert main(["hook", "--check", "~/code/*", "~/nowhere/*"]) == 1
    said = capsys.readouterr().out.splitlines()
    assert [line.rpartition(": ")[2] for line in said[:3]] == [
        "not a git repository",
        "no commit-msg hook",
        "not a git repository",
    ]
    assert said[1].startswith(str(tmp_path / "code/shop"))
    assert said[-1] == "0 of 3 repositories check their commits"


def test_several_are_counted_and_one_that_is_no_repository_is_named(root, tmp_path_factory, capsys):
    plain = tmp_path_factory.mktemp("plain")
    install(root, CHECKS)
    assert main(["hook", "--check", str(root), str(plain), str(plain / "gone")]) == 1
    said = capsys.readouterr().out
    assert f"{plain}: not a git repository" in said
    assert "1 of 3 repositories check their commits" in said


# Hooks that another program runs.  Each layout below is written by hand as that program writes it,
# so that nothing has to be fetched to test it.

HUSKY = {
    ".husky/_/h": '#!/usr/bin/env sh\ns=$(dirname "$(dirname "$0")")/$(basename "$0")\n'
    '[ ! -f "$s" ] && exit 0\nsh -e "$s" "$@"\nexit $?\n',
    ".husky/_/commit-msg": '#!/usr/bin/env sh\n. "$(dirname "$0")/h"\n',
    ".husky/_/.gitignore": "*\n",
}


def husky(root: Path) -> None:
    write(root, HUSKY)
    for name in HUSKY:
        (root / name).chmod(0o755)
    git(root, "config", "core.hooksPath", ".husky/_")


def test_husky_is_told_in_its_own_file(root, capsys):
    husky(root)
    before = sorted(path.name for path in (root / ".husky/_").iterdir())
    assert main(["hook", str(root)]) == 1
    said = capsys.readouterr().out
    assert "off: husky runs its hooks, and is not told of atlasx" in said
    assert "Put this in .husky/commit-msg, then run npx husky:" in said
    assert f"\n  {hook.LINE}\n" in said
    assert sorted(path.name for path in (root / ".husky/_").iterdir()) == before
    assert not (root / ".husky/commit-msg").exists()
    write(root, {".husky/commit-msg": hook.LINE + "\n"})
    assert hook.state(root).on


def test_husky_in_a_new_clone_has_to_be_installed(root):
    write(root, {".husky/commit-msg": hook.LINE + "\n"})
    said = hook.state(root)
    assert (
        said.said == "off: .husky/commit-msg runs atlasx, but husky's hooks are not installed here"
    )
    assert said.todo.endswith("npx husky")


@pytest.mark.parametrize("name", ["lefthook.yml", ".lefthook.toml", ".config/lefthook.json"])
def test_lefthook_is_told_in_its_own_file(root, name):
    write(root, {name: "pre-commit:\n"})
    said = hook.state(root)
    assert said.said == "off: lefthook runs its hooks, and is not told of atlasx"
    assert not said.missing
    assert f"Put this in {name}, then run lefthook install:" in said.todo
    assert "run: atlasx check --staged --new-only --message {1}" in said.todo
    write(root, {name: "commit-msg: atlasx\n"})
    assert hook.state(root).todo == "Install them, once in each clone: lefthook install"
    install(root, '#!/bin/sh\ncall_lefthook run "commit-msg" "$@"\n')
    assert hook.state(root).on


def test_pre_commit_has_to_be_installed_for_messages_too(root):
    write(root, {".pre-commit-config.yaml": "repos:\n- hooks:\n  - id: atlasx\n"})
    assert "- id: atlasx-commit" in hook.state(root).todo
    write(root, {".pre-commit-config.yaml": "repos:\n- hooks:\n  - id: atlasx-commit\n"})
    said = hook.state(root)
    assert "but pre-commit's hooks are not installed here" in said.said
    assert said.todo.endswith("pre-commit install --hook-type commit-msg")
    install(root, "#!/bin/sh\n# File generated by pre-commit: https://pre-commit.com\nexec x\n")
    assert hook.state(root).on


# Where git takes its hooks from


@pytest.fixture
def shared(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The one folder that the person's own settings have every repository take its hooks from."""
    shared = tmp_path_factory.mktemp("everyones")
    mine = tmp_path_factory.mktemp("home") / "gitconfig"
    mine.write_text(f'[core]\n\thooksPath = "{shared.as_posix()}"\n', encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(mine))
    return shared


def test_one_folder_for_every_repository_is_not_written_to(root, shared, capsys):
    assert main(["hook", str(root)]) == 1
    said = capsys.readouterr().out
    assert f"have every repository take its hooks from {shared.as_posix()}" in said
    assert f"\n  #!/bin/sh\n  [ ! -f atlasx.toml ] || {hook.LINE} || exit 1\n" in said
    assert not list(shared.iterdir())
    # A setting of the repository's own comes before it
    git(root, "config", "core.hooksPath", "tools/hooks")
    assert main(["hook", str(root)]) == 0


def test_a_new_clone_is_told_how_to_switch_its_hooks_on(root, tmp_path_factory, capsys):
    commit(root, {"tools/hooks/commit-msg": CHECKS, "other/commit-msg": "#!/bin/sh\nexit 0\n"})
    git(root, "update-index", "--chmod=+x", "tools/hooks/commit-msg")
    git(root, "commit", "-q", "-m", "Executable")
    clone = tmp_path_factory.mktemp("clone") / "shop"
    subprocess.run(["git", "clone", "-q", str(root), str(clone)], check=True, capture_output=True)
    assert main(["hook", str(clone)]) == 1
    said = capsys.readouterr().out
    assert "off: tools/hooks/commit-msg runs the check, but git does not take its hooks" in said
    assert "\n  git config core.hooksPath tools/hooks\n" in said
    assert not (clone / ".git/hooks/commit-msg").exists()
    git(clone, "config", "core.hooksPath", "tools/hooks")
    assert hook.state(clone) == hook.State(True, "on")


def test_a_clone_whose_other_hooks_are_not_switched_on_is_told_so_first(root, capsys):
    """One in git's own folder would do nothing any more from the day those are switched on."""
    write(root, {"tests/hooks/pre-commit": "#!/bin/sh\n", "tools/pre-commit": "words\n"})
    commit(root)
    assert hook.state(root).missing
    commit(root, {"tools/git-hooks/pre-push": "#!/bin/sh\nexit 0\n"})
    assert main(["hook", str(root)]) == 1
    said = capsys.readouterr().out
    assert "off: the repository keeps hooks in tools/git-hooks, and git does not look there" in said
    assert "\n  git config core.hooksPath tools/git-hooks\n" in said
    assert not (root / ".git/hooks/commit-msg").exists()
    # Which of two is in use, only the people who work there know
    commit(root, {".githooks/commit-msg": "#!/bin/sh\nexec npx commitlint --edit\n"})
    said = hook.state(root)
    assert "keeps hooks in .githooks and in tools/git-hooks" in said.said
    assert said.todo.splitlines() == [
        "Switch on those in use, once in each clone, and then run atlasx hook again:",
        "git config core.hooksPath .githooks",
        "git config core.hooksPath tools/git-hooks",
    ]
    git(root, "config", "core.hooksPath", "tools/git-hooks")
    assert main(["hook", str(root)]) == 0
    assert "added tools/git-hooks/commit-msg; on" in capsys.readouterr().out


def test_a_folder_of_the_repository_gets_a_hook_that_checks_it_alone(root, capsys):
    page = PAGE.replace("src/refunds.py", "src/till.py")
    commit(root, {"packages/till/docs/till.md": page, "packages/till/src/till.py": "t = 1\n"})
    assert main(["hook", str(root / "packages/till")]) == 0
    assert "added .git/hooks/commit-msg; on" in capsys.readouterr().out
    text = (root / ".git/hooks/commit-msg").read_text(encoding="utf-8")
    assert 'atlasx check --root "packages/till" --staged' in text


def test_a_hook_among_the_repositorys_files_is_to_be_committed(root, capsys):
    git(root, "config", "core.hooksPath", "tools/hooks")
    assert main(["hook", str(root)]) == 0
    said = capsys.readouterr().out
    assert "\n  It is a file of the repository, to be committed: git add --chmod=+x tools/" in said
    assert "line in .gitattributes:\n  tools/hooks/* text eol=lf\n" in said
    (root / "tools/hooks/commit-msg").unlink()
    write(root, {".gitattributes": "tools/hooks/* text eol=lf\n"})
    assert main(["hook", str(root)]) == 0
    said = capsys.readouterr().out
    assert "to be committed" in said
    assert ".gitattributes" not in said


# What a hook holds


def test_a_hook_that_others_would_skip_is_named(root):
    git(root, "config", "core.hooksPath", "tools/hooks")
    git(root, "config", "core.fileMode", "false")
    install(root, CHECKS, "tools/hooks")
    git(root, "add", "tools/hooks/commit-msg")
    git(root, "update-index", "--chmod=-x", "tools/hooks/commit-msg")
    said = hook.state(root)
    assert said.on
    assert "git skips it on macOS and Linux" in said.said
    assert said.todo == "git update-index --chmod=+x tools/hooks/commit-msg"
    git(root, "update-index", "--chmod=+x", "tools/hooks/commit-msg")
    assert hook.state(root) == hook.State(True, "on")


def test_a_hook_with_windows_line_endings_is_named(root):
    """git's own shell on Windows reads one, and no other shell does."""
    git(root, "config", "core.hooksPath", "tools/hooks")
    git(root, "config", "core.autocrlf", "false")
    path = install(root, CHECKS, "tools/hooks")
    path.write_bytes(CHECKS.replace("\n", "\r\n").encode())
    git(root, "add", "tools/hooks/commit-msg")
    git(root, "update-index", "--chmod=+x", "tools/hooks/commit-msg")
    said = hook.state(root)
    assert "Windows line endings" in said.said
    assert said.on == (os.name != "posix")
    assert said.todo.endswith("\ntools/hooks/* text eol=lf")
    # Only the one that others get has them: it runs here all the same.
    path.write_bytes(CHECKS.encode())
    said = hook.state(root)
    assert said.on
    assert "on here, but its hook has Windows line endings" in said.said


def test_a_hook_of_their_own_is_given_the_line_to_add(root):
    path = install(root, '#!/bin/sh\nexec npx commitlint --edit "$1"\n')
    todo = hook.state(root).todo
    assert "before any line that starts with exec" in todo
    line = todo.splitlines()[-1]
    assert line == f"{hook.LINE} || exit 1"
    install(root, path.read_text(encoding="utf-8").replace("exec", f"{line}\nexec"))
    assert hook.state(root).on


def test_settings_that_cannot_be_read_stop_every_commit(root, capsys):
    install(root, CHECKS)
    write(root, {"atlasx.toml": "pages = 3\n"})
    assert main(["hook", "--check", str(root)]) == 1
    assert "off: its settings cannot be used" in capsys.readouterr().out


# The hook as git runs it


@pytest.fixture
def real(tmp_path: Path, program: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The same repository, in a folder whose shell finds the real atlasx."""
    if shutil.which("sh") is None:
        pytest.skip("needs a shell, as git's hooks do")
    monkeypatch.setenv("PATH", f"{program}{os.pathsep}{os.environ['PATH']}")
    git(tmp_path, "init", "-q", "-b", "main")
    commit(tmp_path, {"docs/refunds.md": PAGE, "src/refunds.py": "r = 1\n"})
    a_while_ago(tmp_path)
    return tmp_path


def refused(root: Path, *args: str) -> str:
    """What is said when a commit of the changed code is refused, or nothing when it is made."""
    write(root, {"src/refunds.py": "r = 2\n"})
    git(root, "add", "src/refunds.py")
    try:
        git(root, "commit", "-q", "-m", "Change it", *args)
    except subprocess.CalledProcessError as error:
        return error.stdout + error.stderr
    return ""


LATE = "src/refunds.py changed, and this page did not"


def test_the_hook_refuses_and_lets_through(real):
    """Code without its page is refused, and goes in with a reason."""
    install(real, hook.SCRIPT)
    assert LATE in refused(real)
    assert not refused(real, "-m", "Docs: none, only a number changed")


def test_the_line_for_one_folder_of_all_checks_only_those_set_up(real, shared):
    lines = hook.state(real).todo.splitlines()[1:]
    write(shared, {"commit-msg": "\n".join(lines) + "\n"})
    (shared / "commit-msg").chmod(0o755)
    assert not refused(real)
    git(real, "reset", "-q", "--hard", "HEAD~1")
    write(real, {"atlasx.toml": "new-only = true\n"})
    assert LATE in refused(real)
    assert hook.state(real).on


def test_husky_runs_what_it_is_told(real):
    husky(real)
    write(real, {".husky/commit-msg": hook.LINE + "\n"})
    assert LATE in refused(real)
    assert not refused(real, "-m", "Docs: none, only a number changed")


def test_a_hook_that_finds_no_atlasx_says_how_to_install_it(real, tmp_path_factory, monkeypatch):
    """And one in the folder of pipx is found, though the PATH does not name it."""
    install(real, hook.SCRIPT)
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    paths = os.environ["PATH"].split(os.pathsep)
    kept = [path for path in paths if shutil.which("atlasx", path=path) is None]
    there = home / ".local/bin"
    shutil.copytree(paths[0], there)
    monkeypatch.setenv("PATH", os.pathsep.join(kept))
    assert LATE in refused(real)
    shutil.rmtree(there)
    said = refused(real)
    assert "atlasx was not found, so nothing compared the docs with the code." in said
    assert "pipx install atlasx" in said


def everything(root: Path) -> dict[str, bytes]:
    return {path.as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_trying_it_refuses_a_made_up_commit_and_leaves_nothing(real, capsys):
    install(real, hook.SCRIPT)
    write(real, {"src/refunds.py": "r = 3\n", "docs/refunds.md": PAGE + "\nMore.\n"})
    git(real, "add", "-A")
    before = everything(real)
    assert main(["hook", "--try", str(real)]) == 0
    assert "on: a commit that changed src/refunds.py without docs/refunds.md was refused" in (
        capsys.readouterr().out
    )
    assert everything(real) == before


def test_a_page_that_is_not_committed_yet_cannot_be_tried(real, capsys):
    git(real, "mv", "docs/refunds.md", "docs/plain.md")
    write(real, {"docs/plain.md": "# Refunds\n"})
    commit(real)
    write(real, {"docs/plain.md": PAGE})
    install(real, hook.SCRIPT)
    assert main(["hook", "--try", str(real)]) == 1
    said = capsys.readouterr().out
    assert "no page that is committed says what code it describes" in said
    assert "\n  Commit the pages, and then run atlasx hook --try again\n" in said


@pytest.mark.parametrize(
    ("text", "why"),
    [
        (f'#!/bin/sh\nexec test -f "$1"\n{hook.LINE}\n', "let through"),
        (f"#!/bin/sh\n{hook.LINE}\necho done\n", "let through"),
        (f"#!/bin/sh\necho no; exit 1\n{hook.LINE}\n", "stopped, but not for that"),
    ],
)
def test_trying_it_finds_a_hook_that_only_looks_right(real, text, why, capsys):
    install(real, text)
    assert hook.state(real).on
    assert main(["hook", "--try", str(real)]) == 1
    said = f"off: a commit that changed src/refunds.py without docs/refunds.md was {why}"
    assert said in capsys.readouterr().out


def test_nothing_is_tried_where_there_is_no_hook(real, capsys):
    assert main(["hook", "--try", str(real)]) == 1
    assert "off: no commit-msg hook" in capsys.readouterr().out
    assert not (real / ".git/hooks/commit-msg").exists()
