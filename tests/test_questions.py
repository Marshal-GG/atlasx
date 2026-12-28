"""The questions the atlas answers, asked of small repositories built for each test."""

import json
from pathlib import Path

import pytest

from atlasx import atlas, questions
from atlasx.cli import main


def write(root: Path, files: dict[str, str]) -> Path:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def known(root: Path, **settings) -> questions.Atlas:
    chosen = atlas.Settings(**settings)
    return questions.Atlas(atlas.refresh(root, chosen).index, chosen)


def places(answer: questions.Answer) -> list[tuple[str, int | None]]:
    return [(row["file"], row["line"]) for row in answer.rows]


def files_of(answer: questions.Answer) -> list[str]:
    return sorted({row["file"] for row in answer.rows})


CORE = "class Tree:\n    def exists(self):\n        pass\n    def size(self):\n        pass\n"


# Which module each file is, and which file an import reaches


def test_a_module_is_named_from_the_first_folder_that_is_not_a_package(tmp_path):
    write(tmp_path, {"src/pkg/__init__.py": "", "src/pkg/core.py": CORE})
    assert known(tmp_path).modules["src/pkg/core.py"] == "pkg.core"


def test_python_roots_say_where_imports_start(tmp_path):
    write(tmp_path, {"lib/pkg/core.py": CORE})
    assert known(tmp_path).modules["lib/pkg/core.py"] == "core"
    assert known(tmp_path, python_roots=("lib",)).modules["lib/pkg/core.py"] == "pkg.core"


def test_an_import_reaches_a_package_without_an_init_file(tmp_path):
    write(
        tmp_path,
        {"store/db.py": "def connect():\n    pass\n", "main.py": "import store.db\n"},
    )
    assert [edge.target for edge in known(tmp_path).edges] == ["store/db.py"]


def test_relative_imports_reach_their_files(tmp_path):
    write(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/base.py": "class Thing:\n    pass\n",
            "pkg/sub/__init__.py": "",
            "pkg/sub/core.py": CORE,
            "pkg/sub/app.py": (
                "from . import core\nfrom .core import Tree\nfrom ..base import Thing\n"
            ),
        },
    )
    edges = [(edge.target, edge.names) for edge in known(tmp_path).edges]
    assert edges == [
        ("pkg/sub/__init__.py", ()),
        ("pkg/sub/core.py", ()),
        ("pkg/sub/core.py", ("Tree",)),
        ("pkg/base.py", ("Thing",)),
    ]


def test_importing_a_module_from_its_package_reaches_both(tmp_path):
    write(
        tmp_path,
        {"pkg/__init__.py": "", "pkg/core.py": CORE, "app.py": "from pkg import core, VERSION\n"},
    )
    edges = [(edge.target, edge.names) for edge in known(tmp_path).edges]
    assert edges == [("pkg/__init__.py", ("VERSION",)), ("pkg/core.py", ())]


def test_an_import_two_files_could_satisfy_is_left_out(tmp_path):
    write(
        tmp_path,
        {
            "one/helpers.py": "def run():\n    pass\n",
            "two/helpers.py": "def run():\n    pass\n",
            "three/app.py": "import helpers\n",
        },
    )
    assert known(tmp_path).edges == []


def test_a_module_in_another_import_folder_is_found_when_only_one_has_it(tmp_path):
    write(
        tmp_path,
        {
            "src/pkg/__init__.py": "",
            "src/pkg/core.py": CORE,
            "tests/test_core.py": "from pkg.core import Tree\n",
        },
    )
    assert [edge.target for edge in known(tmp_path).edges] == ["src/pkg/core.py"]


def test_the_standard_library_is_not_looked_for_in_other_folders(tmp_path):
    write(tmp_path, {"tools/json.py": "def dump():\n    pass\n", "app.py": "import json\n"})
    assert known(tmp_path).edges == []


# find


def test_find_gives_each_definition_and_module_with_its_line(tmp_path):
    write(tmp_path, {"pkg/__init__.py": "", "pkg/tree.py": CORE})
    found = questions.find(known(tmp_path), "Tree")
    assert places(found) == [("pkg/tree.py", 1)]
    assert found.rows[0]["what"] == "class Tree"
    found = questions.find(known(tmp_path), "tree")
    assert found.rows == [{"file": "pkg/tree.py", "line": None, "what": "module pkg.tree"}]


def test_find_matches_a_method_by_its_own_name_or_with_its_class(tmp_path):
    write(tmp_path, {"pkg/__init__.py": "", "pkg/core.py": CORE})
    for name in ("exists", "Tree.exists", "pkg.core.Tree.exists", "core.Tree.exists()"):
        assert places(questions.find(known(tmp_path), name)) == [("pkg/core.py", 2)], name


def test_find_needs_the_right_module_before_a_name(tmp_path):
    write(tmp_path, {"pkg/__init__.py": "", "pkg/core.py": CORE})
    answer = questions.find(known(tmp_path), "numpy.Tree")
    assert not answer.known
    assert answer.rows == []


def test_find_offers_close_names_when_nothing_matches(tmp_path):
    write(tmp_path, {"core.py": CORE})
    answer = questions.find(known(tmp_path), "Tre")
    assert not answer.known
    assert "Did you mean Tree?" in answer.summary


def test_find_takes_a_path_or_the_end_of_one(tmp_path):
    write(tmp_path, {"a/core.py": CORE, "b/core.py": CORE, "b/only.py": ""})
    assert files_of(questions.find(known(tmp_path), "a/core.py")) == ["a/core.py"]
    assert files_of(questions.find(known(tmp_path), "only.py")) == ["b/only.py"]
    assert files_of(questions.find(known(tmp_path), "core.py")) == ["a/core.py", "b/core.py"]
    assert files_of(questions.find(known(tmp_path), "b/core.py")) == ["b/core.py"]
    assert files_of(questions.find(known(tmp_path), "re.py")) == []


def test_find_says_when_a_name_is_defined_in_more_than_one_file(tmp_path):
    write(tmp_path, {"a.py": "def run():\n    pass\n", "b.py": "def run():\n    pass\n"})
    assert "defined in more than one file" in questions.find(known(tmp_path), "run").note


def test_find_names_the_files_it_could_not_read(tmp_path):
    write(tmp_path, {"core.py": CORE, "broken.py": "def (:\n"})
    note = questions.find(known(tmp_path), "Tree").note
    assert "1 Python file(s) could not be read" in note
    assert "broken.py" in note


# dependents


def test_dependents_of_a_module_are_the_files_that_import_it(tmp_path):
    write(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/core.py": CORE,
            "app.py": "import pkg.core\n",
            "cli.py": "from pkg.core import Tree\n",
            "other.py": "import os\n",
        },
    )
    answer = questions.dependents(known(tmp_path), "pkg.core")
    assert places(answer) == [("app.py", 1), ("cli.py", 1)]
    assert answer.summary.startswith("pkg.core: 2 files depend on it")


def test_dependents_of_a_name_import_it_or_import_its_module_and_use_it(tmp_path):
    write(
        tmp_path,
        {
            "core.py": CORE + "def helper():\n    pass\n",
            "named.py": "from core import Tree\n",
            "uses.py": "import core\nx = core.Tree()\n",
            "alias.py": "import core as c\nx = c.Tree()\n",
            "other.py": "import core\ncore.helper()\n",
            "elsewhere.py": "import core\nfrom shapes import Tree\nTree()\ncore.helper()\n",
        },
    )
    answer = questions.dependents(known(tmp_path), "Tree")
    assert files_of(answer) == ["alias.py", "named.py", "uses.py"]


def test_dependents_follow_a_name_through_the_package_that_imports_it(tmp_path):
    write(
        tmp_path,
        {
            "pkg/__init__.py": "from .core import Tree\n",
            "pkg/core.py": CORE,
            "app.py": "from pkg import Tree\n",
            "cli.py": "import pkg\npkg.Tree()\n",
        },
    )
    answer = questions.dependents(known(tmp_path), "pkg.core.Tree")
    assert files_of(answer) == ["app.py", "cli.py", "pkg/__init__.py"]
    assert "(which has it from pkg.core)" in answer.rows[0]["what"]


def test_a_star_import_takes_only_what_all_lists(tmp_path):
    write(
        tmp_path,
        {
            "core.py": CORE + "def _hidden():\n    pass\n",
            "shapes.py": "__all__ = ['Circle']\nfrom core import Tree\nclass Circle:\n    pass\n",
            "everything.py": "from core import *\n",
            "listed.py": "from shapes import *\n",
        },
    )
    assert files_of(questions.dependents(known(tmp_path), "Tree")) == ["everything.py", "shapes.py"]
    assert files_of(questions.dependents(known(tmp_path), "_hidden")) == []


def test_dependents_of_a_method_must_use_its_name(tmp_path):
    write(
        tmp_path,
        {
            "core.py": CORE,
            "checks.py": "from core import Tree\nTree().exists()\n",
            "sizes.py": "from core import Tree\nTree().size()\n",
        },
    )
    assert files_of(questions.dependents(known(tmp_path), "Tree.exists")) == ["checks.py"]


LEDGER = "class Ledger:\n    total = 0\n    def post(self):\n        self.post()\n"


def said_of_others(root: Path, name: str, ask=questions.dependents) -> list[str]:
    """What the answer says of the files that may use [name]."""
    return [line for line in (ask(known(root), name).note or "").split("\n") if "may mean" in line]


def test_dependents_of_a_method_name_the_files_that_may_mean_it(tmp_path):
    write(
        tmp_path,
        {
            "core.py": LEDGER,
            "app.py": "from core import Ledger\nLedger().post()\n",
            "one.py": "def run(book):\n    book.post()\n    book.repost()\n",
            "sub/two.py": "def run(books):\n    books.first.post()\n",
            "post.py": "def repost():\n    repost()\n",
            "mail.py": "from letters import Ledger\nLedger().post()\nx = Ledger()\nx.post()\n",
            "web.js": "export function run(book) { book.post(); }\n",
        },
    )
    assert files_of(questions.dependents(known(tmp_path), "Ledger.post")) == ["app.py", "core.py"]
    said = "2 more files use a .post without naming Ledger, and may mean this one: "
    assert said_of_others(tmp_path, "Ledger.post") == [f"{said}one.py and sub/two.py."]
    assert said_of_others(tmp_path, "Ledger") == said_of_others(tmp_path, "core.py") == []
    assert said_of_others(tmp_path, "Ledger.total") == said_of_others(tmp_path, "repost") == []


@pytest.mark.parametrize(
    "other", ["class Letter:\n    def post(self):\n        pass\n", "def post():\n    pass\n"]
)
def test_nothing_is_said_of_a_method_when_something_else_is_called_so(tmp_path, other):
    use = "def run(book):\n    book.post()\n"
    write(tmp_path, {"core.py": LEDGER, "a.py": use})
    assert len(said_of_others(tmp_path, "Ledger.post")) == 1
    write(tmp_path, {"mail.py": other})
    assert said_of_others(tmp_path, "Ledger.post") == []


def test_five_of_the_files_that_may_mean_a_method_are_named(tmp_path):
    use = "def run(book):\n    book.post()\n"
    write(tmp_path, {"core.py": LEDGER} | {f"{name}.py": use for name in "abcde"})
    assert said_of_others(tmp_path, "Ledger.post")[0].endswith(
        "one: a.py, b.py, c.py, d.py and e.py."
    )
    write(tmp_path, {"f.py": use, "g.py": use})
    assert said_of_others(tmp_path, "Ledger.post")[0].endswith(
        "one: a.py, b.py, c.py, d.py, e.py and 2 more."
    )


def test_only_tests_are_named_where_tests_are_asked_for(tmp_path):
    use = "def run(book):\n    book.post()\n"
    write(tmp_path, {"core.py": LEDGER, "a.py": use, "tests/test_a.py": use})
    assert said_of_others(tmp_path, "Ledger.post", questions.tests) == [
        "1 more test file uses a .post without naming Ledger, and may mean this one: "
        "tests/test_a.py."
    ]


def test_dependents_include_a_use_in_the_name_s_own_file(tmp_path):
    write(tmp_path, {"core.py": "def helper():\n    pass\ndef run():\n    helper()\n"})
    answer = questions.dependents(known(tmp_path), "helper")
    assert answer.rows == [{"file": "core.py", "line": None, "what": "uses it in its own file"}]


def test_dependents_of_something_unknown_are_not_none(tmp_path):
    write(tmp_path, {"core.py": CORE})
    answer = questions.dependents(known(tmp_path), "Missing")
    assert not answer.known
    assert "is not a file, module or name" in answer.summary


def test_dependents_say_which_thing_a_row_is_about_when_a_name_means_two(tmp_path):
    write(
        tmp_path,
        {"core.py": "def core():\n    pass\n", "app.py": "from core import core\n"},
    )
    answer = questions.dependents(known(tmp_path), "core")
    assert [row["what"] for row in answer.rows] == [
        "module core: imports core",
        "function core: imports core from core",
    ]


# docs


def test_docs_cite_a_file_by_its_path_or_a_file_name_no_other_file_has(tmp_path):
    write(
        tmp_path,
        {
            "pkg/core.py": CORE,
            "pkg/only.py": "",
            "other/core.py": "",
            "README.md": "See [core](pkg/core.py).\n",
            "docs/a.md": "Edit `only.py`.\n",
            "docs/b.md": "Edit `core.py`.\n",
        },
    )
    assert files_of(questions.docs(known(tmp_path), "pkg/core.py")) == ["README.md"]
    assert files_of(questions.docs(known(tmp_path), "pkg/only.py")) == ["docs/a.md"]


def test_docs_cite_a_name_written_as_code(tmp_path):
    write(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/core.py": CORE,
            "a.md": "Call `Tree.exists()`.\n",
            "b.md": "Read `pkg.core.Tree`.\n",
            "c.md": "Call `exists()`, `np.Tree` or Tree in prose.\n",
            "d.md": "Read `pkg.core`.\n",
        },
    )
    assert files_of(questions.docs(known(tmp_path), "Tree.exists")) == ["a.md"]
    assert files_of(questions.docs(known(tmp_path), "Tree")) == ["a.md", "b.md"]
    assert files_of(questions.docs(known(tmp_path), "pkg.core")) == ["d.md"]


def test_docs_keep_records_of_the_past_apart(tmp_path):
    write(
        tmp_path,
        {
            "core.py": CORE,
            "README.md": "`Tree`\n",
            "CHANGELOG.md": "`Tree`\n",
            "docs/upgrade-guide.md": "`Tree`\n",
            "notes/2025.md": "`Tree`\n",
        },
    )
    answer = questions.docs(known(tmp_path, records=("notes/*",)), "Tree")
    assert answer.summary == "Tree: 1 live doc mentions it, and 3 records of the past"
    assert [(row["file"], row["what"]) for row in answer.rows] == [
        ("README.md", ""),
        ("CHANGELOG.md", "record of the past, not to edit"),
        ("docs/upgrade-guide.md", "record of the past, not to edit"),
        ("notes/2025.md", "record of the past, not to edit"),
    ]


def test_docs_list_every_line_of_a_doc_that_mentions_it(tmp_path):
    write(tmp_path, {"core.py": CORE, "README.md": "`Tree`\n\nAnd `Tree` again.\n"})
    answer = questions.docs(known(tmp_path), "Tree")
    assert answer.rows == [{"file": "README.md", "line": 1, "what": "line 1, 3"}]


def test_a_doc_naming_its_own_path_does_not_mention_itself(tmp_path):
    write(tmp_path, {"docs/guide.md": "This is `docs/guide.md`.\n"})
    assert questions.docs(known(tmp_path), "docs/guide.md").rows == []


# tests


def test_tests_are_the_test_files_that_depend_on_it(tmp_path):
    write(
        tmp_path,
        {
            "core.py": CORE,
            "app.py": "from core import Tree\n",
            "tests/test_core.py": (
                "from core import Tree\ndef test_one():\n    Tree()\n"
                "class TestTree:\n    def test_two(self):\n        pass\n"
            ),
            "checks/core_check.py": "from core import Tree\n",
        },
    )
    answer = questions.tests(known(tmp_path), "Tree")
    assert answer.rows == [
        {"file": "tests/test_core.py", "line": 1, "what": "2 tests; imports Tree from core"}
    ]
    configured = questions.tests(known(tmp_path, tests=("checks/*",)), "Tree")
    assert files_of(configured) == ["checks/core_check.py", "tests/test_core.py"]


@pytest.mark.parametrize("name", ["test_core.py", "core_test.py", "conftest.py", "test/x.py"])
def test_test_files_are_known_by_their_name_or_folder(tmp_path, name):
    write(tmp_path, {"core.py": CORE, name: "from core import Tree\n"})
    assert files_of(questions.tests(known(tmp_path), "Tree")) == [name]


# duplicates


def test_duplicates_are_functions_and_classes_defined_in_two_files(tmp_path):
    write(
        tmp_path,
        {
            "a.py": "def format_size():\n    pass\nclass Tree:\n    def run(self):\n        pass\n",
            "b.py": "def format_size():\n    pass\nclass Tree:\n    def run(self):\n        pass\n",
            "c.py": "def format_size():\n    pass\nLIMIT = 1\n",
            "d.py": "LIMIT = 2\ndef _(x):\n    pass\n",
            "e.py": "def _(x):\n    pass\n",
            "tests/test_a.py": "def format_size():\n    pass\n",
        },
    )
    answer = questions.duplicates(known(tmp_path))
    assert [(row["file"], row["what"]) for row in answer.rows] == [
        ("a.py", "function format_size (3 files)"),
        ("b.py", "function format_size (3 files)"),
        ("c.py", "function format_size (3 files)"),
        ("a.py", "class Tree (2 files)"),
        ("b.py", "class Tree (2 files)"),
    ]
    assert answer.summary == "2 names defined in more than one file"
    narrowed = questions.duplicates(known(tmp_path), "SIZE")
    assert narrowed.summary == "1 name matching SIZE defined in more than one file"


def test_overloads_in_one_file_are_one_row(tmp_path):
    overloads = "def run():\n    pass\ndef run():\n    pass\n"
    write(tmp_path, {"a.py": overloads, "b.py": overloads})
    assert places(questions.duplicates(known(tmp_path))) == [("a.py", 1), ("b.py", 1)]


def test_two_definitions_in_one_file_are_not_duplicates(tmp_path):
    write(
        tmp_path,
        {
            "a.py": (
                "try:\n    def run():\n        pass\nexcept Exception:\n"
                "    def run():\n        pass\n"
            )
        },
    )
    assert questions.duplicates(known(tmp_path)).rows == []


# The commands


def test_a_question_on_the_command_line_brings_the_atlas_up_to_date(tmp_path, capsys):
    write(tmp_path, {"core.py": CORE})
    assert main(["find", "Tree", "--root", str(tmp_path)]) == 0
    write(tmp_path, {"core.py": "class Forest:\n    pass\n"})
    assert main(["find", "Tree", "--root", str(tmp_path)]) == 1
    assert main(["find", "Forest", "--root", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "core.py:1  class Forest" in out


def test_a_question_can_answer_in_json(tmp_path, capsys):
    write(tmp_path, {"core.py": CORE, "app.py": "from core import Tree\n"})
    assert main(["dependents", "Tree", "--root", str(tmp_path), "--json"]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["question"] == "dependents"
    assert answer["rows"] == [{"file": "app.py", "line": 1, "what": "imports Tree from core"}]


def test_duplicates_on_the_command_line_need_no_name(tmp_path, capsys):
    write(tmp_path, {"a.py": "def run():\n    pass\n", "b.py": "def run():\n    pass\n"})
    assert main(["duplicates", "--root", str(tmp_path)]) == 0
    assert "1 name defined in more than one file" in capsys.readouterr().out


def test_a_question_is_answered_when_the_index_cannot_be_written(tmp_path, capsys):
    write(tmp_path, {"core.py": CORE})
    (tmp_path / "taken").mkdir()
    assert main(["find", "Tree", "--root", str(tmp_path), "--index", "taken"]) == 0
    assert "core.py:1  class Tree" in capsys.readouterr().out


def test_a_question_with_bad_settings_is_refused(tmp_path, capsys):
    write(tmp_path, {"pyproject.toml": "[tool.atlasx]\nrecords = 1\n"})
    assert main(["docs", "Tree", "--root", str(tmp_path)]) == 2
    assert "tool.atlasx.records must be a list of strings" in capsys.readouterr().err
