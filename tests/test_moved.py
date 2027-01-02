"""Where a missing file went.  A place is named only when git saw the file move and it is there.

Somebody who reads it changes the doc to it without looking, so a wrong one is worse than none.
"""

import json
import subprocess
from pathlib import Path

import pytest
from test_pages import commit, git, needs_git, repository, write

from atlasx import git as asking
from atlasx.cli import main

pytestmark = needs_git

LINES = [f"line {number} of the plan\n" for number in range(60)]
PLAN = "".join(LINES)
NAMES_IT = {"README.md": "Read `docs/old.md`.\n"}


def went(root: Path, capsys, *options: str) -> list[str]:
    """The place that each finding gives, in order, and "" for one that gives none."""
    main(["check", "--root", str(root), "--json", *options])
    return [each.get("moved_to", "") for each in json.loads(capsys.readouterr().out)]


def move(root: Path, old: str, new: str) -> None:
    (root / new).parent.mkdir(parents=True, exist_ok=True)
    git(root, "mv", old, new)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A repository whose README names a plan that is there."""
    repository(tmp_path, {**NAMES_IT, "docs/old.md": PLAN, "docs/kept.md": "# Kept\n"})
    return tmp_path


# Where it is


def test_a_file_that_moved_twice_is_where_it_is_now(root, capsys):
    move(root, "docs/old.md", "docs/plans/old.md")
    commit(root)
    move(root, "docs/plans/old.md", "docs/plans/new.md")
    commit(root)
    assert went(root, capsys) == ["docs/plans/new.md"]
    move(root, "docs/plans/new.md", "docs/plans/newest.md")
    assert went(root, capsys) == ["docs/plans/newest.md"]


def test_a_file_that_was_changed_a_little_on_the_way_is_found(root, capsys):
    move(root, "docs/old.md", "docs/new.md")
    write(root, {"docs/new.md": PLAN.replace("line 7 ", "the seventh line ")})
    commit(root)
    assert went(root, capsys) == ["docs/new.md"]


def test_a_file_that_a_branch_added_and_moved_is_found(root, capsys):
    """The side that the branch was merged into never had the old name."""
    git(root, "checkout", "-q", "-b", "side")
    commit(root, {"docs/side.md": PLAN.upper(), "README.md": "Read `docs/side.md`.\n"})
    move(root, "docs/side.md", "docs/aside.md")
    commit(root)
    git(root, "checkout", "-q", "main")
    commit(root, {"docs/main.md": "# Main\n"})
    git(root, "merge", "-q", "--no-ff", "-m", "x", "side")
    assert went(root, capsys) == ["docs/aside.md"]


def test_a_path_that_git_cannot_be_asked_about_hides_no_other(root, capsys):
    """A page may describe what is not in the repository, and a link may start as no path does."""
    marker = "<!-- atlasx: describes src/app.py ../../elsewhere.py -->\n"
    commit(root, {"docs/app.md": marker + "[x](</:(odd).md>)\n", "src/app.py": PLAN})
    move(root, "src/app.py", "src/shop.py")
    commit(root)
    assert main(["check", "--root", str(root)]) == 1
    assert capsys.readouterr().out.splitlines()[:3] == [
        "docs/app.md:1: src/app.py does not exist (now src/shop.py)",
        "docs/app.md:1: ../../elsewhere.py does not exist",
        "docs/app.md:2: :(odd).md does not exist",
    ]


def test_a_path_of_another_repository_is_not_looked_for_in_this_one(tmp_path, capsys):
    """This one had a file of that name too, and it has gone elsewhere since."""
    (tmp_path / "till/src").mkdir(parents=True)
    shop = tmp_path / "shop"
    shop.mkdir()
    repository(
        shop,
        {
            "atlasx.toml": '[other-repositories]\nTill = "../till"\n',
            "README.md": "Till has it in `src/pay.py`.\n",
            "src/pay.py": PLAN,
            "src/app.py": "",
        },
    )
    move(shop, "src/pay.py", "src/cash.py")
    main(["check", "--root", str(shop), "--json"])
    (found,) = json.loads(capsys.readouterr().out)
    assert found == {
        "doc": "README.md",
        "line": 1,
        "target": "src/pay.py",
        "kind": "code",
        "repository": "Till",
    }


def test_names_are_read_as_they_are_written(root, capsys):
    """git puts such a name in quotes, with a number for each letter that is not English."""
    move(root, "docs/old.md", "docs/a naïve plan, 2.md")
    commit(root)
    assert went(root, capsys) == ["docs/a naïve plan, 2.md"]


def test_the_root_that_is_checked_has_its_own_names(tmp_path, capsys):
    """The same path from the top of the repository is another file, with another end."""
    names_two = {"README.md": "Read `docs/old.md` and `docs/gone.md`.\n"}
    files = {f"web/{name}": text for name, text in {**names_two, "docs/old.md": PLAN}.items()}
    others = {"docs/old.md": PLAN.upper(), "docs/gone.md": PLAN.title()}
    repository(tmp_path, {**files, **others})
    move(tmp_path, "web/docs/old.md", "web/docs/new.md")
    move(tmp_path, "docs/old.md", "docs/not-it.md")
    move(tmp_path, "docs/gone.md", "docs/nor-it.md")
    assert went(tmp_path / "web", capsys) == ["docs/new.md", ""]
    commit(tmp_path)
    assert went(tmp_path / "web", capsys) == ["docs/new.md", ""]


def test_the_commit_being_made_is_what_counts_when_it_is_checked(root, capsys):
    """The file has moved on since, on the disk, and that was not staged."""
    move(root, "docs/old.md", "docs/new.md")
    (root / "docs/new.md").rename(root / "docs/newer.md")
    assert went(root, capsys, "--staged") == ["docs/new.md"]
    assert went(root, capsys) == [""]


# Where it is not


def test_a_file_that_was_deleted_is_nowhere(root, capsys):
    git(root, "rm", "-q", "docs/old.md")
    write(root, {"docs/new.md": "Something else.\n"})
    git(root, "add", "-A")
    assert went(root, capsys) == [""]
    commit(root)
    assert main(["check", "--root", str(root)]) == 1
    assert capsys.readouterr().out.splitlines()[0] == "README.md:1: docs/old.md does not exist"


def test_a_file_that_moved_and_was_deleted_since_is_nowhere(root, capsys):
    move(root, "docs/old.md", "docs/new.md")
    commit(root)
    git(root, "rm", "-q", "docs/new.md")
    assert went(root, capsys) == [""]
    commit(root)
    assert went(root, capsys) == [""]


@pytest.mark.parametrize("by_name", [100, 0])
@pytest.mark.parametrize("committed", [True, False])
def test_what_became_of_an_earlier_file_of_that_name_does_not_count(
    root, capsys, monkeypatch, committed, by_name
):
    monkeypatch.setattr(asking, "_BY_NAME", by_name)
    move(root, "docs/old.md", "docs/first.md")
    commit(root)
    commit(root, {"docs/old.md": PLAN.upper()})
    git(root, "rm", "-q", "docs/old.md")
    if committed:
        commit(root)
    assert went(root, capsys) == [""]


def test_a_file_that_came_back_and_was_deleted_is_nowhere(root, capsys):
    move(root, "docs/old.md", "docs/new.md")
    commit(root)
    move(root, "docs/new.md", "docs/old.md")
    commit(root)
    git(root, "rm", "-q", "docs/old.md")
    commit(root)
    assert went(root, capsys) == [""]


def test_a_file_that_a_merge_took_away_is_nowhere(root, capsys):
    """git shows no changes of a merge, so that the last that it knows is a move there and back."""
    move(root, "docs/old.md", "docs/new.md")
    commit(root)
    move(root, "docs/new.md", "docs/old.md")
    commit(root)
    git(root, "checkout", "-q", "-b", "side", "HEAD~2")
    commit(root, {"docs/side.md": "# Side\n"})
    git(root, "checkout", "-q", "main")
    git(root, "merge", "-q", "--no-ff", "--no-commit", "side")
    git(root, "rm", "-q", "docs/old.md")
    git(root, "commit", "-q", "-m", "x")
    assert went(root, capsys) == [""]


def test_a_file_that_was_cut_into_parts_moved_to_none_of_them(root, capsys):
    """git calls it moved to the largest part, which a reader would take for the whole."""
    git(root, "rm", "-q", "docs/old.md")
    commit(root, {"docs/old/a.md": "".join(LINES[:38]), "docs/old/b.md": "".join(LINES[38:])})
    listed = git(root, "log", "-1", "-M", "--format=", "--name-status", "--diff-filter=R")
    assert listed.split()[1:] == ["docs/old.md", "docs/old/a.md"]
    assert went(root, capsys) == [""]


def test_a_shallow_clone_knows_nothing_of_it(root, tmp_path_factory, capsys):
    move(root, "docs/old.md", "docs/new.md")
    commit(root)
    commit(root, {"docs/kept.md": "# Kept still\n"})
    clone = tmp_path_factory.mktemp("shallow") / "clone"
    git(root, "clone", "-q", "--depth", "1", root.as_uri(), str(clone))
    assert went(root, capsys) == ["docs/new.md"]
    assert went(clone, capsys) == [""]


def test_before_the_first_commit_there_is_no_history(tmp_path, capsys):
    git(tmp_path, "init", "-q")
    write(tmp_path, {**NAMES_IT, "docs/new.md": PLAN})
    git(tmp_path, "add", "-A")
    assert went(tmp_path, capsys) == [""]


# What it costs


@pytest.fixture
def asked(monkeypatch) -> list[str]:
    """Each question that git is asked, with what it is given on its standard input."""
    questions: list[str] = []
    run = subprocess.run

    def seen(command, *args, **options):
        given = (options.get("input") or b"").decode().split()
        questions.append(" ".join([*map(str, command), *given]))
        return run(command, *args, **options)

    monkeypatch.setattr(subprocess, "run", seen)
    return questions


def test_the_history_is_read_only_for_what_is_reported(root, capsys, asked):
    """An old fault is left out with --new-only, and a commit does not wait for its history."""
    move(root, "docs/old.md", "docs/new.md")
    commit(root)
    write(root, {"README.md": NAMES_IT["README.md"] + "More words.\n"})
    git(root, "add", "-A")
    asked.clear()
    assert went(root, capsys, "--staged", "--new-only") == []
    assert not [question for question in asked if " log " in question]
    assert went(root, capsys, "--staged") == ["docs/new.md"]
    assert [question for question in asked if " log " in question]


def test_for_many_missing_files_the_whole_history_is_read_once(root, capsys, monkeypatch, asked):
    monkeypatch.setattr(asking, "_BY_NAME", 2)
    names = [f"docs/{number}.md" for number in range(4)]
    lines = "".join(f"Read `{name}`.\n" for name in names)
    commit(root, {"README.md": lines, **{name: f"# {name}\n{PLAN}" for name in names}})
    for name in names[:3]:
        move(root, name, name.replace("docs/", "docs/kept/"))
        commit(root)
    git(root, "rm", "-q", names[3])
    commit(root)
    asked.clear()
    assert went(root, capsys) == ["docs/kept/0.md", "docs/kept/1.md", "docs/kept/2.md", ""]
    (question,) = (question for question in asked if " log " in question)
    assert not [name for name in names if name in question]


def test_a_history_that_takes_too_long_is_left_unread(root, capsys, monkeypatch):
    move(root, "docs/old.md", "docs/new.md")
    commit(root)
    monkeypatch.setattr(asking, "_LONGEST", 0)
    assert went(root, capsys) == [""]


def test_your_own_settings_for_git_change_nothing(root, capsys):
    move(root, "docs/old.md", "docs/new.md")
    write(root, {"docs/new.md": PLAN.replace("line 7 ", "the seventh line ")})
    commit(root)
    for setting in ("log.follow=true", "diff.renames=false", "color.ui=always", "log.date=iso"):
        git(root, "config", *setting.split("="))
    assert went(root, capsys) == ["docs/new.md"]
