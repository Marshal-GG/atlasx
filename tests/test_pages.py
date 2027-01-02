import json
import shutil
import subprocess
from pathlib import Path

import pytest

from atlasx.cli import main
from atlasx.names import RevisionError
from atlasx.pages import Pages, Settings, _log, excuse_in, marked

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")

PAGE = "# Refunds\n\n<!-- atlasx: describes src/refunds.py -->\n\nHow a refund is made.\n"


def write(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def git(root: Path, *args: str) -> str:
    settings = ("user.name=t", "user.email=t@example.com", "commit.gpgsign=false")
    given = [part for setting in settings for part in ("-c", setting)]
    done = subprocess.run(
        ["git", "-C", str(root), *given, *args], check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def commit(root: Path, files: dict[str, str] | None = None, message: str = "x") -> str:
    write(root, files or {})
    git(root, "add", "-A")
    git(root, "commit", "-q", "--allow-empty", "-m", message)
    return git(root, "rev-parse", "HEAD")


def a_while_ago(root: Path) -> None:
    """Make the last commit one of a while ago, as the one before a commit is.

    A commit made in the same second looks the same to a hook as the last one made again.
    """
    git(root, "commit", "-q", "--no-verify", "--amend", "--no-edit", "--date", "2026-12-01T10:00Z")


def repository(root: Path, files: dict[str, str]) -> str:
    """A git repository at [root] holding [files], committed; its commit."""
    git(root, "init", "-q", "-b", "main")
    return commit(root, files)


def late(root: Path, **options) -> list[tuple[str, str]]:
    """``(page, file)`` for each file that changed without its page."""
    return [(each.doc, each.target) for each in Pages(root).compare(**options).findings]


def without_page(root: Path, **settings) -> list[str]:
    return [each.target for each in Pages(root, Settings(**settings)).undescribed()]


# What a page says it describes


def test_the_paths_in_a_marker_are_read_with_their_lines():
    text = (
        "# A\n<!-- atlasx: describes a.py b/ -->\n\n"
        '<!-- atlasx: describes\n  c.py\n  "d e.py"\n-->\nWords.\n'
    )
    assert marked(text) == [("a.py", 2), ("b/", 2), ("c.py", 5), ("d e.py", 6)]


def test_a_marker_written_as_code_is_an_example():
    text = (
        "`<!-- atlasx: describes a.py -->`\n\n```md\n<!-- atlasx: describes b.py -->\n```\n"
        "<!-- atlasx: describes c.py -->\n"
    )
    assert marked(text) == [("c.py", 6)]


def test_a_path_that_is_not_there_is_reported(tmp_path, capsys):
    write(
        tmp_path,
        {
            "docs/a.md": "<!-- atlasx: describes\nsrc/app.py\nsrc/gone.py\nsrc/*.rs\nold/\n"
            "../../out.py\n-->\n",
            "src/app.py": "",
        },
    )
    assert main(["check", "--root", str(tmp_path)]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "docs/a.md:3: src/gone.py does not exist",
        "docs/a.md:4: no file matches src/*.rs",
        "docs/a.md:5: old does not exist",
        "docs/a.md:6: ../../out.py does not exist",
        "4 references to missing files in 1 of 1 Markdown file",
    ]


def test_a_path_starting_with_a_dot_is_read_from_the_page(tmp_path):
    write(tmp_path, {"pkg/README.md": "<!-- atlasx: describes ./app.py -->\n", "pkg/app.py": ""})
    known = Pages(tmp_path)
    assert known.missing() == []
    assert known.by_page() == {"pkg/README.md": ["pkg/app.py"]}


def test_a_folder_describes_its_code_and_nothing_else(tmp_path):
    write(
        tmp_path,
        {
            "docs/a.md": "<!-- atlasx: describes src/ -->\n",
            "src/app.py": "",
            "src/deep/er.ts": "",
            "src/README.md": "",
            "src/logo.png": "",
            "src/test_app.py": "",
            "src/tests/helper.py": "",
            "src/AppTest.kt": "",
            "src/app.spec.ts": "",
            "src/api.g.dart": "// GENERATED CODE - DO NOT MODIFY BY HAND\n",
            "other.py": "",
        },
    )
    assert Pages(tmp_path).by_page() == {"docs/a.md": ["src/app.py", "src/deep/er.ts"]}


def test_any_file_is_described_by_its_own_path(tmp_path):
    write(
        tmp_path,
        {
            "docs/a.md": "<!-- atlasx: describes action.yml tests/test_app.py -->\n",
            "action.yml": "",
            "tests/test_app.py": "",
        },
    )
    assert Pages(tmp_path).by_page() == {"docs/a.md": ["action.yml", "tests/test_app.py"]}


def test_one_star_stays_in_a_folder_and_two_do_not(tmp_path):
    files = {"src/a.py": "", "src/b/c.py": "", "src/b/d/e.py": "", "src/b/f.js": ""}
    write(tmp_path, {**files, "docs/a.md": "<!-- atlasx: describes src/*.py -->\n"})
    assert Pages(tmp_path).by_page() == {"docs/a.md": ["src/a.py"]}
    write(tmp_path, {"docs/a.md": "<!-- atlasx: describes src/**/*.py -->\n"})
    assert Pages(tmp_path).by_page() == {"docs/a.md": ["src/a.py", "src/b/c.py", "src/b/d/e.py"]}


def test_a_bracket_in_a_name_is_only_a_bracket(tmp_path):
    write(
        tmp_path,
        {
            "docs/a.md": "<!-- atlasx: describes app/[id]/*.tsx -->\n",
            "app/[id]/page.tsx": "",
            "app/i/page.tsx": "",
        },
    )
    assert Pages(tmp_path).by_page() == {"docs/a.md": ["app/[id]/page.tsx"]}


def test_the_closest_page_comes_first(tmp_path):
    write(
        tmp_path,
        {
            "docs/a_all.md": "<!-- atlasx: describes . -->\n",
            "docs/b_shop.md": "<!-- atlasx: describes src/shop/ -->\n",
            "docs/c_refunds.md": "<!-- atlasx: describes src/shop/refunds.py -->\n",
            "src/shop/refunds.py": "",
        },
    )
    write(tmp_path, {"docs/d_python.md": "<!-- atlasx: describes src/**/*.py -->\n"})
    write(tmp_path, {"docs/e_these.md": "<!-- atlasx: describes src/shop/*.py -->\n"})
    said = [each.doc for each in Pages(tmp_path).describing("src/shop/refunds.py")]
    assert said == [
        "docs/c_refunds.md",
        "docs/e_these.md",
        "docs/b_shop.md",
        "docs/d_python.md",
        "docs/a_all.md",
    ]


# Code that no page describes


def test_code_without_a_page_is_listed(tmp_path):
    write(
        tmp_path,
        {
            "docs/a.md": PAGE,
            "src/refunds.py": "",
            "src/tax.py": "",
            "src/tax_test.go": "",
            "src/types.d.ts": "",
            "src/packed.min.js": "",
            "src/made.pb.go": "// Code generated by protoc-gen-go. DO NOT EDIT.\n",
            "scripts/run.sh": "",
            "style.css": "",
        },
    )
    assert without_page(tmp_path) == ["scripts/run.sh", "src/tax.py"]
    assert without_page(tmp_path, pages_exclude=("scripts/*",)) == ["src/tax.py"]
    assert without_page(tmp_path, code=("*.css",)) == ["scripts/run.sh", "src/tax.py", "style.css"]
    assert without_page(tmp_path, tests=("scripts/*",)) == ["src/tax.py"]


def test_the_check_reports_code_without_a_page_when_asked(tmp_path, capsys):
    write(tmp_path, {"docs/a.md": PAGE, "src/refunds.py": "", "src/tax.py": ""})
    assert main(["check", "--root", str(tmp_path)]) == 0
    assert "page" not in capsys.readouterr().out
    assert main(["check", "--pages", "--root", str(tmp_path)]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "src/tax.py:1: no page describes this file",
        "No references to missing files in 1 Markdown file",
        "1 of 2 code files has no page",
    ]
    write(tmp_path, {"atlasx.toml": "pages = true\n"})
    assert main(["check", "--root", str(tmp_path)]) == 1
    write(tmp_path, {"atlasx.toml": 'pages = true\npages-exclude = ["src/tax.py"]\n'})
    capsys.readouterr()
    assert main(["check", "--root", str(tmp_path)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "No code file without a page, of 1 code file"


# A change to code without its page


@needs_git
def test_code_that_changed_without_its_page_is_reported(tmp_path):
    base = repository(tmp_path, {"docs/a.md": PAGE, "src/refunds.py": "a = 1\n", "src/tax.py": ""})
    commit(tmp_path, {"src/refunds.py": "a = 2\n", "src/tax.py": "b = 1\n"})
    assert late(tmp_path, since=base) == [("docs/a.md", "src/refunds.py")]
    commit(tmp_path, {"docs/a.md": PAGE + "It is made at once.\n"})
    assert late(tmp_path, since=base) == []


@needs_git
def test_a_change_that_is_not_committed_counts(tmp_path):
    base = repository(tmp_path, {"docs/a.md": PAGE, "src/refunds.py": "a = 1\n"})
    write(tmp_path, {"src/refunds.py": "a = 2\n"})
    assert late(tmp_path, since=base) == [("docs/a.md", "src/refunds.py")]
    write(tmp_path, {"docs/a.md": PAGE + "It is made at once.\n"})
    assert late(tmp_path, since=base) == []


@needs_git
def test_changing_only_what_a_page_says_it_describes_is_no_change_to_the_page(tmp_path):
    base = repository(tmp_path, {"docs/a.md": PAGE, "src/refunds.py": "a = 1\n", "src/tax.py": ""})
    more = PAGE.replace("src/refunds.py -->", "src/refunds.py\n\nsrc/tax.py -->")
    commit(tmp_path, {"docs/a.md": more, "src/refunds.py": "a = 2\n"})
    assert late(tmp_path, since=base) == [("docs/a.md", "src/refunds.py")]


@needs_git
def test_the_closest_page_has_to_change(tmp_path):
    whole = "<!-- atlasx: describes src/ -->\nThe whole.\n"
    base = repository(
        tmp_path,
        {"docs/a.md": PAGE, "docs/b.md": whole, "src/refunds.py": "a = 1\n", "src/tax.py": ""},
    )
    commit(tmp_path, {"src/refunds.py": "a = 2\n", "docs/b.md": whole + "More.\n"})
    assert late(tmp_path, since=base) == [("docs/a.md", "src/refunds.py")]
    assert [each.doc for each in Pages(tmp_path).stale()] == ["docs/a.md"]
    commit(tmp_path, {"docs/a.md": PAGE + "It is made at once.\n", "src/tax.py": "b = 1\n"})
    assert late(tmp_path, since=base) == []


@needs_git
def test_one_of_several_pages_is_enough(tmp_path):
    other = PAGE + "And why.\n"
    base = repository(
        tmp_path, {"docs/a.md": PAGE, "docs/b.md": other, "src/refunds.py": "a = 1\n"}
    )
    commit(tmp_path, {"src/refunds.py": "a = 2\n"})
    finding = Pages(tmp_path).compare(since=base).findings[0]
    assert (finding.doc, finding.also) == ("docs/a.md", ("docs/b.md",))
    commit(tmp_path, {"docs/b.md": other + "More.\n"})
    assert late(tmp_path, since=base) == []


@needs_git
def test_a_file_added_to_or_taken_from_a_folder_changes_what_its_page_describes(tmp_path):
    page = "<!-- atlasx: describes src/ -->\nThe whole.\n"
    base = repository(
        tmp_path,
        {
            "docs/a.md": page,
            "src/old.py": "a = 1\n",
            "src/made.py": "# Generated file. Do not edit.\n",
            "src/test_old.py": "",
        },
    )
    write(tmp_path, {"src/new.py": "b = 1\n"})
    for gone in ("src/old.py", "src/made.py", "src/test_old.py"):
        (tmp_path / gone).unlink()
    commit(tmp_path)
    assert late(tmp_path, since=base) == [("docs/a.md", "src/new.py"), ("docs/a.md", "src/old.py")]


@needs_git
def test_a_described_file_that_went_is_reported_once_as_missing(tmp_path, capsys):
    base = repository(tmp_path, {"docs/a.md": PAGE, "src/refunds.py": "a = 1\n"})
    (tmp_path / "src/refunds.py").unlink()
    commit(tmp_path)
    assert main(["check", "--since", base, "--root", str(tmp_path)]) == 1
    assert capsys.readouterr().out.splitlines()[:-2] == [
        "docs/a.md:3: src/refunds.py does not exist"
    ]


@needs_git
def test_a_folder_inside_the_repository_can_be_the_root(tmp_path):
    base = repository(tmp_path, {"sub/docs/a.md": PAGE, "sub/src/refunds.py": "a = 1\n"})
    commit(tmp_path, {"sub/src/refunds.py": "a = 2\n"})
    assert late(tmp_path / "sub", since=base) == [("docs/a.md", "src/refunds.py")]
    assert [each.doc for each in Pages(tmp_path / "sub").stale()] == ["docs/a.md"]
    commit(tmp_path, {"sub/docs/a.md": PAGE + "It is made at once.\n"})
    assert late(tmp_path / "sub", since=base) == []
    assert Pages(tmp_path / "sub").stale() == []


# A commit that says why its docs need no change


@pytest.mark.parametrize(
    ("message", "why"),
    [
        ("Fix\n\nDocs: none, only the formatting changed\n", "only the formatting changed"),
        ("Fix\n\ndocs: none - it is a typo\n", "it is a typo"),
        ("Fix\n\nDocs: none, trivial\n", None),
        ("Fix\n\nDocs: none\n", None),
        ("Fix\n\nDocs: nonetheless they are all right\n", None),
        ("Fix. Docs: none, only the formatting changed\n", None),
        ("Fix\n\n# Docs: none, only the formatting changed\n", None),
    ],
)
def test_a_reason_is_a_line_of_its_own_of_three_words_or_more(message, why):
    assert excuse_in(message) == why


@needs_git
def test_a_commit_that_gives_a_reason_is_let_through_and_named(tmp_path, capsys):
    base = repository(tmp_path, {"docs/a.md": PAGE, "src/refunds.py": "a = 1\n"})
    name = commit(
        tmp_path, {"src/refunds.py": "a=1\n"}, "Tidy\n\nDocs: none, only the spaces moved"
    )
    assert main(["check", "--since", base, "--root", str(tmp_path)]) == 0
    assert capsys.readouterr().out.splitlines()[1:] == [
        "1 file changed together with a page, or a commit that says why not",
        f"{name[:7]} says its docs need no change: only the spaces moved (Tidy)",
    ]


@needs_git
def test_a_reason_covers_only_its_own_commit(tmp_path):
    base = repository(tmp_path, {"docs/a.md": PAGE, "src/refunds.py": "a = 1\n"})
    commit(tmp_path, {"src/refunds.py": "a=1\n"}, "Tidy\n\nDocs: none, only the spaces moved")
    write(tmp_path, {"src/refunds.py": "a=2\n"})
    assert late(tmp_path, since=base) == [("docs/a.md", "src/refunds.py")]
    commit(tmp_path, message="Another amount")
    assert late(tmp_path, since=base) == [("docs/a.md", "src/refunds.py")]


# The commit being made


@needs_git
def test_only_what_is_staged_is_compared(tmp_path, capsys):
    repository(tmp_path, {"docs/a.md": PAGE, "src/refunds.py": "a = 1\n"})
    write(tmp_path, {"src/refunds.py": "a = 2\n"})
    assert main(["check", "--staged", "--root", str(tmp_path)]) == 0
    git(tmp_path, "add", "src/refunds.py")
    # The page is changed on the disk, and not part of the commit.
    write(tmp_path, {"docs/a.md": PAGE + "It is made at once.\n"})
    capsys.readouterr()
    assert main(["check", "--staged", "--root", str(tmp_path)]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "docs/a.md:3: src/refunds.py changed, and this page did not",
        "No references to missing files or removed names in 1 Markdown file",
        "1 file changed and its page did not",
        "Change the page in the same commit. If it needs no change, say why in a line of the "
        "message, in 3 words or more: Docs: none, <why>",
    ]
    git(tmp_path, "add", "docs/a.md")
    assert main(["check", "--staged", "--root", str(tmp_path)]) == 0


@needs_git
def test_the_message_of_the_commit_can_give_the_reason(tmp_path, capsys):
    repository(tmp_path, {"docs/a.md": PAGE, "src/refunds.py": "a = 1\n"})
    write(
        tmp_path, {"src/refunds.py": "a=1\n", "said": "Tidy\n\nDocs: none, only the spaces moved\n"}
    )
    git(tmp_path, "add", "src/refunds.py")
    arguments = ["check", "--staged", "--message", str(tmp_path / "said"), "--root", str(tmp_path)]
    assert main(arguments) == 0
    said = "This commit says its docs need no change: only the spaces moved"
    assert capsys.readouterr().out.splitlines()[-1] == said
    write(tmp_path, {"said": "Tidy\n\nDocs: none, really\n"})
    assert main(arguments) == 1


@needs_git
def test_a_name_that_the_commit_removes_is_reported_too(tmp_path, capsys):
    code = "def refund(order):\n    return order\n"
    repository(tmp_path, {"docs/a.md": "Call `refund()`.\n", "src/refunds.py": code})
    write(tmp_path, {"src/refunds.py": code.replace("refund", "give_back")})
    git(tmp_path, "add", "-A")
    assert main(["check", "--staged", "--root", str(tmp_path)]) == 1
    assert "refund is no longer defined (it was in src/refunds.py)" in capsys.readouterr().out


@needs_git
def test_no_name_is_looked_for_in_a_doc_that_the_settings_leave_out(tmp_path, capsys):
    files = {"src/a.py": "def owed():\n    return 1\n", "drafts/a.md": "Call `owed()`.\n"}
    since = repository(tmp_path, files)
    commit(tmp_path, {"src/a.py": "def due():\n    return 1\n"})
    assert main(["check", "--root", str(tmp_path), "--since", since]) == 1
    assert "drafts/a.md:1: owed is no longer defined" in capsys.readouterr().out
    write(tmp_path, {"atlasx.toml": 'exclude = ["drafts/*"]\n'})
    assert main(["check", "--root", str(tmp_path), "--since", since]) == 0


def test_the_first_commit_has_nothing_to_be_compared_with(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    write(tmp_path, {"docs/a.md": PAGE, "src/refunds.py": "a = 1\n"})
    git(tmp_path, "add", "-A")
    assert main(["check", "--staged", "--root", str(tmp_path)]) == 0


@needs_git
def test_a_merge_is_not_compared_as_its_commits_were(tmp_path, capsys):
    repository(tmp_path, {"docs/a.md": PAGE, "src/refunds.py": "a = 1\n"})
    git(tmp_path, "switch", "-q", "-c", "side")
    commit(tmp_path, {"src/refunds.py": "a=1\n"}, "Tidy\n\nDocs: none, only the spaces moved")
    git(tmp_path, "switch", "-q", "main")
    commit(tmp_path, {"README.md": "Words.\n"})
    git(tmp_path, "merge", "-q", "--no-ff", "--no-commit", "side")
    assert main(["check", "--staged", "--root", str(tmp_path)]) == 0
    assert "Pages were not compared: this commit is a merge" in capsys.readouterr().out


def test_the_options_that_do_not_go_together_stop_the_check(tmp_path, capsys):
    assert main(["check", "--message", "x", "--root", str(tmp_path)]) == 2
    assert "--message goes with --staged" in capsys.readouterr().err
    with pytest.raises(SystemExit) as stopped:
        main(["check", "--staged", "--since", "main", "--root", str(tmp_path)])
    assert stopped.value.code == 2


@needs_git
def test_outside_git_nothing_passes_for_compared(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    write(tmp_path, {"docs/a.md": PAGE, "src/refunds.py": ""})
    assert main(["check", "--staged", "--root", str(tmp_path)]) == 2
    assert "--staged needs a git repository" in capsys.readouterr().err
    assert main(["stale", "--root", str(tmp_path)]) == 2
    assert "atlasx stale needs a git repository" in capsys.readouterr().err


@needs_git
@pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="needs a key to sign with")
def test_a_setting_that_shows_signatures_changes_no_answer(tmp_path):
    """With it `git log` writes what it makes of each signature between the commits."""
    key = tmp_path / "key"
    made = ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)]
    subprocess.run(made, check=True, capture_output=True)
    root = tmp_path / "shop"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    for name, value in {
        "gpg.format": "ssh",
        "user.signingKey": key.as_posix(),
        "log.showSignature": "true",
    }.items():
        git(root, "config", name, value)
    for number in range(2):
        write(root, {"a.py": f"x = {number}\n"})
        git(root, "add", "-A")
        git(root, "commit", "-q", "-S", "-m", f"Number {number}")
    said = git(root, "log", "--format=%s")
    assert said.splitlines() != ["Number 1", "Number 0"]
    commits = _log(root, "HEAD")
    assert [commit.subject for commit in commits] == ["Number 1", "Number 0"]
    assert {name for commit in commits for name in commit.files} == {"a.py"}


def test_a_git_that_fails_stops_the_comparison(tmp_path):
    repository(tmp_path, {"README.md": "Words.\n"})
    with pytest.raises(RevisionError, match="git log failed"):
        _log(tmp_path, "no-such-branch..HEAD")


# Pages that have fallen behind


def behind(root: Path) -> list[tuple[str, int, tuple[tuple[str, int], ...]]]:
    return [(each.doc, each.commits, each.files) for each in Pages(root).stale()]


@needs_git
def test_a_page_behind_its_code_is_listed_with_how_far(tmp_path, capsys):
    repository(
        tmp_path,
        {
            "docs/a.md": "<!-- atlasx: describes src/ -->\nThe whole.\n",
            "docs/b.md": "<!-- atlasx: describes lib/ -->\nThe rest.\n",
            "src/a.py": "",
            "src/b.py": "",
            "lib/c.py": "",
        },
    )
    commit(tmp_path, {"src/a.py": "a = 1\n", "src/b.py": "b = 1\n"})
    commit(tmp_path, {"src/a.py": "a = 2\n"})
    assert behind(tmp_path) == [("docs/a.md", 2, (("src/a.py", 2), ("src/b.py", 1)))]
    day = git(tmp_path, "log", "-1", "--format=%cs")
    assert main(["stale", "--root", str(tmp_path)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"docs/a.md last changed on {day}, and its code in 2 commits since:",
        "  src/a.py (2)",
        "  src/b.py (1)",
        "1 of 2 pages that describe code has fallen behind it",
    ]
    assert main(["stale", "--json", "--root", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out) == [
        {
            "doc": "docs/a.md",
            "changed": day,
            "commits": 2,
            "files": [{"file": "src/a.py", "commits": 2}, {"file": "src/b.py", "commits": 1}],
        }
    ]
    # Being brought up to date now.
    write(tmp_path, {"docs/a.md": "<!-- atlasx: describes src/ -->\nThe whole, again.\n"})
    assert behind(tmp_path) == []


@needs_git
def test_saying_what_an_old_page_describes_does_not_make_it_new(tmp_path):
    repository(tmp_path, {"docs/a.md": "How a refund is made.\n", "src/refunds.py": "a = 1\n"})
    commit(tmp_path, {"src/refunds.py": "a = 2\n"})
    marker = "<!-- atlasx: describes src/refunds.py -->\n"
    write(tmp_path, {"docs/a.md": marker + "How a refund is made.\n"})
    assert behind(tmp_path) == [("docs/a.md", 1, (("src/refunds.py", 1),))]
    commit(tmp_path)
    assert behind(tmp_path) == [("docs/a.md", 1, (("src/refunds.py", 1),))]


@needs_git
def test_a_commit_that_gave_a_reason_or_changed_another_page_is_not_counted(tmp_path):
    other = PAGE + "And why.\n"
    repository(tmp_path, {"docs/a.md": PAGE, "docs/b.md": other, "src/refunds.py": "a = 1\n"})
    commit(tmp_path, {"src/refunds.py": "a=1\n"}, "Tidy\n\nDocs: none, only the spaces moved")
    assert behind(tmp_path) == []
    commit(tmp_path, {"src/refunds.py": "a = 2\n", "docs/b.md": other + "More.\n"})
    assert behind(tmp_path) == []
    commit(tmp_path, {"src/refunds.py": "a = 3\n"})
    assert behind(tmp_path) == [
        ("docs/a.md", 1, (("src/refunds.py", 1),)),
        ("docs/b.md", 1, (("src/refunds.py", 1),)),
    ]


# What is printed


@needs_git
def test_files_that_changed_without_the_same_page_are_one_line(tmp_path, capsys):
    whole = "<!-- atlasx: describes src/ -->\nThe whole.\n"
    names = ["a b.py", "b.py", "c.py", "d.py", "é.py"]
    base = repository(tmp_path, {"docs/a.md": whole, **{f"src/{name}": "" for name in names}})
    commit(tmp_path, {f"src/{name}": "x = 1\n" for name in names})
    arguments = ["check", "--since", base, "--root", str(tmp_path)]
    assert main(arguments) == 1
    assert capsys.readouterr().out.splitlines()[0] == (
        "docs/a.md:1: src/a b.py, src/b.py, src/c.py and 2 more changed, and this page did not"
    )
    assert main([*arguments, "--format", "github"]) == 1
    assert capsys.readouterr().out.splitlines()[0] == (
        "::error file=docs/a.md,line=1::src/a b.py, src/b.py, src/c.py and 2 more changed, "
        "and this page did not"
    )
    assert main([*arguments, "--json"]) == 1
    found = json.loads(capsys.readouterr().out)
    assert [each["target"] for each in found] == [f"src/{name}" for name in names]
    assert found[0] == {
        "doc": "docs/a.md",
        "line": 1,
        "target": "src/a b.py",
        "kind": "unchanged",
        "also": [],
    }


@needs_git
def test_files_that_changed_without_the_same_page_are_one_entry_on_gitlab(tmp_path, capsys):
    whole = "<!-- atlasx: describes src/ -->\nThe whole.\n"
    names = ["a.py", "b.py", "c.py"]
    base = repository(tmp_path, {"docs/a.md": whole, **{f"src/{name}": "" for name in names}})
    arguments = ["check", "--since", base, "--format", "gitlab", "--root", str(tmp_path)]

    def entry(*changed: str) -> dict:
        """The one entry after these files have changed."""
        commit(tmp_path, {f"src/{name}": "x = 1\n" for name in changed})
        assert main(arguments) == 1
        (found,) = json.loads(capsys.readouterr().out)
        return found

    two = entry("a.py", "b.py")
    assert two["description"] == "src/a.py and src/b.py changed, and this page did not"
    assert two["check_name"] == "atlasx-unchanged"
    assert two["location"] == {"path": "docs/a.md", "lines": {"begin": 1}}
    assert entry("c.py")["fingerprint"] != two["fingerprint"]


@needs_git
def test_the_other_pages_that_would_do_are_named(tmp_path, capsys):
    other = PAGE + "And why.\n"
    base = repository(tmp_path, {"docs/a.md": PAGE, "docs/b.md": other, "src/refunds.py": ""})
    commit(tmp_path, {"src/refunds.py": "a = 2\n"})
    main(["check", "--since", base, "--root", str(tmp_path)])
    assert capsys.readouterr().out.splitlines()[0] == (
        "docs/a.md:3: src/refunds.py changed, and neither this page nor docs/b.md did"
    )


@needs_git
def test_a_reason_is_a_notice_on_github(tmp_path, capsys):
    base = repository(tmp_path, {"docs/a.md": PAGE, "src/refunds.py": "a = 1\n"})
    name = commit(
        tmp_path, {"src/refunds.py": "a=1\n"}, "Tidy\n\nDocs: none, only the spaces moved"
    )
    assert main(["check", "--since", base, "--format", "github", "--root", str(tmp_path)]) == 0
    assert capsys.readouterr().out.splitlines()[0] == (
        f"::notice::{name[:7]} says its docs need no change: only the spaces moved (Tidy)"
    )


@needs_git
def test_a_reason_is_said_beside_the_report_for_gitlab(tmp_path, capsys):
    base = repository(tmp_path, {"docs/a.md": PAGE, "src/refunds.py": "a = 1\n"})
    name = commit(
        tmp_path, {"src/refunds.py": "a=1\n"}, "Tidy\n\nDocs: none, only the spaces moved"
    )
    assert main(["check", "--since", base, "--format", "gitlab", "--root", str(tmp_path)]) == 0
    printed = capsys.readouterr()
    assert json.loads(printed.out) == []
    assert printed.err.splitlines()[-1] == (
        f"{name[:7]} says its docs need no change: only the spaces moved (Tidy)"
    )


@needs_git
def test_a_repository_without_a_marker_hears_nothing_of_pages(tmp_path, capsys):
    base = repository(tmp_path, {"README.md": "Words.\n", "app.py": "a = 1\n"})
    commit(tmp_path, {"app.py": "a = 2\n"})
    assert main(["check", "--since", base, "--root", str(tmp_path)]) == 0
    assert capsys.readouterr().out == (
        "No references to missing files or removed names in 1 Markdown file\n"
    )


def test_pages_lists_each_page_and_the_code_without_one(tmp_path, capsys):
    write(tmp_path, {"docs/a.md": PAGE, "src/refunds.py": "", "src/tax.py": ""})
    assert main(["pages", "--root", str(tmp_path)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "docs/a.md describes 1 file",
        "",
        "No page describes:",
        "  src/tax.py",
        "1 of 2 code files have a page",
    ]
    assert main(["pages", "--json", "--root", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "pages": [{"doc": "docs/a.md", "files": ["src/refunds.py"]}],
        "undescribed": ["src/tax.py"],
        "code": 2,
    }


def test_pages_answers_for_one_file(tmp_path, capsys):
    write(
        tmp_path,
        {
            "docs/a.md": PAGE,
            "docs/b.md": "<!-- atlasx: describes src/ -->\n",
            "src/refunds.py": "",
            "lib/refunds.py": "",
            "lib/made.py": "# @generated\n",
        },
    )

    def asked(name: str) -> tuple[int, list[str]]:
        status = main(["pages", name, "--root", str(tmp_path)])
        return status, capsys.readouterr().out.splitlines()

    assert asked("src/refunds.py") == (
        0,
        [
            "src/refunds.py: 2 pages describe it",
            "  docs/a.md:3",
            "  docs/b.md:1  describes src",
            "When the file changes, docs/a.md changes with it.",
        ],
    )
    assert asked("lib/refunds.py") == (1, ["lib/refunds.py: no page describes it"])
    assert asked("made.py") == (
        1,
        ["lib/made.py: no page describes it", "A program writes it, so it needs none."],
    )
    assert asked("refunds.py")[1][0] == "refunds.py names 2 files: give the path"
    assert asked("nowhere.py") == (1, ["nowhere.py is not a file here"])


# Settings of a repository that is not Python's


def test_settings_can_be_in_a_file_of_their_own(tmp_path, capsys):
    write(tmp_path, {"docs/a.md": "[x](gone.md)\n", "atlasx.toml": 'exclude = ["docs/*"]\n'})
    assert main(["check", "--root", str(tmp_path)]) == 0
    write(tmp_path, {"atlasx.toml": "exclud = []\n"})
    assert main(["check", "--root", str(tmp_path)]) == 2
    assert "atlasx.toml: unknown setting: exclud" in capsys.readouterr().err
    write(tmp_path, {"atlasx.toml": 'pages = "yes"\n'})
    assert main(["check", "--root", str(tmp_path)]) == 2
    assert "atlasx.toml: pages must be true or false" in capsys.readouterr().err


@pytest.mark.parametrize("coding", ["utf-8", "utf-8-sig", "utf-16"])
def test_settings_that_powershell_wrote_are_read(tmp_path, capsys, coding):
    """`"pages = true" > atlasx.toml` writes a mark at the start, or two bytes for each letter."""
    write(tmp_path, {"src/app.py": "x = 1\n", "README.md": "# x\n"})
    (tmp_path / "atlasx.toml").write_bytes("pages = true\r\n".encode(coding))
    assert main(["check", "--root", str(tmp_path)]) == 1
    assert "src/app.py:1: no page describes this file" in capsys.readouterr().out


def test_settings_in_both_files_stop_the_check(tmp_path, capsys):
    write(tmp_path, {"atlasx.toml": "", "pyproject.toml": '[project]\nname = "x"\n'})
    assert main(["check", "--root", str(tmp_path)]) == 0
    write(tmp_path, {"pyproject.toml": "[tool.atlasx]\nlinks-only = true\n"})
    assert main(["check", "--root", str(tmp_path)]) == 2
    assert "pyproject.toml has a [tool.atlasx] table too; keep one" in capsys.readouterr().err
