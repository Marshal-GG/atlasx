"""Paths that start in another folder of the repository, and paths of another repository."""

import json
from pathlib import Path

import pytest

from atlasx.check import Others, check
from atlasx.cli import main


def write(root: Path, relative: str, text: str = "") -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def shop(tmp_path):
    """A repository beside another one, "Till", which its docs speak of."""
    root = tmp_path / "shop"
    write(root, "docs/guide.md", "Nothing yet.\n")
    write(root, "src/app.py")
    write(tmp_path / "till", "docs/refunds.md")
    write(tmp_path / "till", "apps/desk/main.py")
    return root


def missing(root: Path, text: str, **repositories: str) -> list[tuple[int, str, str]]:
    """What is missing in a doc that holds [text]: the line, the path and the other repository."""
    write(root, "docs/guide.md", text)
    findings, _ = check(root, others=Others(root, repositories or {"Till": "../till"}))
    return [(finding.line, finding.target, finding.repository) for finding in findings]


def printed(root: Path, capsys, *args: str) -> tuple[int, str]:
    code = main(["check", "--root", str(root), *args])
    out = capsys.readouterr()
    return code, out.out + out.err


def test_a_path_may_start_from_a_folder_that_the_settings_name(tmp_path, capsys):
    write(tmp_path, "docs/guide.md", "Run `scripts/stage.js`, then `scripts/gone.js`.\n")
    write(tmp_path, "scripts/other.js")
    write(tmp_path, "desktop/scripts/stage.js")
    assert "scripts/stage.js does not exist" in printed(tmp_path, capsys)[1]
    write(tmp_path, "atlasx.toml", 'path-roots = ["desktop/"]\n')
    code, said = printed(tmp_path, capsys)
    assert (code, said.count("does not exist")) == (1, 1)
    assert "scripts/gone.js does not exist" in said


def test_a_folder_that_paths_start_from_has_to_be_there(tmp_path, capsys):
    write(tmp_path, "atlasx.toml", 'path-roots = ["desktop"]\n')
    assert printed(tmp_path, capsys) == (2, "atlasx: path-roots: desktop is not a folder\n")
    write(tmp_path, "atlasx.toml", 'path-roots = [""]\n')
    assert printed(tmp_path, capsys) == (2, "atlasx: path-roots: an empty name is not a folder\n")


def test_a_path_of_another_repository_is_looked_for_there(shop):
    text = "As Till has it in `docs/refunds.md`.\nMore is in its `docs/gone.md`.\n"
    assert missing(shop, text) == [(2, "docs/gone.md", "Till")]


def test_a_path_only_the_other_repository_could_have_is_checked_too(shop):
    text = "TILL starts in `apps/desk/main.py`, and stops in `apps/desk/stop.py`.\n"
    assert missing(shop, text) == [(1, "apps/desk/stop.py", "Till")]
    # Nothing here says that it is a path of a repository.
    assert missing(shop, "It starts in `apps/desk/stop.py`.\n") == []


def test_a_word_in_small_letters_need_not_be_the_repository_called_so(shop):
    """What it has is found all the same, and nothing is said to be missing from it."""
    text = "Wait till `docs/refunds.md` and `apps/desk/stop.py` are there, and `docs/gone.md`.\n"
    assert missing(shop, text) == [(1, "docs/gone.md", "")]
    called = {"till": "../till"}
    assert missing(shop, text, **called) == [
        (1, "apps/desk/stop.py", "till"),
        (1, "docs/gone.md", "till"),
    ]


def test_a_name_that_is_part_of_a_word_names_no_repository(shop):
    assert missing(shop, "Distilled in `docs/refunds.md`.\n") == [(1, "docs/refunds.md", "")]


def test_a_path_of_this_repository_is_found_whatever_is_named_beside_it(shop):
    text = "Till and `src/app.py` agree, but not `src/gone.py`.\n"
    assert missing(shop, text) == [(1, "src/gone.py", "")]


def test_a_path_beside_its_page_is_no_path_of_another_repository(shop):
    """`src/face.js` in `desk/README.md` starts in no folder at the top of this repository, and Till
    has a folder of that name at its top."""
    write(shop.parent / "till", "apps/look.js")
    write(shop, "desk/apps/face.js")
    write(shop, "desk/README.md", "In Till's look: `apps/face.js` and `apps/gone.js`.\n")
    findings, _ = check(shop, others=Others(shop, {"Till": "../till"}))
    assert [(each.target, each.repository) for each in findings] == [("apps/gone.js", "Till")]
    # From a folder above the page's too, as the paths of a project inside the repository
    write(shop, "desk/docs/face.md", "Till has `apps/look.js`, and this is `apps/face.js`.\n")
    findings, _ = check(shop, others=Others(shop, {"Till": "../till"}))
    assert [each.doc for each in findings] == ["desk/README.md"]


def test_only_the_paragraph_the_item_or_the_row_that_names_it_is_about_it(shop):
    text = (
        "# Till\n"
        "`docs/refunds.md` after a heading.\n"
        "\n"
        "Till is another repository.\n"
        "\n"
        "`docs/refunds.md` in a paragraph of its own.\n"
        "\n"
        "- Till has\n"
        "  `docs/refunds.md`.\n"
        "- `docs/refunds.md` in an item of its own.\n"
        "\n"
        "| Till | `docs/refunds.md` |\n"
        "| Ours | `docs/refunds.md` |\n"
        "`docs/refunds.md` under the table.\n"
        "\n"
        "Till, in short:\n"
        "| Ours | `docs/refunds.md` |\n"
    )
    assert [line for line, _, _ in missing(shop, text)] == [2, 6, 10, 13, 14, 17]


def test_the_next_item_is_not_part_of_this_one(shop):
    text = "- Our `docs/refunds.md`\n  is another.\n- Till has one.\n"
    assert missing(shop, text) == [(1, "docs/refunds.md", "")]


def test_of_two_repositories_either_may_have_the_path(shop):
    write(shop.parent / "desk", "docs/desk.md")
    text = "Till and Desk: `docs/desk.md`, `docs/refunds.md`, `docs/gone.md`.\n"
    both = {"Till": "../till", "Desk": "../desk"}
    assert missing(shop, text, **both) == [(1, "docs/gone.md", "Till")]


def test_a_path_from_the_doc_s_folder_is_never_another_repository_s(shop):
    assert missing(shop, "Till: `./refunds.md`\n") == [(1, "docs/refunds.md", "")]
    assert missing(shop, "Till: `../docs/refunds.md`\n") == [(1, "docs/refunds.md", "")]


def test_a_hidden_folder_of_another_repository_is_looked_in_too(shop):
    write(shop.parent / "till", ".github/checks.yml")
    text = "Till: `.github/checks.yml` and `.github/gone.yml`\n"
    assert missing(shop, text) == [(1, ".github/gone.yml", "Till")]


def test_paths_of_a_repository_that_is_not_here_are_counted_and_not_reported(shop, capsys):
    write(shop, "docs/guide.md", "Till has `docs/a.md`.\n\nTill has `docs/b.md` and `docs/c.md`.\n")
    write(shop, "atlasx.toml", '[other-repositories]\nTill = "../elsewhere"\n')
    code, said = printed(shop, capsys)
    assert code == 0
    assert "3 paths were not looked for: Till is not here" in said
    assert "3 paths were not looked for" in printed(shop, capsys, "--format", "github")[1]


def test_what_is_missing_from_both_is_said_so(shop, capsys):
    write(shop, "docs/guide.md", "Till has `docs/gone.md`.\n\nWe have `docs/lost.md`.\n")
    write(shop, "atlasx.toml", '[other-repositories]\nTill = "../till"\n')
    said = printed(shop, capsys)[1]
    assert "docs/guide.md:1: docs/gone.md does not exist here, nor in Till\n" in said
    assert "docs/guide.md:3: docs/lost.md does not exist\n" in said
    assert "not looked for" not in said
    found = json.loads(printed(shop, capsys, "--json")[1])
    assert [finding.get("repository") for finding in found] == ["Till", None]


def test_the_other_repositories_are_a_table_of_names_and_folders(tmp_path, capsys):
    for setting in ('other-repositories = ["../till"]', "other-repositories = {Till = 1}"):
        write(tmp_path, "atlasx.toml", setting + "\n")
        code, said = printed(tmp_path, capsys)
        assert code == 2
        assert "other-repositories must be a table of names and folders" in said
