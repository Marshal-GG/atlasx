"""The atlas's index: what it reads from each file, and how it is kept up to date."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from atlasx import atlas
from atlasx.cli import main


def write(root: Path, relative: str, text: str = "") -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def build(root: Path, **settings) -> atlas.Refresh:
    return atlas.refresh(root, atlas.Settings(**settings))


def python(root: Path, relative: str) -> dict:
    return build(root).index["python"][relative]


def doc(root: Path, relative: str) -> dict:
    return build(root).index["docs"][relative]


# What a Python file holds


def test_definitions_are_read_with_their_kind_and_line(tmp_path):
    write(
        tmp_path,
        "app.py",
        "LIMIT = 3\n"
        "class Ledger:\n"
        "    rate: float = 0.5\n"
        "    def balance(self):\n"
        "        def inner():\n"
        "            pass\n"
        "    class Entry:\n"
        "        pass\n"
        "async def fetch():\n"
        "    pass\n",
    )
    assert python(tmp_path, "app.py")["defines"] == [
        ["LIMIT", "setting", 1],
        ["Ledger", "class", 2],
        ["Ledger.rate", "field", 3],
        ["Ledger.balance", "method", 4],
        ["Ledger.Entry", "class", 7],
        ["fetch", "function", 9],
    ]


def test_names_such_as_init_are_left_out(tmp_path):
    write(
        tmp_path,
        "app.py",
        "__all__ = ['Ledger']\nclass Ledger:\n    def __init__(self):\n        pass\n",
    )
    assert python(tmp_path, "app.py")["defines"] == [["Ledger", "class", 2]]


def test_what_runs_only_as_a_script_defines_nothing(tmp_path):
    write(
        tmp_path,
        "app.py",
        "def run():\n    pass\nif __name__ == '__main__':\n    def debug():\n        pass\n",
    )
    assert python(tmp_path, "app.py")["defines"] == [["run", "function", 1]]


def test_definitions_inside_if_and_try_blocks_count(tmp_path):
    write(
        tmp_path,
        "app.py",
        "try:\n    import fast\nexcept ImportError:\n    def fast_path():\n        pass\n",
    )
    assert python(tmp_path, "app.py")["defines"] == [["fast_path", "function", 4]]


def test_imports_inside_functions_are_read(tmp_path):
    write(tmp_path, "app.py", "import os.path as p\ndef run():\n    from pkg.core import Tree\n")
    assert python(tmp_path, "app.py")["imports"] == [
        ["os.path", 0, [], 1, "p"],
        ["pkg.core", 0, [["Tree", "Tree"]], 3, None],
    ]


def test_a_relative_import_keeps_its_level(tmp_path):
    write(tmp_path, "pkg/app.py", "from . import core\nfrom ..base import Thing as T\n")
    assert python(tmp_path, "pkg/app.py")["imports"] == [
        ["", 1, [["core", "core"]], 1, None],
        ["base", 2, [["Thing", "T"]], 2, None],
    ]


def test_the_names_used_include_attributes_and_names_given_as_text(tmp_path):
    write(
        tmp_path,
        "app.py",
        "result = ledger.balance(limit)\nvalue = getattr(item, 'total')\n"
        "__all__ = ['Ledger']\nlabels = ['plain']\n",
    )
    assert python(tmp_path, "app.py")["uses"] == [
        "Ledger",
        "balance",
        "getattr",
        "item",
        "ledger",
        "ledger.balance",
        "limit",
        "total",
    ]


def test_the_names_in_all_are_kept_as_what_a_star_import_takes(tmp_path):
    write(tmp_path, "a.py", "__all__ = ['b', 'a']\n__all__ += ('c',)\n")
    write(tmp_path, "b.py", "X = 1\n")
    write(tmp_path, "c.py", "__all__ = names()\n")
    assert python(tmp_path, "a.py")["all"] == ["a", "b", "c"]
    assert "all" not in python(tmp_path, "b.py")
    assert "all" not in python(tmp_path, "c.py")


def test_a_file_that_is_not_python_is_kept_with_the_reason(tmp_path):
    write(tmp_path, "broken.py", "def run(:\n")
    entry = python(tmp_path, "broken.py")
    assert entry["error"].startswith("line 1:")
    assert "defines" not in entry


# What a Markdown file holds


def test_a_doc_cites_paths_in_links_and_code(tmp_path):
    write(
        tmp_path,
        "docs/guide.md",
        "See [the core](../src/core.py) and [the top](/README.md).\n\n"
        "Then `src/app.py:12` and `./notes.md`.\n",
    )
    assert doc(tmp_path, "docs/guide.md")["paths"] == [
        ["README.md", 1],
        ["src/core.py", 1],
        ["docs/notes.md", 3],
        ["docs/src/app.py", 3],
        ["src/app.py", 3],
    ]


def test_a_link_whose_text_wraps_is_read(tmp_path):
    write(tmp_path, "README.md", "See [the core\nof it](src/core.py).\n")
    assert doc(tmp_path, "README.md")["paths"] == [["src/core.py", 2]]


def test_web_links_footnotes_and_links_out_of_the_root_are_not_paths(tmp_path):
    write(
        tmp_path,
        "README.md",
        "[web](https://example.com/a.md) [anchor](#top) [out](../../elsewhere.md)\n\n"
        "[^1]: Some text\n",
    )
    assert doc(tmp_path, "README.md")["paths"] == []


def test_what_is_between_more_backticks_cites_nothing(tmp_path):
    write(tmp_path, "README.md", "Write ``[`Ledger.post`](docs/ledger.md)`` in a doc.\n")
    cited = doc(tmp_path, "README.md")
    assert (cited["paths"], cited["names"]) == ([], [])


def test_a_doc_cites_names_in_code(tmp_path):
    write(
        tmp_path,
        "README.md",
        "Call `Ledger.balance()` or `@cached`, read `pkg.core`, and run `make test`.\n",
    )
    assert doc(tmp_path, "README.md")["names"] == [
        ["Ledger.balance", 1],
        ["cached", 1],
        ["pkg.core", 1],
    ]


def test_a_file_name_in_code_is_a_path_not_a_name(tmp_path):
    write(tmp_path, "README.md", "Edit `settings.toml` and `core.py`.\n")
    entry = doc(tmp_path, "README.md")
    assert entry["paths"] == [["core.py", 1], ["settings.toml", 1]]
    assert entry["names"] == []


def test_fenced_code_is_skipped_in_docs(tmp_path):
    write(tmp_path, "README.md", "```python\n`Ledger` [x](a.py)\n```\nThen `Entry`.\n")
    entry = doc(tmp_path, "README.md")
    assert entry["names"] == [["Entry", 4]]
    assert entry["paths"] == []


def test_a_line_with_the_marker_is_skipped_in_docs(tmp_path):
    write(tmp_path, "README.md", "`Ledger` <!-- atlasx: ignore -->\n`Entry`\n")
    assert doc(tmp_path, "README.md")["names"] == [["Entry", 2]]


def test_excluded_docs_are_not_read(tmp_path):
    write(tmp_path, "README.md", "`Ledger`\n")
    write(tmp_path, "drafts/idea.md", "`Ledger`\n")
    assert list(build(tmp_path, exclude=("drafts/*",)).index["docs"]) == ["README.md"]


# Keeping the index up to date


def test_an_unchanged_file_is_not_read_again(tmp_path):
    write(tmp_path, "app.py", "def run():\n    pass\n")
    build(tmp_path)
    again = build(tmp_path)
    assert again.read == []
    assert again.kept == 1
    assert not again.changed


def test_a_changed_file_is_read_again(tmp_path):
    write(tmp_path, "app.py", "def run():\n    pass\n")
    build(tmp_path)
    write(tmp_path, "app.py", "def start():\n    pass\n")
    again = build(tmp_path)
    assert again.read == ["app.py"]
    assert again.index["python"]["app.py"]["defines"] == [["start", "function", 1]]


def test_a_file_that_went_is_dropped(tmp_path):
    write(tmp_path, "app.py", "def run():\n    pass\n")
    write(tmp_path, "README.md", "`run`\n")
    build(tmp_path)
    (tmp_path / "app.py").unlink()
    (tmp_path / "README.md").unlink()
    again = build(tmp_path)
    assert again.dropped == ["app.py", "README.md"]
    assert again.index["python"] == {}
    assert again.index["docs"] == {}


def test_the_index_is_written_once_and_kept_out_of_git(tmp_path):
    write(tmp_path, "app.py", "def run():\n    pass\n")
    build(tmp_path)
    written = tmp_path / ".atlasx" / "index.json"
    assert json.loads(written.read_text(encoding="utf-8"))["python"]["app.py"]["defines"]
    assert (tmp_path / ".atlasx" / ".gitignore").read_text().splitlines()[-1] == "*"


def test_the_same_files_give_the_same_bytes(tmp_path):
    write(tmp_path, "b.py", "import os\ndef run():\n    pass\n")
    write(tmp_path, "a.py", "X = 1\n")
    write(tmp_path, "README.md", "`run` and [b](b.py)\n")
    build(tmp_path)
    first = (tmp_path / ".atlasx" / "index.json").read_bytes()
    shutil.rmtree(tmp_path / ".atlasx")
    build(tmp_path)
    assert (tmp_path / ".atlasx" / "index.json").read_bytes() == first
    assert b"\r" not in first


def test_an_index_of_another_format_is_read_again_from_scratch(tmp_path):
    write(tmp_path, "app.py", "def run():\n    pass\n")
    build(tmp_path)
    written = tmp_path / ".atlasx" / "index.json"
    old = json.loads(written.read_text(encoding="utf-8"))
    old["atlasx_index"] = 0
    written.write_text(json.dumps(old), encoding="utf-8")
    assert build(tmp_path).read == ["app.py"]


def test_a_damaged_index_is_read_again_from_scratch(tmp_path):
    write(tmp_path, "app.py", "def run():\n    pass\n")
    write(tmp_path, ".atlasx/index.json", "{not json")
    assert build(tmp_path).read == ["app.py"]


def test_the_index_can_be_written_elsewhere(tmp_path):
    write(tmp_path, "app.py", "def run():\n    pass\n")
    build(tmp_path, index="build/atlas.json")
    assert (tmp_path / "build" / "atlas.json").is_file()
    assert not (tmp_path / "build" / ".gitignore").exists()


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_files_git_ignores_are_not_read(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    write(tmp_path, ".gitignore", "generated/\n")
    write(tmp_path, "app.py", "def run():\n    pass\n")
    write(tmp_path, "generated/copy.py", "def run():\n    pass\n")
    assert list(build(tmp_path).index["python"]) == ["app.py"]


# The command


def test_index_says_what_it_read(tmp_path, capsys):
    write(tmp_path, "app.py", "def run():\n    pass\n")
    write(tmp_path, "broken.py", "def run(:\n")
    write(tmp_path, "README.md", "`run`\n")
    assert main(["index", "--root", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "2 Python files and 1 Markdown file (3 read, 0 unchanged, 0 gone)" in out
    assert "not read as Python: broken.py: line 1:" in out
    assert main(["index", "--root", str(tmp_path)]) == 0
    assert ".atlasx/index.json was up to date: 2 Python files" in capsys.readouterr().out


def test_index_check_finds_an_index_out_of_date_and_writes_nothing(tmp_path, capsys):
    write(tmp_path, "app.py", "def run():\n    pass\n")
    assert main(["index", "--root", str(tmp_path), "--check"]) == 1
    assert "out of date" in capsys.readouterr().err
    assert not (tmp_path / ".atlasx").exists()
    assert main(["index", "--root", str(tmp_path)]) == 0
    assert main(["index", "--root", str(tmp_path), "--check"]) == 0
    assert "is up to date" in capsys.readouterr().out


def test_index_reads_its_settings_from_pyproject(tmp_path, capsys):
    write(tmp_path, "app.py", "def run():\n    pass\n")
    write(tmp_path, "pyproject.toml", '[tool.atlasx]\nindex = "atlas.json"\n')
    assert main(["index", "--root", str(tmp_path)]) == 0
    assert (tmp_path / "atlas.json").is_file()


@pytest.mark.parametrize(
    ("config", "problem"),
    [
        ('[tool.atlasx]\nrecords = "logs/*"\n', "tool.atlasx.records must be a list of strings"),
        ("[tool.atlasx]\ntests = [1]\n", "tool.atlasx.tests must be a list of strings"),
        ("[tool.atlasx]\nindex = 3\n", "tool.atlasx.index must be a string"),
    ],
)
def test_invalid_atlas_settings_are_refused(tmp_path, capsys, config, problem):
    write(tmp_path, "pyproject.toml", config)
    assert main(["index", "--root", str(tmp_path)]) == 2
    assert problem in capsys.readouterr().err


def test_index_of_a_missing_folder_is_refused(tmp_path, capsys):
    assert main(["index", "--root", str(tmp_path / "nowhere")]) == 2
    assert "is not a folder" in capsys.readouterr().err


def test_the_index_is_written_in_sorted_order():
    entry = {"sha1": "0"}
    text = atlas.render({"docs": {}, "python": {"b.py": entry, "a.py": entry}})
    assert text.index('"a.py"') < text.index('"b.py"')


@pytest.mark.skipif(not hasattr(Path, "symlink_to"), reason="needs symbolic links")
def test_a_listed_file_that_cannot_be_read_is_left_out(tmp_path):
    write(tmp_path, "app.py", "def run():\n    pass\n")
    try:
        (tmp_path / "gone.py").symlink_to(tmp_path / "nowhere.py")
    except OSError:
        pytest.skip("cannot make a symbolic link here")
    assert list(build(tmp_path).index["python"]) == ["app.py"]
    # Nor is one that somebody wrote into the index by hand.
    index = tmp_path / atlas.DEFAULT_INDEX
    held = json.loads(index.read_text(encoding="utf-8"))
    held["python"]["gone.py"] = {"defines": []}
    index.write_text(json.dumps(held), encoding="utf-8")
    assert list(build(tmp_path).index["python"]) == ["app.py"]
