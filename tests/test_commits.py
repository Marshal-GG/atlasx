"""Every way git makes a commit, through the hook as git runs it.

A hook that refuses a good commit gets switched off, and one that lets a bad one through is worse
than none.  What is staged, what is on the disk and what the last commit holds can be three
different things, and the commit before is not always what this one is compared with.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from test_pages import PAGE, a_while_ago, commit, git, needs_git, write

from atlasx import hook
from atlasx.git import amends, elsewhere

pytestmark = [
    needs_git,
    pytest.mark.skipif(shutil.which("sh") is None, reason="needs a shell, as git's hooks do"),
]

MORE = PAGE + "\nAnd how it is sent.\n"
WHO = ("-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false")


@pytest.fixture
def root(tmp_path: Path, program: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository whose page and code are in step, and whose commits are checked."""
    monkeypatch.setenv("PATH", f"{program}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("GIT_EDITOR", "true")
    root = tmp_path / "shop"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    commit(root, {"docs/refunds.md": PAGE, "src/refunds.py": "r = 1\n", "docs/kept.md": "# K\n"})
    a_while_ago(root)
    install(root)
    return root


def install(root: Path) -> None:
    write(root, {".git/hooks/commit-msg": hook.SCRIPT})
    (root / ".git/hooks/commit-msg").chmod(0o755)


def runs(root: Path, *args: str) -> str:
    """What is said when ``git`` does [args], or nothing when it does them without a complaint."""
    done = subprocess.run(
        ["git", "-C", str(root), *WHO, *args], capture_output=True, text=True, check=False
    )
    return "" if done.returncode == 0 else done.stdout + done.stderr


def unchecked(root: Path, files: dict[str, str], message: str = "x") -> str:
    """A commit of a while ago that nothing checked, as one from before the hook."""
    write(root, files)
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "--date", "2026-12-01T10:00Z", "-m", message)
    return git(root, "rev-parse", "HEAD")


LATE = "src/refunds.py changed, and this page did not"
OWED = {"src/pay.py": "def owed():\n    return 1\n", "docs/pay.md": "Call `owed()`.\n"}


# What is staged is what is checked


def test_a_page_mended_on_the_disk_and_not_staged_is_not_in_the_commit(root):
    unchecked(root, {"docs/other.md": "Read `docs/kept.md`.\n"})
    git(root, "rm", "-q", "docs/kept.md")
    write(root, {"docs/other.md": "Nothing to read.\n"})
    said = runs(root, "commit", "-m", "Remove it")
    assert "docs/other.md:1: docs/kept.md does not exist" in said
    git(root, "add", "docs/other.md")
    assert not runs(root, "commit", "-m", "Remove it")


def test_what_someone_else_is_writing_does_not_stop_a_commit(root):
    unchecked(root, {"docs/other.md": "# Other\n"})
    write(root, {"docs/other.md": "See `docs/not-yet.md`.\n", "docs/refunds.md": MORE})
    git(root, "rm", "-q", "docs/kept.md")
    git(root, "add", "docs/refunds.md")
    assert not runs(root, "commit", "-m", "Mine only")


def test_a_file_that_was_not_added_is_not_in_the_commit(root):
    write(root, {"docs/refunds.md": MORE + "\nSee `src/sent.py`.\n", "src/sent.py": "s = 1\n"})
    git(root, "add", "docs/refunds.md")
    assert "src/sent.py is not in this commit" in runs(root, "commit", "-m", "Send")
    git(root, "add", "src/sent.py")
    assert not runs(root, "commit", "-m", "Send")


def test_a_file_that_was_never_added_is_an_old_fault_where_it_was_named_before(root):
    """The page has named it since long ago, and only this disk ever had it."""
    unchecked(root, {"docs/refunds.md": PAGE + "\nSee `src/sent.py`.\n"})
    write(root, {"docs/refunds.md": MORE + "\nSee `src/sent.py`.\n", "src/sent.py": "s = 1\n"})
    git(root, "add", "docs/refunds.md")
    assert not runs(root, "commit", "-m", "More words")


def test_a_file_that_git_ignores_may_be_named(root):
    """It is made by a build, and no commit ever has it."""
    unchecked(root, {".gitignore": "dist/\n"})
    write(
        root, {"docs/refunds.md": MORE + "\nIt makes `src/dist/all.js`.\n", "src/dist/all.js": "1"}
    )
    git(root, "add", "-A")
    assert not runs(root, "commit", "-m", "Say what it makes")


def test_a_name_mended_on_the_disk_and_not_staged_is_not_in_the_commit(root):
    unchecked(root, OWED)
    write(root, {"src/pay.py": "def due():\n    return 1\n", "docs/pay.md": "Call `due()`.\n"})
    git(root, "add", "src/pay.py")
    assert "docs/pay.md:1: owed is no longer defined" in runs(root, "commit", "-m", "Rename")
    git(root, "add", "docs/pay.md")
    assert not runs(root, "commit", "-m", "Rename")


def test_a_name_that_only_the_disk_has_lost_does_not_stop_a_commit(root):
    unchecked(root, OWED)
    write(root, {"src/pay.py": "def due():\n    return 1\n", "docs/refunds.md": MORE})
    git(root, "add", "docs/refunds.md")
    assert not runs(root, "commit", "-m", "Mine only")


def test_a_name_that_only_the_disk_still_has_is_gone_from_the_commit(root):
    unchecked(root, OWED)
    write(root, {"src/pay.py": "def due():\n    return 1\n"})
    git(root, "add", "src/pay.py")
    write(root, {"src/pay.py": OWED["src/pay.py"]})
    assert "docs/pay.md:1: owed is no longer defined" in runs(root, "commit", "-m", "Rename")


def test_a_part_of_what_changed_can_be_committed_by_its_path(root):
    write(root, {"src/refunds.py": "r = 2\n", "docs/refunds.md": MORE, "docs/kept.md": "# Kept\n"})
    git(root, "add", "-A")
    assert LATE in runs(root, "commit", "-m", "x", "--", "src/refunds.py")
    assert not runs(root, "commit", "-m", "x", "--", "src/refunds.py", "docs/refunds.md")
    assert git(root, "status", "--short") == "M  docs/kept.md"


def test_all_that_changed_can_be_committed_at_once(root):
    write(root, {"src/refunds.py": "r = 2\n"})
    assert LATE in runs(root, "commit", "-a", "-m", "x")
    write(root, {"docs/refunds.md": MORE})
    assert not runs(root, "commit", "-a", "-m", "x")


# A commit that is made again


def test_an_amended_commit_keeps_the_page_it_had(root):
    unchecked(root, {"src/refunds.py": "r = 2\n", "docs/refunds.md": MORE}, "Refunds are sent")
    write(root, {"src/refunds.py": "r = 3\n"})
    git(root, "add", "-A")
    assert not runs(root, "commit", "--amend", "--no-edit")


def test_an_amended_commit_without_a_page_is_refused(root):
    unchecked(root, {"docs/kept.md": "# Kept\n"}, "Keep it")
    write(root, {"src/refunds.py": "r = 3\n"})
    git(root, "add", "-A")
    assert LATE in runs(root, "commit", "--amend", "--no-edit")


def test_a_commit_right_after_another_is_no_amended_one(root, monkeypatch):
    """Both have the same author and may have the same second: only one of them was made then."""
    made = 1_796_000_000
    for name, value in {"NAME": "t", "EMAIL": "t@example.com", "DATE": f"@{made} +0000"}.items():
        monkeypatch.setenv(f"GIT_AUTHOR_{name}", value)
    monkeypatch.setenv("GIT_COMMITTER_DATE", f"@{made} +0000")
    git(root, "commit", "-q", "--no-verify", "--allow-empty", "-m", "In a second")
    for later, amended in {0.5: False, 1.5: False, 2: True, 60: True}.items():
        monkeypatch.setattr("atlasx.git.time.time", lambda later=later: made + later)
        assert amends(root) == amended
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Someone else")
    assert not amends(root)
    # One that took a while to make was over before another could begin in the same second
    monkeypatch.setenv("GIT_AUTHOR_NAME", "t")
    monkeypatch.setenv("GIT_COMMITTER_DATE", f"@{made + 1} +0000")
    git(root, "commit", "-q", "--no-verify", "--allow-empty", "-m", "In two")
    monkeypatch.setattr("atlasx.git.time.time", lambda: made + 1)
    assert amends(root)


def test_the_first_commit_there_is_can_be_made_again(root):
    write(root, {"src/refunds.py": "r = 3\n"})
    git(root, "add", "-A")
    assert not runs(root, "commit", "--amend", "--no-edit")


def test_the_message_alone_can_be_changed(root):
    unchecked(root, {"docs/kept.md": "# Kept\n"}, "Keep it")
    assert not runs(root, "commit", "--amend", "-m", "Keep it all")


def test_a_fixup_belongs_to_the_commit_it_names(root):
    unchecked(root, {"src/refunds.py": "r = 2\n", "docs/refunds.md": MORE}, "Refunds are sent")
    unchecked(root, {"docs/kept.md": "# Kept\n"}, "Keep it")
    write(root, {"src/refunds.py": "r = 3\n"})
    git(root, "add", "-A")
    assert LATE in runs(root, "commit", "--fixup", "HEAD")
    assert not runs(root, "commit", "--fixup", "HEAD~1")


def test_a_fixup_needs_no_more_than_the_commit_it_names(root):
    unchecked(root, {"src/refunds.py": "r = 2\n"}, "Two\n\nDocs: none, only a number changed")
    write(root, {"src/refunds.py": "r = 3\n"})
    assert not runs(root, "commit", "-a", "--fixup", "HEAD")


# Two lines of commits that meet


@pytest.fixture
def two(root: Path) -> Path:
    """Two branches, `old` with its own work, and `main` with a fault that nobody stopped."""
    git(root, "branch", "old")
    unchecked(root, {"docs/faults.md": "See `docs/gone.md`.\n", "docs/kept.md": "# Main's\n"})
    git(root, "checkout", "-q", "old")
    unchecked(root, {"docs/ours.md": "# Ours\n"})
    return root


def test_a_merge_answers_only_for_what_no_side_had(two):
    assert not runs(two, "merge", "-q", "-m", "Join", "main")
    assert len(git(two, "log", "-1", "--format=%P").split()) == 2


def test_a_merge_brings_no_fault_of_our_own_either(two):
    git(two, "checkout", "-q", "main")
    assert not runs(two, "merge", "-q", "-m", "Join", "old")


def test_what_only_the_merge_breaks_is_reported(two):
    git(two, "checkout", "-q", "main")
    git(two, "rm", "-q", "docs/kept.md")
    git(two, "commit", "-q", "--no-verify", "-m", "Remove it")
    git(two, "checkout", "-q", "old")
    unchecked(two, {"docs/ours.md": "Read `docs/refunds.md` and `docs/kept.md`.\n"})
    said = runs(two, "merge", "-q", "-m", "Join", "main")
    assert "docs/ours.md:1: docs/kept.md does not exist" in said
    assert "docs/gone.md" not in said


def test_a_name_that_was_stale_on_one_side_is_not_the_merges_fault(two):
    git(two, "checkout", "-q", "main")
    unchecked(two, {"src/pay.py": "def owed():\n    return 1\n", "docs/pay.md": "# Pay\n"})
    git(two, "checkout", "-q", "old")
    git(two, "merge", "-q", "--no-verify", "-m", "Join", "main")
    git(two, "checkout", "-q", "main")
    unchecked(two, {"src/pay.py": "def due():\n    return 1\n", "docs/pay.md": "Call `owed()`.\n"})
    git(two, "checkout", "-q", "old")
    unchecked(two, {"docs/ours.md": "# Ours, still\n"})
    assert not runs(two, "merge", "-q", "-m", "Join", "main")


@pytest.mark.parametrize("onto", ["old", "main"])
def test_a_name_that_one_side_lost_and_the_other_wrote_of_is_reported(two, onto):
    """Whichever of the two is merged into the other."""
    other = "main" if onto == "old" else "old"
    git(two, "checkout", "-q", "main")
    unchecked(two, {"src/pay.py": "def owed():\n    return 1\n"})
    git(two, "checkout", "-q", "old")
    git(two, "merge", "-q", "--no-verify", "-m", "Join", "main")
    git(two, "checkout", "-q", "main")
    unchecked(two, {"src/pay.py": "def due():\n    return 1\n"})
    git(two, "checkout", "-q", "old")
    unchecked(two, {"docs/ours.md": "Call `owed()`.\n"})
    git(two, "checkout", "-q", onto)
    said = runs(two, "merge", "-q", "-m", "Join", other)
    assert "docs/ours.md:1: owed is no longer defined" in said


def test_a_merge_with_a_conflict_is_the_same(two):
    unchecked(two, {"docs/kept.md": "# Old's\n"})
    assert "CONFLICT" in runs(two, "merge", "-q", "-m", "Join", "main")
    write(two, {"docs/kept.md": "# Both\n"})
    git(two, "add", "-A")
    assert not runs(two, "commit", "--no-edit")


def test_code_that_came_without_a_page_is_not_the_merges_fault(two):
    write(two, {"atlasx.toml": "pages = true\n"})
    unchecked(two, {})
    git(two, "checkout", "-q", "main")
    unchecked(two, {"src/more.py": "m = 1\n"})
    git(two, "checkout", "-q", "old")
    assert not runs(two, "merge", "-q", "-m", "Join", "main")


def test_a_squashed_branch_is_one_commit(root):
    git(root, "checkout", "-q", "-b", "more")
    unchecked(root, {"src/refunds.py": "r = 5\n"}, "Five")
    git(root, "checkout", "-q", "main")
    git(root, "merge", "-q", "--squash", "more")
    assert LATE in runs(root, "commit", "--no-edit")
    git(root, "reset", "-q", "--hard")
    git(root, "checkout", "-q", "more")
    git(root, "commit", "-q", "--no-verify", "--amend", "-m", "Five\n\nDocs: none, a number only")
    git(root, "checkout", "-q", "main")
    git(root, "merge", "-q", "--squash", "more")
    # Its message holds the messages of what it joins, and one of them gives the reason
    assert not runs(root, "commit", "--no-edit")


# Commits that are carried over


def test_a_rebase_carries_commits_as_they_are(two):
    assert not runs(two, "rebase", "-q", "main")
    assert git(two, "log", "-1", "--format=%s", "main") == "x"


def test_a_picked_commit_that_met_a_conflict_is_whole(two):
    git(two, "checkout", "-q", "main")
    files = {"src/refunds.py": "r = 6\n", "docs/refunds.md": MORE, "docs/kept.md": "# Six\n"}
    picked = unchecked(two, files, "Six")
    git(two, "checkout", "-q", "old")
    unchecked(two, {"docs/kept.md": "# Old's\n"})
    assert "CONFLICT" in runs(two, "cherry-pick", picked)
    write(two, {"docs/kept.md": "# Both\n"})
    git(two, "add", "-A")
    assert not runs(two, "cherry-pick", "--continue")


def test_a_commit_taken_back_needs_no_more_than_it_did(root):
    """It said that its docs needed no change, so taking it back needs none either."""
    unchecked(root, {"src/refunds.py": "r = 7\n"}, "Seven\n\nDocs: none, only a number changed")
    git(root, "revert", "--no-commit", "HEAD")
    assert not runs(root, "commit", "--no-edit")


# Where the repository is


@pytest.fixture
def till(root: Path) -> Path:
    """Another repository that the docs speak of.

    The two have a file each whose names differ only in capitals: what one has is looked for in
    git's list of it, and the disk of Windows and macOS would hide a look at the wrong list.
    """
    till = root.parent / "till"
    till.mkdir()
    git(till, "init", "-q", "-b", "main")
    commit(till, {"desk/open.py": "o = 1\n"})
    settings = '[other-repositories]\nTill = "../till"\n'
    unchecked(root, {"atlasx.toml": settings, "desk/OPEN.py": "o = 2\n"})
    return till


OPENS = {"docs/kept.md": "Till opens with `desk/open.py`, not with `desk/shut.py`.\n"}


def test_another_repository_is_asked_for_its_own_files(root, till):
    """With -a git gives its hooks the place of the index, which every git command follows."""
    write(root, OPENS)
    said = runs(root, "commit", "-a", "-m", "Say how")
    assert "desk/shut.py does not exist here, nor in Till" in said
    assert "desk/open.py" not in said


def test_what_git_tells_its_hooks_is_not_said_to_another_repository(monkeypatch):
    """Not every system has to ask git about the other one's files, so this asks on each of them."""
    for name in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_AUTHOR_NAME"):
        monkeypatch.setenv(name, "x")
    told = elsewhere()
    assert "GIT_DIR" not in told
    assert "GIT_INDEX_FILE" not in told
    assert told["GIT_AUTHOR_NAME"] == "x"


def test_a_worktree_asks_another_repository_and_not_itself(root, till):
    """And in a worktree the place of the repository."""
    beside = root.parent / "beside"
    git(root, "worktree", "add", "-q", "-b", "more", str(beside))
    write(beside, OPENS)
    git(beside, "add", "-A")
    said = runs(beside, "commit", "-m", "Say how")
    assert "desk/shut.py does not exist here, nor in Till" in said
    assert "desk/open.py" not in said


def test_a_folder_of_the_repository_can_be_the_one_that_is_checked(root, tmp_path):
    write(root, {"packages/till/docs/till.md": PAGE, "packages/till/src/refunds.py": "t = 1\n"})
    unchecked(root, {})
    write(root, {".git/hooks/commit-msg": hook.script("packages/till")})
    write(root, {"packages/till/src/refunds.py": "t = 2\n"})
    assert LATE in runs(root, "commit", "-a", "-m", "x")
    # The rest of the repository is not its business
    git(root, "checkout", "-q", "--", ".")
    write(root, {"src/refunds.py": "r = 2\n"})
    assert not runs(root, "commit", "-a", "-m", "x")


def test_a_name_that_moved_out_of_the_folder_that_is_checked_is_there_still(root):
    write(root, {"packages/till/src/pay.py": "def owed():\n    return 1\n"})
    unchecked(root, {"packages/till/docs/pay.md": "Call `owed()`.\n"})
    write(root, {".git/hooks/commit-msg": hook.script("packages/till")})
    git(root, "rm", "-q", "packages/till/src/pay.py")
    write(root, {"tools/pay.py": "# What is owed\n"})
    git(root, "add", "-A")
    assert "docs/pay.md:1: owed is no longer defined" in runs(root, "commit", "-m", "Move it")
    write(root, {"tools/pay.py": "def owed():\n    return 1\n"})
    git(root, "add", "-A")
    assert not runs(root, "commit", "-m", "Move it")


# What the message holds


def test_a_reason_in_the_shown_diff_is_no_reason(root):
    """With -v git writes the diff below the message, for the author to read."""
    unchecked(root, {"docs/how.md": "How to say it:\n\nDocs: none, only a number changed\n\nEnd\n"})
    write(root, {"src/refunds.py": "r = 2\n", "docs/how.md": "How to say it:\n\nDocs: none, x\n"})
    git(root, "add", "-A")
    assert LATE in runs(root, "commit", "-v", "-m", "x")


def test_a_reason_in_a_comment_of_the_message_is_no_reason(root):
    write(root, {".template": "\n# Docs: none, only a number changed\n"})
    write(root, {"src/refunds.py": "r = 2\n"})
    git(root, "add", "src/refunds.py")
    assert LATE in runs(root, "-c", "commit.template=.template", "commit", "-m", "x", "-e")
