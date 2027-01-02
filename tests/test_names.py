import json
import shutil
import subprocess
from pathlib import Path

import pytest

from atlasx.check import DEFAULT_EXCLUDES
from atlasx.cli import main
from atlasx.names import RevisionError, about_the_past, check_names

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def write(root: Path, relative: str, text: str = "") -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def git(root: Path, *args: str) -> str:
    done = subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.com",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "init.defaultBranch=main",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def commit(root: Path) -> str:
    git(root, "add", "-A")
    git(root, "commit", "-q", "--allow-empty", "-m", "x")
    return git(root, "rev-parse", "HEAD")


def repository(root: Path, files: dict[str, str]) -> str:
    """A git repository at [root] holding [files], committed; its commit."""
    git(root, "init", "-q")
    for relative, text in files.items():
        write(root, relative, text)
    return commit(root)


def named(root: Path, since: str, excludes=DEFAULT_EXCLUDES) -> list[tuple[str, int, str, str]]:
    return [(f.doc, f.line, f.target, f.was_in) for f in check_names(root, since, excludes)]


APP = """\
TIMEOUT = 30


def refund(order):
    return order


class Ledger:
    def post(self, entry):
        return entry
"""


def test_a_renamed_function_a_doc_names_is_reported(tmp_path):
    base = repository(tmp_path, {"shop/app.py": APP, "README.md": "Call `refund()`.\n"})
    write(tmp_path, "shop/app.py", APP.replace("def refund", "def give_back"))
    commit(tmp_path)
    assert named(tmp_path, base) == [("README.md", 1, "refund", "shop/app.py")]


def test_each_way_of_writing_a_name_is_read(tmp_path):
    base = repository(tmp_path, {"shop/app.py": APP})
    write(
        tmp_path,
        "docs/guide.md",
        "`refund` `refund(order, now=True)` `@refund`\n"
        "`app.refund` `shop.app.refund` `shop.refund`\n"
        "`Ledger` `Ledger.post` `app.Ledger.post` `TIMEOUT` `app.TIMEOUT`\n",
    )
    write(tmp_path, "shop/app.py", "")
    commit(tmp_path)
    assert [(line, target) for _, line, target, _ in named(tmp_path, base)] == [
        (1, "refund"),
        (2, "app.refund"),
        (2, "shop.app.refund"),
        (2, "shop.refund"),
        (3, "Ledger"),
        (3, "Ledger.post"),
        (3, "app.Ledger.post"),
        (3, "TIMEOUT"),
        (3, "app.TIMEOUT"),
    ]


def test_a_name_twice_on_a_line_is_reported_once(tmp_path):
    base = repository(tmp_path, {"shop/app.py": APP})
    write(tmp_path, "README.md", "`refund` calls `refund()` again.\n")
    write(tmp_path, "shop/app.py", "")
    assert named(tmp_path, base) == [("README.md", 1, "refund", "shop/app.py")]


def test_a_deleted_file_takes_its_names(tmp_path):
    base = repository(tmp_path, {"shop/app.py": APP, "README.md": "`Ledger.post` and `refund`\n"})
    (tmp_path / "shop" / "app.py").unlink()
    assert [target for _, _, target, _ in named(tmp_path, base)] == ["Ledger.post", "refund"]


def test_names_that_were_never_in_the_code_are_not_reported(tmp_path):
    base = repository(tmp_path, {"shop/app.py": APP})
    write(
        tmp_path,
        "README.md",
        "Install `requests`, set `DEBUG`, open a `pathlib.Path`, run `pytest` and `npm install`.\n",
    )
    write(tmp_path, "shop/app.py", APP + "\n\ndef extra():\n    pass\n")
    commit(tmp_path)
    assert named(tmp_path, base) == []


def test_a_name_that_moved_to_another_file_is_not_reported(tmp_path):
    base = repository(tmp_path, {"shop/app.py": APP, "README.md": "`refund` and `Ledger.post`\n"})
    write(tmp_path, "shop/app.py", "TIMEOUT = 30\n")
    # Not yet added to git: still where the code is now.
    write(tmp_path, "shop/money.py", APP)
    assert named(tmp_path, base) == []


def test_a_name_still_imported_where_it_was_is_not_reported(tmp_path):
    base = repository(tmp_path, {"shop/app.py": APP, "README.md": "`app.refund`\n"})
    write(tmp_path, "shop/app.py", "from shop.payments import refund as refund\n")
    write(tmp_path, "shop/payments.py", "def give_back(order):\n    return order\n")
    commit(tmp_path)
    assert named(tmp_path, base) == []


def test_a_star_import_may_still_supply_the_name(tmp_path):
    base = repository(tmp_path, {"shop/app.py": APP, "README.md": "`app.refund`\n"})
    write(tmp_path, "shop/app.py", "from shop.elsewhere import *\n")
    assert named(tmp_path, base) == []


def test_a_module_getattr_may_still_supply_the_name(tmp_path):
    base = repository(tmp_path, {"shop/app.py": APP, "README.md": "`app.refund`\n"})
    write(tmp_path, "shop/app.py", "def __getattr__(name):\n    return name\n")
    assert named(tmp_path, base) == []


def test_a_changed_file_that_cannot_be_read_now_is_left_alone(tmp_path):
    base = repository(tmp_path, {"shop/app.py": APP, "README.md": "`app.refund`\n"})
    # Not Python that this Python can read, so it may still define the name.
    write(tmp_path, "shop/app.py", "def refund(order) -> broken syntax\n")
    assert named(tmp_path, base) == []


def test_a_file_elsewhere_that_cannot_be_read_still_counts_as_defining(tmp_path):
    base = repository(tmp_path, {"shop/app.py": APP, "README.md": "`refund`\n"})
    write(tmp_path, "shop/app.py", "")
    write(tmp_path, "legacy/old.py", "print 'py2'\ndef refund(order): pass\n")
    assert named(tmp_path, base) == []


def test_a_method_is_named_with_its_class(tmp_path):
    base = repository(tmp_path, {"shop/app.py": APP, "README.md": "`post` `Ledger.post`\n"})
    write(tmp_path, "shop/app.py", APP.replace("def post", "def record"))
    assert named(tmp_path, base) == [("README.md", 1, "Ledger.post", "shop/app.py")]


def test_a_member_went_with_its_class_though_another_class_has_one_called_so(tmp_path):
    base = repository(tmp_path, {"app.py": APP, "README.md": "`Ledger.post` posts an order.\n"})
    write(tmp_path, "app.py", "class Book:\n    def post(self): ...\n")
    assert named(tmp_path, base) == [("README.md", 1, "Ledger.post", "app.py")]
    write(tmp_path, "other.py", "class Ledger: ...\n")
    assert named(tmp_path, base) == []
    write(tmp_path, "other.py", "from books import Ledger\n")
    assert named(tmp_path, base) == []


def test_a_name_written_after_another_module_is_not_ours(tmp_path):
    base = repository(tmp_path, {"shop/v1/app.py": APP})
    write(tmp_path, "README.md", "`np.refund` `self.refund` `shop.refund` `shop.v1.refund`\n")
    write(tmp_path, "shop/v1/app.py", "")
    assert [target for _, _, target, _ in named(tmp_path, base)] == ["shop.v1.refund"]


def test_a_class_that_went_takes_its_attributes(tmp_path):
    base = repository(
        tmp_path, {"shop/app.py": APP, "README.md": "`Ledger.balance` `app.Ledger`\n"}
    )
    write(tmp_path, "shop/app.py", APP.replace("class Ledger", "class Book"))
    assert [target for _, _, target, _ in named(tmp_path, base)] == ["Ledger.balance", "app.Ledger"]


def test_an_attribute_of_a_function_that_went_is_not_taken_for_it(tmp_path):
    base = repository(tmp_path, {"shop/app.py": APP, "README.md": "`refund.cache_clear`\n"})
    write(tmp_path, "shop/app.py", "")
    assert named(tmp_path, base) == []


def test_python_s_own_names_and_script_only_names_are_not_counted(tmp_path):
    source = (
        '__version__ = "1"\n\n'
        "class Ledger:\n    def __init__(self):\n        pass\n\n"
        'if __name__ == "__main__":\n    args = None\n'
    )
    base = repository(tmp_path, {"shop/app.py": source})
    write(tmp_path, "README.md", "`__version__` `Ledger.__init__` `args`\n")
    write(tmp_path, "shop/app.py", "class Ledger:\n    pass\n")
    assert named(tmp_path, base) == []


def test_a_module_of_the_same_name_is_still_there(tmp_path):
    base = repository(tmp_path, {"shop/app.py": APP + "\n\ndef ledger():\n    pass\n"})
    write(tmp_path, "README.md", "`shop.ledger` holds the books.\n")
    write(tmp_path, "shop/app.py", APP)
    write(tmp_path, "shop/ledger.py", "BOOKS = []\n")
    assert named(tmp_path, base) == []


def test_a_package_the_code_imported_is_not_a_name_of_the_code(tmp_path):
    source = "try:\n    import brotli\nexcept ImportError:\n    brotli = None\n"
    base = repository(tmp_path, {"shop/codecs.py": source, "README.md": "Install `brotli`.\n"})
    write(tmp_path, "shop/codecs.py", "")
    assert named(tmp_path, base) == []


def test_code_blocks_ignored_lines_and_excluded_docs_are_skipped(tmp_path):
    base = repository(tmp_path, {"shop/app.py": APP})
    write(tmp_path, "README.md", "```\n`refund`\n```\n`refund` <!-- atlasx: ignore -->\n")
    write(tmp_path, "docs/style.md", "Write a name as ``the `refund` of app``.\n")
    # Skipped by the default excludes, as for paths.
    write(tmp_path, "archive/plan.md", "Call `refund`.\n")
    write(tmp_path, "shop/app.py", "")
    assert named(tmp_path, base) == []


def test_docs_about_the_past_are_not_read_for_names(tmp_path):
    base = repository(tmp_path, {"shop/app.py": APP})
    for doc in (
        "README.md",
        "docs/upgrade-guides.md",
        "docs/migration.md",
        "docs/Migrating_to_v2.md",
        "RELEASE_NOTES.md",
        "docs/release-notes/2.0.md",
        "docs/changes.md",
        "NEWS.md",
        "docs/whats_new.md",
        "docs/history.md",
    ):
        write(tmp_path, doc, "`refund` is removed.\n")
    write(tmp_path, "shop/app.py", "")
    assert named(tmp_path, base) == [("README.md", 1, "refund", "shop/app.py")]


def test_only_names_of_the_past_are_taken_for_the_past():
    assert about_the_past("docs/upgrade-guides.md")
    assert about_the_past("docs/Release Notes.md")
    assert about_the_past("docs/release-notes-js.md")
    assert about_the_past("changelogs/CHANGELOG-3.0.md")
    assert about_the_past("docs/breaking-changes.md")
    assert about_the_past(".changeset/brave-cats-sing.md")
    assert not about_the_past("docs/guide.md")
    assert not about_the_past("docs/no-breaking-changes-policy.md")
    assert not about_the_past("packages/changelog-tool/docs/use.md")
    assert not about_the_past("packages/changesets-cli/README.md")
    assert not about_the_past("docs/history-of-the-design.md")
    assert not about_the_past("docs/newsletter.md")
    assert not about_the_past("docs/exchanges.md")


def test_paths_are_still_checked_in_docs_about_the_past(tmp_path, capsys):
    base = repository(tmp_path, {"shop/app.py": APP})
    write(tmp_path, "docs/migration.md", "`refund` went; see [the guide](gone.md).\n")
    write(tmp_path, "shop/app.py", "")
    assert main(["check", "--root", str(tmp_path), "--since", base]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "docs/migration.md:1: docs/gone.md does not exist",
        "1 reference to a missing file in 1 of 1 Markdown file",
    ]


def test_a_doc_can_be_left_out_of_the_names_check_alone(tmp_path, capsys):
    base = repository(tmp_path, {"shop/app.py": APP})
    write(tmp_path, "pyproject.toml", '[tool.atlasx]\nnames-exclude = ["docs/api/*"]\n')
    write(tmp_path, "docs/api/ref.md", "`refund`, and [the guide](gone.md).\n")
    write(tmp_path, "docs/notes.md", "`refund`\n")
    write(tmp_path, "README.md", "`refund`\n")
    write(tmp_path, "shop/app.py", "")
    args = ["check", "--root", str(tmp_path), "--since", base, "--names-exclude", "notes.md"]
    assert main(args) == 1
    assert capsys.readouterr().out.splitlines() == [
        "README.md:1: refund is no longer defined (it was in shop/app.py)",
        "docs/api/ref.md:1: docs/api/gone.md does not exist",
        "1 reference to a missing file and 1 reference to a removed name in 2 of 3 Markdown files",
    ]


def test_a_names_exclude_that_is_not_a_list_of_globs_is_refused(tmp_path, capsys):
    repository(tmp_path, {"README.md": ""})
    write(tmp_path, "pyproject.toml", '[tool.atlasx]\nnames-exclude = "docs/*"\n')
    assert main(["check", "--root", str(tmp_path), "--since", "HEAD"]) == 2
    assert "tool.atlasx.names-exclude must be a list of strings" in capsys.readouterr().err


def test_names_are_compared_from_where_the_branches_meet(tmp_path):
    repository(tmp_path, {"shop/app.py": APP})
    git(tmp_path, "checkout", "-q", "-b", "work")
    git(tmp_path, "checkout", "-q", "main")
    write(tmp_path, "shop/app.py", APP + "\n\ndef added_on_main():\n    pass\n")
    write(tmp_path, "README.md", "`added_on_main`\n")
    commit(tmp_path)
    git(tmp_path, "checkout", "-q", "work")
    write(tmp_path, "README.md", "`added_on_main` is not on this branch.\n")
    commit(tmp_path)
    assert named(tmp_path, "main") == []


def test_changes_not_yet_committed_count(tmp_path):
    repository(tmp_path, {"shop/app.py": APP, "README.md": "`refund`\n"})
    write(tmp_path, "shop/app.py", "")
    assert named(tmp_path, "HEAD") == [("README.md", 1, "refund", "shop/app.py")]


def test_a_folder_inside_a_repository_can_be_checked(tmp_path):
    base = repository(tmp_path, {"site/shop/app.py": APP, "site/README.md": "`refund` `Ledger`\n"})
    write(tmp_path, "site/shop/app.py", "")
    # Moved out of the folder checked, and still in the repository.
    write(tmp_path, "tools/books.py", "class Ledger:\n    pass\n")
    assert named(tmp_path / "site", base) == [("README.md", 1, "refund", "shop/app.py")]


def test_a_revision_that_cannot_be_used_is_refused(tmp_path):
    with pytest.raises(RevisionError, match="needs a git repository"):
        check_names(tmp_path, "HEAD", DEFAULT_EXCLUDES)
    repository(tmp_path, {"README.md": ""})
    with pytest.raises(RevisionError, match="nowhere is not a commit"):
        check_names(tmp_path, "nowhere", DEFAULT_EXCLUDES)
    with pytest.raises(RevisionError, match="--output=x is not a commit"):
        check_names(tmp_path, "--output=x", DEFAULT_EXCLUDES)


def test_the_command_reports_names_after_paths_in_each_format(tmp_path, capsys):
    base = repository(tmp_path, {"shop/app.py": APP})
    write(tmp_path, "README.md", "See [x](gone.md) and `refund`.\n")
    write(tmp_path, "shop/app.py", "")
    args = ["check", "--root", str(tmp_path), "--since", base]
    assert main(args) == 1
    assert capsys.readouterr().out.splitlines() == [
        "README.md:1: gone.md does not exist",
        "README.md:1: refund is no longer defined (it was in shop/app.py)",
        "1 reference to a missing file and 1 reference to a removed name in 1 of 1 Markdown file",
    ]
    assert main([*args, "--format", "github"]) == 1
    assert capsys.readouterr().out.splitlines()[1] == (
        "::error file=README.md,line=1::refund is no longer defined (it was in shop/app.py)"
    )
    assert main([*args, "--json"]) == 1
    assert json.loads(capsys.readouterr().out)[1] == {
        "doc": "README.md",
        "line": 1,
        "target": "refund",
        "kind": "name",
        "was_in": "shop/app.py",
    }


def test_the_command_counts_names_alone_and_says_when_none_went(tmp_path, capsys):
    base = repository(tmp_path, {"shop/app.py": APP, "README.md": "`refund` `Ledger`\n"})
    args = ["check", "--root", str(tmp_path), "--since", base]
    assert main(args) == 0
    assert capsys.readouterr().out.splitlines() == [
        "No references to missing files or removed names in 1 Markdown file"
    ]
    write(tmp_path, "shop/app.py", "")
    assert main(args) == 1
    assert capsys.readouterr().out.splitlines()[-1] == (
        "2 references to removed names in 1 of 1 Markdown file"
    )


def test_the_command_refuses_a_revision_it_cannot_use(tmp_path, capsys):
    repository(tmp_path, {"README.md": ""})
    assert main(["check", "--root", str(tmp_path), "--since", "nowhere"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "atlasx: nowhere is not a commit in this repository\n"
