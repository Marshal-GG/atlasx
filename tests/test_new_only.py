"""--new-only: what was wrong before a change is left out, and what the change brought is not."""

import json
from pathlib import Path

import pytest
from test_pages import PAGE, commit, git, needs_git, write

from atlasx import check as checking
from atlasx.cli import main

pytestmark = needs_git

OLD = "# Guide\n\nSee `docs/gone.md` and [the plan](plan.md).\n"


@pytest.fixture
def old(tmp_path: Path) -> Path:
    """A repository whose guide has pointed at two missing files since long ago."""
    git(tmp_path, "init", "-q", "-b", "main")
    commit(tmp_path, {"docs/guide.md": OLD, "docs/kept.md": "# Kept\n", "src/a.py": "x = 1\n"})
    return tmp_path


def staged(root: Path, files: dict[str, str], *options: str) -> int:
    write(root, files)
    git(root, "add", "-A")
    return main(["check", "--root", str(root), "--staged", "--new-only", *options])


def test_what_was_wrong_before_is_left_out_and_counted(old, capsys):
    assert staged(old, {"docs/guide.md": OLD + "\nMore words.\n"}) == 0
    said = capsys.readouterr().out
    assert "gone.md" not in said
    assert "2 more were there before this change: atlasx check lists them" in said


def test_without_the_option_everything_is_listed(old, capsys):
    write(old, {"docs/guide.md": OLD + "\nMore words.\n"})
    git(old, "add", "-A")
    assert main(["check", "--root", str(old), "--staged"]) == 1
    assert "docs/gone.md does not exist" in capsys.readouterr().out


def test_a_reference_that_the_change_writes_is_reported(old, capsys):
    assert staged(old, {"docs/guide.md": OLD + "\nAnd `docs/new.md`.\n"}) == 1
    said = capsys.readouterr().out
    assert "docs/guide.md:5: docs/new.md does not exist" in said
    assert "docs/gone.md does not exist" not in said


def test_the_same_dead_reference_a_second_time_is_new(old, capsys):
    assert staged(old, {"docs/guide.md": OLD + "\nAgain `docs/gone.md`.\n"}) == 1
    assert capsys.readouterr().out.count("docs/gone.md does not exist") == 1


def test_a_file_that_the_change_removes_is_missed_in_docs_it_did_not_touch(old, capsys):
    commit(old, {"docs/other.md": "Read `docs/kept.md`.\n"})
    (old / "docs/kept.md").unlink()
    assert staged(old, {}) == 1
    said = capsys.readouterr().out
    assert "docs/other.md:1: docs/kept.md does not exist" in said
    assert "gone.md" not in said


def test_only_the_docs_that_changed_are_read_when_no_file_is_gone(old, monkeypatch):
    commit(old, {f"docs/{number}.md": f"# {number}\n" for number in range(5)})
    read = []
    whole = checking.check_file

    def counting(root, doc, *rest, **more):
        read.append(doc)
        return whole(root, doc, *rest, **more)

    monkeypatch.setattr(checking, "check_file", counting)
    assert staged(old, {"docs/3.md": "# Three\n"}) == 0
    assert read == ["docs/3.md"]


def test_a_doc_that_moved_keeps_its_old_faults(old, capsys):
    git(old, "mv", "docs/guide.md", "docs/manual.md")
    assert staged(old, {}) == 0
    assert "2 more were there before this change" in capsys.readouterr().out


def test_since_counts_a_doc_that_git_does_not_know_yet(old, capsys):
    base = git(old, "rev-parse", "HEAD")
    write(old, {"docs/fresh.md": "Look at `docs/nowhere.md`.\n"})
    assert main(["check", "--root", str(old), "--since", base, "--new-only"]) == 1
    said = capsys.readouterr().out
    assert "docs/fresh.md:1: docs/nowhere.md does not exist" in said
    assert "gone.md" not in said


def test_a_folder_that_is_new_does_not_make_an_old_line_a_new_fault(old, capsys):
    commit(old, {"docs/later.md": "Will be in `tools/run.py`.\n"})
    # Until the folder is there the line names no path of this repository
    assert (
        staged(old, {"tools/other.py": "y = 2\n", "docs/later.md": "Will be in `tools/run.py`!\n"})
        == 0
    )
    assert "1 more was there before this change" in capsys.readouterr().out


def test_code_without_a_page_counts_from_now_on(old, capsys):
    write(old, {"atlasx.toml": "pages = true\nnew-only = true\n"})
    commit(old)
    write(old, {"src/b.py": "z = 3\n"})
    git(old, "add", "-A")
    assert main(["check", "--root", str(old), "--staged"]) == 1
    said = capsys.readouterr().out
    assert "src/b.py:1: no page describes this file" in said
    assert "src/a.py" not in said


def test_code_whose_page_is_taken_away_is_reported(old, capsys):
    write(old, {"atlasx.toml": "pages = true\nnew-only = true\n"})
    commit(old, {"docs/refunds.md": PAGE, "src/refunds.py": "r = 1\n"})
    (old / "docs/refunds.md").unlink()
    git(old, "add", "-A")
    assert main(["check", "--root", str(old), "--staged"]) == 1
    said = capsys.readouterr().out
    assert "src/refunds.py:1: no page describes this file" in said
    assert "src/a.py" not in said


def test_a_described_path_that_was_missing_before_is_left_out(old, capsys):
    commit(old, {"docs/refunds.md": PAGE})
    assert staged(old, {"docs/refunds.md": PAGE + "\nMore.\n"}) == 0
    assert "1 more was there before" in capsys.readouterr().out
    more = PAGE.replace("src/refunds.py", "src/refunds.py src/ledger.py")
    assert staged(old, {"docs/refunds.md": more}) == 1
    said = capsys.readouterr().out
    assert "src/ledger.py does not exist" in said
    assert "src/refunds.py does not exist" not in said


def test_a_page_still_has_to_change_with_its_code(old, capsys):
    commit(old, {"docs/refunds.md": PAGE, "src/refunds.py": "r = 1\n"})
    assert staged(old, {"src/refunds.py": "r = 2\n"}) == 1
    assert "src/refunds.py changed, and this page did not" in capsys.readouterr().out


def test_the_first_commit_has_nothing_before_it(tmp_path, capsys):
    git(tmp_path, "init", "-q", "-b", "main")
    assert staged(tmp_path, {"docs/guide.md": OLD}) == 1
    assert "docs/gone.md does not exist" in capsys.readouterr().out


def test_a_plain_check_is_not_narrowed_by_the_setting(old, capsys):
    write(old, {"atlasx.toml": "new-only = true\n"})
    assert main(["check", "--root", str(old)]) == 1
    assert "docs/gone.md does not exist" in capsys.readouterr().out


def test_the_option_needs_a_change_to_compare(old, capsys):
    assert main(["check", "--root", str(old), "--new-only"]) == 2
    assert "--new-only goes with --since or --staged" in capsys.readouterr().err


def test_json_lists_only_what_is_new(old, capsys):
    assert staged(old, {"docs/guide.md": OLD + "\nAnd `docs/new.md`.\n"}, "--json") == 1
    found = json.loads(capsys.readouterr().out)
    assert [each["target"] for each in found] == ["docs/new.md"]
