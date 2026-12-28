"""``atlasx pages --suggest``: which page could describe the code that none describes yet."""

import json
from pathlib import Path

from test_pages import git, needs_git, write

from atlasx.cli import main
from atlasx.pages import Pages
from atlasx.suggest import suggest

pytestmark = needs_git


def pages_for(root: Path, files: dict[str, str], *records: str) -> dict[str, tuple[str, ...]]:
    """What each page of [files] would be asked to describe."""
    write(root, files)
    git(root, "init", "-q", "-b", "main")
    return {each.doc: each.paths for each in suggest(Pages(root), records)[0]}


CODE = {"src/refunds.py": "", "src/ledger/core.py": "", "src/ledger/export.py": ""}


def test_a_page_is_suggested_for_the_code_it_names(tmp_path):
    docs = {
        "docs/refunds.md": "How `src/refunds.py` makes one.\n",
        "docs/ledger.md": "`ledger/core.py` keeps it, and export.py writes it out.\n",
    }
    assert pages_for(tmp_path, CODE | docs) == {
        "docs/refunds.md": ("src/refunds.py",),
        "docs/ledger.md": ("src/ledger/",),
    }


def test_a_name_that_several_files_have_names_none_of_them(tmp_path):
    docs = {"docs/a.md": "See index.js.\n", "docs/b.md": "See `src/b/index.js`.\n"}
    code = {"src/a/index.js": "", "src/b/index.js": ""}
    assert pages_for(tmp_path, code | docs) == {"docs/b.md": ("src/b/index.js",)}


def test_a_page_that_names_everything_says_little_of_each(tmp_path):
    every = {f"src/{number}.py": "" for number in range(20)}
    docs = {
        "docs/files.md": "".join(f"- `{name}`\n" for name in (*every, *CODE)),
        "docs/refunds.md": "How `src/refunds.py` makes one.\n",
    }
    assert pages_for(tmp_path, every | CODE | docs)["docs/refunds.md"] == ("src/refunds.py",)


def test_a_path_from_the_pages_own_folder_is_followed(tmp_path):
    """The other `run.py` would make the name alone no name of either."""
    code = {"tools/run.py": "", "src/run.py": ""}
    docs = {"tools/docs/how.md": "Start `../run.py`.\n"}
    assert pages_for(tmp_path, code | docs) == {"tools/docs/how.md": ("tools/run.py",)}


def test_a_folder_is_named_whole_when_one_page_has_most_of_it_and_no_other_any(tmp_path):
    code = {f"src/ledger/{name}.py": "" for name in ("core", "read", "write")}
    most = {"docs/ledger.md": "`src/ledger/core.py` and `src/ledger/read.py`.\n"}
    assert pages_for(tmp_path, code | most) == {"docs/ledger.md": ("src/ledger/",)}
    write(tmp_path, {"src/ledger/export.py": ""})
    # Now it is half of it
    assert [each.paths for each in suggest(Pages(tmp_path))[0]] == [
        ("src/ledger/core.py", "src/ledger/read.py")
    ]
    (tmp_path / "src/ledger/write.py").unlink()
    write(tmp_path, {"docs/export.md": "`src/ledger/export.py`, line by line: `export.py`.\n"})
    found, silent = suggest(Pages(tmp_path))
    assert {each.doc: each.paths for each in found} == {
        "docs/export.md": ("src/ledger/export.py",),
        "docs/ledger.md": ("src/ledger/core.py", "src/ledger/read.py"),
    }
    assert silent == []


def test_docs_of_their_time_are_not_asked(tmp_path):
    says = "It was `src/refunds.py`.\n"
    docs = {
        "docs/2026-12-01_refunds.md": says,
        "docs/reports/2026-12/refunds.md": says,
        "docs/10_planning/refunds.md": says,
        "docs/adr/0001-refunds.md": says,
        "CHANGES.md": says,
        "AGENTS.md": says,
        ".github/PULL_REQUEST_TEMPLATE.md": says,
        "docs/minutes-of-march.md": says,
    }
    assert pages_for(tmp_path, CODE | docs, "docs/minutes-of-march.md") == {}
    write(tmp_path, {"docs/refunds.md": says})
    assert [each.doc for each in suggest(Pages(tmp_path), ["docs/minutes-of-march.md"])[0]] == [
        "docs/refunds.md"
    ]


def test_code_that_has_a_page_is_not_asked_about(tmp_path):
    page = "<!-- atlasx: describes src/refunds.py -->\nHow `src/refunds.py` makes one.\n"
    docs = {"docs/refunds.md": page, "docs/more.md": "`src/refunds.py`, `src/refunds.py`.\n"}
    assert pages_for(tmp_path, {"src/refunds.py": ""} | docs) == {}


def test_the_comment_can_be_pasted_as_it_is_printed(tmp_path, capsys):
    long = {f"src/a long name for the file number {number}.py": "" for number in range(4)}
    docs = {
        "docs/long.md": "".join(f"- `{name}`\n" for name in long),
        "docs/refunds.md": "How `src/refunds.py` makes one.\n",
    }
    # Of a name with a space only what follows the last space can be seen, so these get no page
    write(tmp_path, {"src/refunds.py": "", **docs})
    git(tmp_path, "init", "-q", "-b", "main")
    assert main(["pages", "--suggest", "--root", str(tmp_path)]) == 0
    said = capsys.readouterr().out
    assert "docs/refunds.md speaks most of 1 file without a page:\n" in said
    comment = next(line for line in said.splitlines() if line.startswith("<!--"))
    write(tmp_path, {"docs/refunds.md": f"{comment}\n\n{docs['docs/refunds.md']}"})
    assert main(["pages", "--suggest", "--root", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "Every code file has a page\n"


def test_a_long_comment_has_a_line_for_each_path(tmp_path):
    code = {f"src/part{number}/a_rather_long_name.py": "" for number in range(6)}
    docs = {"docs/parts.md": "".join(f"- `{name}`\n" for name in code)}
    write(tmp_path, code | docs | {f"src/part{number}/b.py": "" for number in range(6)})
    git(tmp_path, "init", "-q", "-b", "main")
    write(tmp_path, {"docs/b.md": "".join(f"- `src/part{number}/b.py`\n" for number in range(6))})
    each = next(each for each in suggest(Pages(tmp_path))[0] if each.doc == "docs/parts.md")
    lines = each.marker.splitlines()
    assert lines[0] == "<!-- atlasx: describes"
    assert lines[1] == "  src/part0/a_rather_long_name.py"
    assert lines[-1] == "-->"
    write(tmp_path, {"docs/parts.md": each.marker + "\n"})
    assert Pages(tmp_path).by_page()["docs/parts.md"] == sorted(code)


def test_the_answer_as_json_names_what_nobody_speaks_of(tmp_path, capsys):
    write(tmp_path, {**CODE, "docs/refunds.md": "How `src/refunds.py` makes one.\n"})
    git(tmp_path, "init", "-q", "-b", "main")
    assert main(["pages", "--suggest", "--json", "--root", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "pages": [
            {
                "doc": "docs/refunds.md",
                "describes": ["src/refunds.py"],
                "files": ["src/refunds.py"],
            }
        ],
        "undescribed": ["src/ledger/core.py", "src/ledger/export.py"],
    }


def test_the_setting_records_is_followed(tmp_path, capsys):
    write(tmp_path, {**CODE, "docs/notes/march.md": "It was `src/refunds.py`.\n"})
    write(tmp_path, {"atlasx.toml": 'records = ["docs/notes/*"]\n'})
    git(tmp_path, "init", "-q", "-b", "main")
    assert main(["pages", "--suggest", "--root", str(tmp_path)]) == 0
    assert "march.md" not in capsys.readouterr().out
