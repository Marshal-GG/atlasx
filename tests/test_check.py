import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from atlasx.check import check
from atlasx.cli import main

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def write(root: Path, relative: str, text: str = "") -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def found(root: Path, **options) -> list[tuple[str, int, str, str]]:
    findings, _ = check(root, **options)
    return [(f.doc, f.line, f.target, f.kind) for f in findings]


def left_by(root: Path, files: dict[str, str], *gone: str) -> list[tuple[str, int, str]]:
    """What is found in a git repository of [files], none before [gone] was taken away: a doc that
    was right and that a change made stale."""

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)

    for relative, text in files.items():
        write(root, relative, text)
    git("init", "-q")
    git("add", "-A")
    assert found(root) == []
    git("rm", "-r", "-q", "-f", *gone)
    return [(doc, line, target) for doc, line, target, _ in found(root)]


def test_a_link_to_a_missing_file_is_found(tmp_path):
    write(tmp_path, "docs/guide.md", "See [the API](api.md) and [setup](setup.md).\n")
    write(tmp_path, "docs/setup.md")
    assert found(tmp_path) == [("docs/guide.md", 1, "docs/api.md", "link")]


def test_web_links_anchors_and_patterns_are_skipped(tmp_path):
    write(
        tmp_path,
        "README.md",
        "[a](https://example.com) [b](#usage) [c](mailto:me@example.com) "
        "[d](<docs/{name}.md>) [e](//cdn.example.com/x.js) [f](docs/*.md)\n",
    )
    assert found(tmp_path) == []


def test_a_link_with_an_anchor_checks_only_the_file(tmp_path):
    write(tmp_path, "README.md", "[a](docs/guide.md#install) [b](docs/gone.md#top)\n")
    write(tmp_path, "docs/guide.md")
    assert found(tmp_path) == [("README.md", 1, "docs/gone.md", "link")]


def test_a_link_starting_with_a_slash_is_read_from_the_root(tmp_path):
    write(tmp_path, "docs/a/b.md", "[x](/src/app.py) [y](/src/gone.py)\n")
    write(tmp_path, "src/app.py")
    assert found(tmp_path) == [("docs/a/b.md", 1, "src/gone.py", "link")]


def test_a_reference_definition_is_checked(tmp_path):
    write(tmp_path, "README.md", "Read [the guide][g].\n\n[g]: docs/guide.md\n")
    assert found(tmp_path) == [("README.md", 3, "docs/guide.md", "link")]


def test_a_footnote_is_not_taken_for_a_link(tmp_path):
    write(
        tmp_path,
        "README.md",
        "A claim.[^1]\n\n[^1]: Some text, and [the guide](docs/gone.md).\n[^2]: Unproved.\n",
    )
    assert found(tmp_path) == [("README.md", 3, "docs/gone.md", "link")]


def test_a_line_that_only_starts_as_a_link_definition_is_prose(tmp_path):
    """GitHub makes no link of one that has more on it than a target and a title."""
    write(
        tmp_path,
        "README.md",
        "[::1]:8000 is taken, and so is\n[host]: 9000, or more.\n\n"
        "[a]: gone.md\n[b]: <went.md> 'A title'\n[c]: left.md (Another)  \n",
    )
    assert [target for _, _, target, _ in found(tmp_path)] == ["gone.md", "went.md", "left.md"]


def test_a_link_out_of_the_repository_is_skipped(tmp_path):
    write(tmp_path, "README.md", "[x](../elsewhere.md)\n")
    assert found(tmp_path) == []


def test_a_path_written_as_code_is_checked(tmp_path):
    write(tmp_path, "README.md", "The rule is in `src/rules.py`; it was in `src/old.py:42`.\n")
    write(tmp_path, "src/rules.py")
    assert found(tmp_path) == [("README.md", 1, "src/old.py", "code")]


def test_only_the_links_of_a_record_are_checked(tmp_path, capsys):
    write(tmp_path, "notes/2026.md", "It was in `src/old.py`; see [the plan](plan.md).\n")
    write(tmp_path, "src/app.py")
    write(tmp_path, "pyproject.toml", '[tool.atlasx]\nrecords = ["notes/*"]\n')
    assert main(["check", "--root", str(tmp_path)]) == 1
    said = capsys.readouterr().out
    assert said.splitlines()[0] == "notes/2026.md:1: notes/plan.md does not exist"
    assert "src/old.py" not in said
    assert len(found(tmp_path)) == 2


def test_a_path_with_a_line_anchor_or_a_folder_is_checked(tmp_path):
    write(tmp_path, "README.md", "`src/app.py#L10-L20` `src/` `src/gone/` `./src/app.py`\n")
    write(tmp_path, "src/app.py")
    assert found(tmp_path) == [("README.md", 1, "src/gone", "code")]


def test_code_that_is_not_a_repository_path_is_skipped(tmp_path):
    write(
        tmp_path,
        "README.md",
        "`pip install x` `path/to/file.py` `os.path` `src/*.py` `src/<name>.py` `src/a b.py`\n",
    )
    write(tmp_path, "src/app.py")
    assert found(tmp_path) == []


def test_a_path_relative_to_the_doc_counts_as_present(tmp_path):
    write(tmp_path, "docs/guide.md", "`docs/images/a.png` and `src/a.py` from here\n")
    write(tmp_path, "docs/docs/images/a.png")
    write(tmp_path, "src/a.py")
    assert found(tmp_path) == []


def test_explicit_code_paths_start_at_the_doc(tmp_path):
    write(
        tmp_path,
        "docs/guide.md",
        "`./images/plan.png` and `./intro.md`\n"
        "`../src/app.py:42` and `../src/gone.py#L1-L3`\n"
        "`./assets/../old/` and `../../outside.py`\n",
    )
    write(tmp_path, "docs/intro.md")
    write(tmp_path, "src/app.py")
    assert found(tmp_path) == [
        ("docs/guide.md", 1, "docs/images/plan.png", "code"),
        ("docs/guide.md", 2, "src/gone.py", "code"),
        ("docs/guide.md", 3, "docs/old", "code"),
    ]
    assert found(tmp_path, links_only=True) == []


def test_explicit_code_paths_do_not_fall_back_to_another_folder(tmp_path):
    write(tmp_path, "docs/guide.md", "`./images/a.png` and `../src/b.py`\n")
    write(tmp_path, "images/a.png")
    write(tmp_path, "docs/src/b.py")
    assert found(tmp_path) == [
        ("docs/guide.md", 1, "docs/images/a.png", "code"),
        ("docs/guide.md", 1, "src/b.py", "code"),
    ]


@needs_git
def test_a_file_that_went_is_missed_by_a_single_name_with_dots(tmp_path):
    files = {
        "README.md": "Run `./install.sh`, with `./settings.json`.\n",
        "docs/guide.md": "See `../setup.py`,\n`../pyproject.toml`\nand `./plan.png`.\n",
        "docs/plan.png": "",
        **dict.fromkeys(("install.sh", "settings.json", "setup.py", "pyproject.toml", "a.py"), ""),
    }
    gone = [name for name in files if not name.endswith((".md", "a.py"))]
    assert left_by(tmp_path, files, *gone) == [
        ("README.md", 1, "install.sh"),
        ("README.md", 1, "settings.json"),
        ("docs/guide.md", 1, "setup.py"),
        ("docs/guide.md", 2, "pyproject.toml"),
        ("docs/guide.md", 3, "docs/plan.png"),
    ]


@needs_git
def test_a_folder_that_went_is_missed_by_every_path_into_it(tmp_path):
    files = {
        "README.md": "Run `./scripts/build.sh`.\n",
        "docs/guide.md": "See `./images/old.png`,\n`../tools/run.sh`\nand `../tools`.\n",
        **dict.fromkeys(("scripts/build.sh", "docs/images/old.png", "tools/run.sh", "a.py"), ""),
    }
    assert left_by(tmp_path, files, "scripts", "docs/images", "tools") == [
        ("README.md", 1, "scripts/build.sh"),
        ("docs/guide.md", 1, "docs/images/old.png"),
        ("docs/guide.md", 2, "tools/run.sh"),
        ("docs/guide.md", 3, "tools"),
    ]


def test_what_the_reader_runs_or_makes_is_no_file_of_the_repository(tmp_path):
    write(tmp_path, "README.md", "`./configure` `./dist/` `./gone.md` `../elsewhere`\n")
    write(tmp_path, "docs/guide.md", "`./gradlew` `./gone.sh` `../gone`\n")
    assert found(tmp_path) == [
        ("README.md", 1, "gone.md", "code"),
        ("docs/guide.md", 1, "docs/gone.sh", "code"),
        ("docs/guide.md", 1, "gone", "code"),
    ]


def test_a_name_that_stands_for_another_is_an_example(tmp_path):
    write(
        tmp_path,
        "README.md",
        "`src/foo/a.py` `src/xxx.py` `src/version-X.Y.Z` `src/PROVIDER_NAME/a.js` `src/NNNN/a.py`\n"
        "`src/chapterXX.md` `src/YYYY.md` `src/food.py` `src/RELEASE_NOTES.md` `src/XXE.md`\n",
    )
    write(tmp_path, "src/app.py")
    assert [target for _, _, target, _ in found(tmp_path)] == [
        *("src/food.py", "src/RELEASE_NOTES.md", "src/XXE.md"),
    ]


@needs_git
def test_a_file_whose_name_holds_such_a_word_is_missed(tmp_path):
    names = ("baz_utils.py", "foo-client/index.js", "MIME_TYPE.md", "FILE_NAME.md")
    gone = [f"src/{name}" for name in names]
    files = {"README.md": " ".join(f"`{name}`" for name in gone), "src/app.py": ""}
    assert left_by(tmp_path, files | dict.fromkeys(gone, ""), *gone) == [
        ("README.md", 1, name) for name in gone
    ]


def test_a_project_inside_the_repository_writes_its_own_paths(tmp_path):
    write(tmp_path, "ci/run.sh")
    write(tmp_path, "vendor/lib/ci/test.sh")
    write(tmp_path, "vendor/lib/docs/ci.md", "`ci/test.sh` `ci/gone.sh`\n")
    assert found(tmp_path) == [("vendor/lib/docs/ci.md", 1, "ci/gone.sh", "code")]


def test_what_is_in_git_s_own_folder_is_not_checked(tmp_path):
    write(tmp_path, ".git/config")
    write(tmp_path, "README.md", "See `.git/hooks/pre-commit`.\n")
    assert found(tmp_path) == []


def test_the_text_of_a_link_to_a_repository_is_its_name(tmp_path):
    write(tmp_path, "shop/app.py")
    write(
        tmp_path,
        "README.md",
        "[`shop/site`](https://github.com/shop/site) [`shop/api`](https://github.com/shop/api#x)\n"
        "[`shop/gone.py`](https://github.com/shop/shop/blob/main/shop/gone.py)\n",
    )
    assert found(tmp_path) == [("README.md", 2, "shop/gone.py", "code")]


# The address a website gives a page


def test_a_page_s_address_on_a_website_reaches_its_file(tmp_path):
    write(
        tmp_path,
        "docs/guide/start.md",
        "[a](./install) [b](install.html) [c](../api/) [d](/guide/install#x) [e](/logo.svg)\n"
        "[f](/api) [g](../install) [h](/img/plan.png) [i](@site/guide/install.mdx)\n"
        '<a href="/guide/install.html">j</a>\n',
    )
    for file in ("guide/install.mdx", "api/index.md", "public/logo.svg", "static/img/plan.png"):
        write(tmp_path, f"docs/{file}")
    assert found(tmp_path) == []


def test_a_page_that_is_not_there_is_missing_on_a_website_too(tmp_path):
    write(
        tmp_path,
        "docs/guide/start.md",
        "[a](./gone) [b](gone.html) [c](/guide/gone) [d](/gone.svg) [e](/other/install)\n",
    )
    write(tmp_path, "docs/guide/install.md")
    assert [target for _, _, target, _ in found(tmp_path)] == [
        *("docs/guide/gone", "docs/guide/gone.html", "guide/gone", "gone.svg", "other/install"),
    ]


def test_a_built_page_is_there_when_its_source_is(tmp_path):
    write(tmp_path, "book/2018/src/ch01.md", "[now](../ch02-types.html) [no](../ch03.html)\n")
    write(tmp_path, "book/2018/src/ch04.md", "[old](old/ch05.html) [here](ch01.html)\n")
    write(tmp_path, "book/src/ch02-types.md")
    write(tmp_path, "book/2018/src/old/ch05.md")
    assert found(tmp_path) == [("book/2018/src/ch01.md", 1, "book/2018/ch03.html", "link")]


@needs_git
def test_a_built_page_is_not_there_for_one_of_its_name_elsewhere(tmp_path):
    files = {
        "docs/a.md": "[x](old/config.html) [y](/reports/install.html) [z](demo.html)\n",
        "docs/old/config.md": "",
        "docs/reports/install.html": "",
        "docs/demo.html": "",
        **dict.fromkeys(("other/deep/config.md", "docs/install.md", "blog/demo.md"), ""),
    }
    gone = ("docs/old/config.md", "docs/reports/install.html", "docs/demo.html")
    assert left_by(tmp_path, files, *gone) == [
        ("docs/a.md", 1, "docs/old/config.html"),
        ("docs/a.md", 1, "reports/install.html"),
        ("docs/a.md", 1, "docs/demo.html"),
    ]


@needs_git
def test_a_file_moved_into_a_folder_called_as_the_doc_is_missed(tmp_path):
    files = {
        "docs/api.md": "[c](client.md) ![s](shot.png) [d](client)\n",
        "docs/client.md": "",
        "docs/shot.png": "",
        "docs/api/client.md": "",
        "docs/api/shot.png": "",
    }
    # A link with no ending may be the address of docs/api/client.md, read from the page's own.
    assert left_by(tmp_path, files, "docs/client.md", "docs/shot.png") == [
        ("docs/api.md", 1, "docs/client.md"),
        ("docs/api.md", 1, "docs/shot.png"),
    ]


@needs_git
def test_a_file_named_from_the_top_is_not_looked_for_in_the_folders_of_the_doc(tmp_path):
    files = {
        "docs/a.md": "[x](/src/app.py) [y](/guide/setup.md) ![z](/logo.svg)\n",
        **dict.fromkeys(("src/app.py", "guide/setup.md", "logo.svg"), ""),
        **dict.fromkeys(("docs/src/app.py", "docs/guide/setup.md", "docs/public/logo.svg"), ""),
    }
    assert left_by(tmp_path, files, "src", "guide", "logo.svg") == [
        ("docs/a.md", 1, "src/app.py"),
        ("docs/a.md", 1, "guide/setup.md"),
    ]


@pytest.mark.parametrize(
    "settings", ["docs/.vitepress/config.ts", ".vuepress/config.js", "docusaurus.config.ts"]
)
def test_a_file_named_from_the_top_of_a_website_made_here_is_there(tmp_path, settings):
    write(tmp_path, settings)
    write(tmp_path, "docs/a.md", "[y](/guide/setup.md) [n](/guide/gone.md)\n")
    write(tmp_path, "docs/guide/setup.md")
    assert found(tmp_path) == [("docs/a.md", 1, "guide/gone.md", "link")]


@needs_git
@pytest.mark.parametrize(
    "doc", ["README.md", "CONTRIBUTING.md", ".github/guide.md", "lib/README.md"]
)
def test_a_doc_read_on_github_links_as_github_does(tmp_path, doc):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    folder = doc.rpartition("/")[0]
    write(tmp_path, doc, "[a](install) [b](install.md)\n")
    write(tmp_path, f"{folder}/install.md" if folder else "install.md")
    assert found(tmp_path) == [(doc, 1, f"{folder}/install".lstrip("/"), "link")]


# What is no link, or none of the repository's


def test_an_item_of_a_rust_crate_is_no_file(tmp_path):
    write(
        tmp_path, "docs/a.md", "[x](tower_http::trace) [y]\n\n[y]: fn@crate::middleware::from_fn\n"
    )
    assert found(tmp_path) == []


def test_brackets_after_a_link_by_name_hold_prose(tmp_path):
    write(
        tmp_path,
        "README.md",
        "Use [Pino][pino](fast) or [this](gone.md).\n\n[Pino]: https://a.io\n",
    )
    assert found(tmp_path) == [("README.md", 1, "gone.md", "link")]


@needs_git
def test_brackets_that_name_nothing_are_the_text_of_a_link(tmp_path):
    text = "[Home][Docs](docs/a.md)\n\n```\n[docs]: x.md\n```\n"
    assert left_by(tmp_path, {"README.md": text, "docs/a.md": ""}, "docs/a.md") == [
        ("README.md", 1, "docs/a.md")
    ]


def test_a_fence_is_read_however_far_it_is_indented(tmp_path):
    write(
        tmp_path,
        "docs/a.md",
        "!!! note\n    Such as:\n\n    ```python\n    Foo[int](f=1)\n    ```\n    [x](gone.md)\n",
    )
    # Closed by nothing: it ends with what it is in.
    write(tmp_path, "docs/b.md", "Write:\n\n    ```\n\n[y](lost.md)\n")
    assert found(tmp_path) == [
        ("docs/a.md", 7, "docs/gone.md", "link"),
        ("docs/b.md", 5, "docs/lost.md", "link"),
    ]


@needs_git
@pytest.mark.parametrize(
    "block",
    [
        "```markdown\n- item\n    ```js\n    x\n    ```\n```\n",
        "Write:\n\n    ```js\n\nand then\n\n```sh\nmake\n```\n",
        "Write:\n\n    ```js\n\nand then\n\n    ```\n    x\n    ```\n",
        "- item\n\n    ```js\n  x\n       ```\n",
        "1. item\n\n     ```js\n\tx\n\n  ```\n",
        "   ```js\n    ```\n        ```\n   ```\n",
    ],
    ids=["in a block", "as code", "as code, twice", "closed deeper", "with a tab", "deeper in one"],
)
def test_what_follows_a_block_of_code_is_read(tmp_path, block):
    files = {"docs/a.md": f"[before](b.md)\n{block}\n[after](b.md)\n", "docs/b.md": ""}
    last = block.count("\n") + 3
    assert left_by(tmp_path, files, "docs/b.md") == [
        ("docs/a.md", 1, "docs/b.md"),
        ("docs/a.md", last, "docs/b.md"),
    ]


def test_an_example_in_a_block_of_code_does_not_end_it(tmp_path):
    write(tmp_path, "a.md", "```markdown\n- item\n    ```js\n    ```\n[x](gone.md)\n```\n")
    write(tmp_path, "b.md", "- item\n\n    ```md\n        ```\n    [x](gone.md)\n    ```\n")
    assert found(tmp_path) == []


def test_a_block_in_a_list_goes_on_after_an_empty_line(tmp_path):
    write(tmp_path, "a.md", "- item\n\n    ```md\n\n    [x](gone.md)\n    ```\n")
    assert found(tmp_path) == []


def test_fences_of_two_kinds_take_no_longer_the_more_there_are(tmp_path):
    write(tmp_path, "a.md", "    ````\n~~~ x\n```\n" * 20_000)
    start = time.perf_counter()
    found(tmp_path)
    assert time.perf_counter() - start < 2


@pytest.mark.parametrize(
    "doc", ["docs/release-notes/1.0.md", "docs/changelogs/0.3.x.md", "CHANGELOG-2.md"]
)
def test_release_notes_name_files_that_went_and_their_links_are_checked(tmp_path, doc):
    write(tmp_path, "src/app.py")
    write(tmp_path, doc, "`src/old.py` went. See [the guide](/gone.md).\n")
    assert found(tmp_path) == [(doc, 1, "gone.md", "link")]


@needs_git
@pytest.mark.parametrize(
    "doc", ["packages/changelog-tool/docs/use.md", "packages/changesets-cli/README.md"]
)
def test_the_docs_of_a_tool_for_changelogs_are_live(tmp_path, doc):
    files = {doc: "See `src/app.py`.\n", "src/app.py": "", "src/a.py": ""}
    assert left_by(tmp_path, files, "src/app.py") == [(doc, 1, "src/app.py")]


@pytest.mark.parametrize(
    "folder", ["pkg/testdata", "src/__fixtures__", "tests/fixtures/site", "web/test/fixtures"]
)
def test_markdown_that_tests_read_is_not_checked(tmp_path, folder):
    write(tmp_path, f"{folder}/a.md", "[x](gone.md)\n")
    write(tmp_path, "fixtures/a.md", "[x](gone.md)\n")
    assert found(tmp_path) == [("fixtures/a.md", 1, "fixtures/gone.md", "link")]


@needs_git
@pytest.mark.parametrize("doc", ["testdata/README.md", "tests/fixtures/readme.zh.md"])
def test_a_readme_beside_what_tests_read_is_checked(tmp_path, doc):
    files = {doc: "Made by `tools/make.py`.\n", "tools/make.py": "", "tools/a.py": ""}
    assert left_by(tmp_path, files, "tools/make.py") == [(doc, 1, "tools/make.py")]


def test_the_help_says_what_is_always_skipped(capsys):
    with pytest.raises(SystemExit):
        main(["check", "--help"])
    said = "".join(capsys.readouterr().out.split())
    assert "archive/*" in said and "allbutREADMEsin__fixtures__/*,testdata/*" in said


def test_explicit_code_paths_keep_the_usual_exceptions(tmp_path):
    write(
        tmp_path,
        "docs/guide.md",
        "`./images/.../a.png` `../src/*.py` `../src/app.AppID`\n[`./missing.md`](missing.md)\n",
    )
    write(tmp_path, "src/app")
    assert found(tmp_path) == [("docs/guide.md", 2, "docs/missing.md", "link")]


def test_fenced_code_blocks_are_skipped(tmp_path):
    write(
        tmp_path,
        "README.md",
        "```sh\ncat src/gone.py\n[x](gone.md)\n```\n~~~\n`src/gone.py`\n~~~\n[y](gone.md)\n",
    )
    write(tmp_path, "src/app.py")
    assert found(tmp_path) == [("README.md", 8, "gone.md", "link")]


def test_a_fence_closes_only_on_its_own_kind(tmp_path):
    write(tmp_path, "README.md", "````\n```\n[x](gone.md)\n````\n[y](gone.md)\n")
    assert found(tmp_path) == [("README.md", 5, "gone.md", "link")]


def test_a_line_with_the_marker_is_not_checked(tmp_path):
    write(tmp_path, "README.md", "Such as `src/billing.py`. <!-- atlasx: ignore -->\n")
    write(tmp_path, "src/app.py")
    assert found(tmp_path) == []


def test_changelogs_and_archives_are_skipped(tmp_path):
    write(tmp_path, "CHANGELOG.md", "[x](gone.md)\n")
    write(tmp_path, "docs/archive/old.md", "[x](gone.md)\n")
    write(tmp_path, "docs/live.md", "[x](gone.md)\n")
    assert found(tmp_path) == [("docs/live.md", 1, "docs/gone.md", "link")]


def test_logs_are_skipped(tmp_path):
    write(tmp_path, "AGENT_LOG.md", "[x](gone.md)\n")
    write(tmp_path, "RELEASES.md", "[x](gone.md)\n")
    write(tmp_path, "docs/logs/2026.md", "[x](gone.md)\n")
    assert found(tmp_path) == []


def test_more_files_can_be_excluded(tmp_path):
    write(tmp_path, "notes/a.md", "[x](gone.md)\n")
    write(tmp_path, "README.md", "[x](gone.md)\n")
    assert found(tmp_path, excludes=("notes/*",)) == [("README.md", 1, "gone.md", "link")]


def test_links_only_leaves_code_alone(tmp_path):
    write(tmp_path, "README.md", "`src/gone.py` [x](gone.md)\n")
    write(tmp_path, "src/app.py")
    assert found(tmp_path, links_only=True) == [("README.md", 1, "gone.md", "link")]


def test_a_link_and_code_naming_one_path_count_once(tmp_path):
    write(tmp_path, "README.md", "[`src/gone.py`](src/gone.py)\n")
    write(tmp_path, "src/app.py")
    assert found(tmp_path) == [("README.md", 1, "src/gone.py", "link")]


@needs_git
def test_in_a_git_repository_ignored_docs_are_not_read(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    write(tmp_path, ".gitignore", "notes/\n")
    write(tmp_path, "notes/draft.md", "[x](gone.md)\n")
    write(tmp_path, "README.md", "[x](gone.md)\n")
    assert found(tmp_path) == [("README.md", 1, "gone.md", "link")]


@needs_git
def test_in_a_git_repository_ignored_build_output_is_not_reported(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    write(tmp_path, ".gitignore", "dist/\n")
    write(tmp_path, "src/app.py")
    write(
        tmp_path,
        "README.md",
        "Run `dist/app.exe` from [the build](dist/app.exe), or `src/gone.py`.\n",
    )
    assert found(tmp_path) == [("README.md", 1, "src/gone.py", "code")]


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_a_folder_that_only_a_build_makes_is_not_reported(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    # With Windows' line endings, git takes the empty line for a pattern that any folder matches.
    (tmp_path / ".gitignore").write_bytes(b"dist/\r\n\r\n!web/kept/dist/\r\n")
    write(tmp_path, "web/app.js")
    write(
        tmp_path, "README.md", "`web/dist` `web/gone` `web/kept/dist` [x](web/dist) [y](web/old)\n"
    )
    assert [target for _, _, target, _ in found(tmp_path)] == [
        "web/old",
        "web/gone",
        "web/kept/dist",
    ]


def test_a_file_that_an_ignore_file_takes_back_is_reported(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    write(tmp_path, ".gitignore", "*.map\n!kept.map\n")
    write(tmp_path, "web/app.js")
    write(tmp_path, "README.md", "`web/app.map`, which a build makes, and `web/kept.map`.\n")
    assert [target for _, _, target, _ in found(tmp_path)] == ["web/kept.map"]


def test_the_command_names_each_finding_and_exits_with_1(tmp_path, capsys):
    write(tmp_path, "README.md", "[x](gone.md)\n")
    assert main(["check", "--root", str(tmp_path)]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "README.md:1: gone.md does not exist",
        "1 reference to a missing file in 1 of 1 Markdown file",
    ]


def test_the_command_exits_with_0_when_everything_exists(tmp_path, capsys):
    write(tmp_path, "README.md", "[x](docs/a.md)\n")
    write(tmp_path, "docs/a.md")
    assert main(["check", "--root", str(tmp_path)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "No references to missing files in 2 Markdown files"
    ]


def test_many_findings_end_with_the_files_that_hold_the_most(tmp_path, capsys):
    write(tmp_path, "built.md", "".join(f"[{n}](gone{n}.md)\n" for n in range(16)))
    for name in ("a", "b", "c", "d", "e", "f"):
        write(tmp_path, f"docs/{name}.md", "[x](gone.md)\n")
    assert main(["check", "--root", str(tmp_path)]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[22:] == [
        "22 references to missing files in 7 of 7 Markdown files",
        "",
        "The files with the most:",
        "  16  built.md",
        "   1  docs/a.md",
        "   1  docs/b.md",
        "   1  docs/c.md",
        "   1  docs/d.md",
        "   2  in 2 other files",
        "To leave a file out of the check: --exclude FILE, or exclude in the settings",
    ]


def test_a_few_findings_or_those_of_one_file_end_with_the_count(tmp_path, capsys):
    write(tmp_path, "a.md", "".join(f"[{n}](gone{n}.md)\n" for n in range(19)))
    write(tmp_path, "b.md", "[x](gone.md)\n")
    main(["check", "--root", str(tmp_path)])
    assert capsys.readouterr().out.endswith(
        "20 references to missing files in 2 of 2 Markdown files\n"
    )
    write(tmp_path, "b.md", "")
    write(tmp_path, "a.md", "".join(f"[{n}](gone{n}.md)\n" for n in range(30)))
    main(["check", "--root", str(tmp_path)])
    assert capsys.readouterr().out.endswith(
        "30 references to missing files in 1 of 2 Markdown files\n"
    )


def test_the_command_counts_several_findings(tmp_path, capsys):
    write(tmp_path, "README.md", "[x](gone.md) [y](lost.md)\n")
    write(tmp_path, "docs/a.md", "[z](gone.md)\n")
    assert main(["check", "--root", str(tmp_path)]) == 1
    assert capsys.readouterr().out.splitlines()[-1] == (
        "3 references to missing files in 2 of 2 Markdown files"
    )


def test_the_command_prints_json(tmp_path, capsys):
    write(tmp_path, "README.md", "[x](gone.md)\n")
    assert main(["check", "--root", str(tmp_path), "--json"]) == 1
    assert json.loads(capsys.readouterr().out) == [
        {"doc": "README.md", "line": 1, "target": "gone.md", "kind": "link"}
    ]


def test_a_root_that_is_not_a_folder_is_refused(tmp_path, capsys):
    assert main(["check", "--root", str(tmp_path / "nowhere")]) == 2
    assert "is not a folder" in capsys.readouterr().err


def test_excludes_from_the_root_add_to_defaults_and_command_line_globs(tmp_path, capsys):
    write(tmp_path, "pyproject.toml", '[tool.atlasx]\nexclude = ["drafts/*", "notes/*"]\n')
    for doc in ("CHANGELOG.md", "drafts/a.md", "notes/b.md", "local.md", "preview.md", "README.md"):
        write(tmp_path, doc, "[x](gone.md)\n")
    args = ["check", "--root", str(tmp_path), "--exclude", "local.md", "--exclude", "preview.md"]
    assert main(args) == 1
    assert capsys.readouterr().out.splitlines() == [
        "README.md:1: gone.md does not exist",
        "1 reference to a missing file in 1 of 1 Markdown file",
    ]


@pytest.mark.parametrize(
    ("config", "flags"),
    [
        ("[tool.atlasx]\nlinks-only = true", []),
        ("[tool.atlasx]\nlinks-only = false", ["--links-only"]),
    ],
)
def test_either_source_can_enable_links_only(tmp_path, capsys, config, flags):
    write(tmp_path, "pyproject.toml", config)
    write(tmp_path, "src/app.py")
    write(tmp_path, "README.md", "`src/gone.py` [x](gone.md)\n")
    assert main(["check", "--root", str(tmp_path), "--json", *flags]) == 1
    assert json.loads(capsys.readouterr().out) == [
        {"doc": "README.md", "line": 1, "target": "gone.md", "kind": "link"}
    ]


def test_unrelated_settings_do_not_change_the_checks(tmp_path, capsys):
    write(tmp_path, "pyproject.toml", '[tool.other]\nexclude = ["*.md"]\nlinks-only = true\n')
    write(tmp_path, "src/app.py")
    write(tmp_path, "README.md", "`src/gone.py`\n")
    assert main(["check", "--root", str(tmp_path)]) == 1
    assert "src/gone.py does not exist" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("config", "problem"),
    [
        ("[tool.atlasx", "pyproject.toml"),
        ("tool = 1", "tool"),
        ("[tool]\natlasx = false", "tool.atlasx"),
        ('[tool.atlasx]\nexclude = "*.md"', "exclude"),
        ('[tool.atlasx]\nexclude = ["*.md", 1]', "exclude"),
        ('[tool.atlasx]\nlinks-only = "false"', "links-only"),
        ("[tool.atlasx]\nlinks-only = 1", "links-only"),
        ("[tool.atlasx]\nlinks_only = true", "links_only"),
    ],
)
def test_invalid_settings_are_reported_on_stderr(tmp_path, capsys, config, problem):
    write(tmp_path, "pyproject.toml", config)
    assert main(["check", "--root", str(tmp_path), "--json", "--links-only"]) == 2
    output = capsys.readouterr()
    assert not output.out
    assert "pyproject.toml" in output.err
    assert problem in output.err


def test_a_name_inside_an_existing_package_is_not_a_missing_file(tmp_path):
    write(tmp_path, "internal/layout/layout.go")
    write(
        tmp_path, "README.md", "`internal/layout.AppID` `internal/gone.Thing` `internal/old.md`\n"
    )
    assert found(tmp_path) == [
        ("README.md", 1, "internal/gone.Thing", "code"),
        ("README.md", 1, "internal/old.md", "code"),
    ]


def test_a_shortened_path_is_skipped(tmp_path):
    write(tmp_path, "apps/a.kt")
    write(tmp_path, "README.md", "`apps/mobile/.../Player.kt` `apps/./gone.kt`\n")
    assert found(tmp_path) == []


def test_a_link_written_as_code_is_not_a_link(tmp_path):
    write(tmp_path, "README.md", "Write `[the guide](docs/guide.md)` to link it.\n")
    assert found(tmp_path) == []


def test_what_is_between_more_backticks_shows_how_it_is_written(tmp_path):
    write(
        tmp_path,
        "README.md",
        "Write ``[`Ledger`](docs/gone.md)`` or ``` a `docs/went.md` ```.\n"
        "Not ``closed, [so](docs/left.md) and `docs/off.md`.\n",
    )
    write(tmp_path, "docs/guide.md")
    assert found(tmp_path) == [
        ("README.md", 2, "docs/left.md", "link"),
        ("README.md", 2, "docs/off.md", "code"),
    ]


def test_what_a_package_manager_installs_is_no_file_of_the_repository(tmp_path):
    write(tmp_path, "web/docs/guide.md", "`./node_modules/a/b.json` `web/node_modules/.bin/a`\n")
    assert found(tmp_path) == []


@needs_git
def test_a_file_deleted_but_not_yet_committed_is_missing(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    write(tmp_path, "src/old.py")
    write(tmp_path, "README.md", "See `src/old.py` and [it](src/old.py).\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.com",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-q",
            "-m",
            "x",
        ],
        check=True,
    )
    (tmp_path / "src" / "old.py").unlink()
    assert found(tmp_path) == [("README.md", 1, "src/old.py", "link")]


def test_an_indented_fence_is_still_a_fence(tmp_path):
    write(tmp_path, "README.md", "1. Run:\n\n   ```sh\n   cat [x](gone.md)\n   ```\n[y](lost.md)\n")
    assert found(tmp_path) == [("README.md", 6, "lost.md", "link")]


def test_the_command_colours_only_when_asked(tmp_path, capsys, monkeypatch):
    write(tmp_path, "README.md", "[x](gone.md)\n")
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.delenv("NO_COLOR", raising=False)
    main(["check", "--root", str(tmp_path)])
    assert capsys.readouterr().out.splitlines() == [
        "README.md:1: \x1b[1;31mgone.md\x1b[0m does not exist",
        "\x1b[1;31m1 reference to a missing file in 1 of 1 Markdown file\x1b[0m",
    ]
    monkeypatch.setenv("FORCE_COLOR", "0")
    main(["check", "--root", str(tmp_path)])
    assert "\x1b" not in capsys.readouterr().out
    monkeypatch.setenv("FORCE_COLOR", "1")
    main(["check", "--root", str(tmp_path), "--json"])
    assert "\x1b" not in capsys.readouterr().out


def test_the_command_prints_github_annotations(tmp_path, capsys):
    write(tmp_path, "README.md", "[x](gone.md)\n")
    assert main(["check", "--root", str(tmp_path), "--format", "github"]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "::error file=README.md,line=1::gone.md does not exist",
        "1 reference to a missing file in 1 of 1 Markdown file",
    ]


def test_github_annotations_escape_the_file_name(tmp_path, capsys):
    write(tmp_path, "docs/100%,old.md", "[x](gone.md)\n")
    assert main(["check", "--root", str(tmp_path), "--format", "github"]) == 1
    assert capsys.readouterr().out.splitlines()[0] == (
        "::error file=docs/100%25%2Cold.md,line=1::docs/gone.md does not exist"
    )


def test_github_format_with_nothing_missing_prints_only_the_count(tmp_path, capsys):
    write(tmp_path, "README.md", "[x](docs/a.md)\n")
    write(tmp_path, "docs/a.md")
    assert main(["check", "--root", str(tmp_path), "--format", "github"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "No references to missing files in 2 Markdown files"
    ]


def test_json_and_github_format_together_are_refused(tmp_path, capsys):
    write(tmp_path, "README.md", "[x](gone.md)\n")
    assert main(["check", "--root", str(tmp_path), "--json", "--format", "github"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "--json cannot be combined with --format github" in captured.err


def test_git_paths_reject_case_mismatches_even_on_case_insensitive_disks(tmp_path, monkeypatch):
    from pathlib import Path

    from atlasx.check import Tree

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "Docs").mkdir()
    (tmp_path / "Docs" / "Setup.md").write_text("# Setup\n", encoding="utf-8")
    tree = Tree(tmp_path)
    monkeypatch.setattr(Path, "exists", lambda self: True)
    assert tree.exists("Docs/Setup.md")
    assert not tree.exists("Docs/setup.md")
    assert not tree.exists("docs")
    assert tree.exists("untracked-output.html")


def test_a_link_wrapped_onto_the_next_line_is_checked(tmp_path):
    write(tmp_path, "docs/real.md")
    write(
        tmp_path,
        "README.md",
        "See the [development\nguide](docs/guide.md) first, and the [real\nguide](docs/real.md).\n",
    )
    assert found(tmp_path) == [("README.md", 2, "docs/guide.md", "link")]


def test_a_link_wrapped_twice_is_reported_on_the_line_of_its_target(tmp_path):
    write(
        tmp_path,
        "README.md",
        "Intro.\n\nRead [the long\ndevelopment\nguide](docs/guide.md) before you start.\n",
    )
    assert found(tmp_path) == [("README.md", 5, "docs/guide.md", "link")]


def test_a_bracket_that_closes_no_link_is_not_joined_to_a_later_target(tmp_path):
    write(
        tmp_path,
        "README.md",
        "A [note\nthat ends] here, then later text\nand a plain ](docs/gone.md) fragment.\n",
    )
    assert found(tmp_path) == []


def test_a_wrapped_link_stops_at_the_end_of_its_paragraph(tmp_path):
    write(tmp_path, "README.md", "An open [bracket\n\nguide](docs/guide.md) in the next one.\n")
    write(tmp_path, "docs/notes.md", "A [heading break\n# Title\nguide](gone.md)\n")
    write(tmp_path, "docs/fence.md", "A [fence break\n```\ncode\n```\nguide](gone.md)\n")
    assert found(tmp_path) == []


def test_the_ignore_marker_on_the_target_line_still_silences_a_wrapped_link(tmp_path):
    write(
        tmp_path,
        "README.md",
        "See the [development\nguide](docs/guide.md) <!-- atlasx: ignore -->\n",
    )
    assert found(tmp_path) == []


def test_html_attributes_are_checked_as_links(tmp_path):
    write(
        tmp_path,
        "docs/guide.md",
        "<picture>\n"
        '  <source srcset="present.webp 1x, ignored.webp 2x">\n'
        '  <source srcset="missing.webp 1x, ignored.webp 2x">\n'
        "  <img src='missing.png' alt=\"literal src='not-a-link.png'\">\n"
        "</picture>\n"
        '<a href="../manual.html">Manual</a>\n'
        '<img src="https://example.com/photo.png">\n'
        '`<img src="in-code.png">`\n'
        '```html\n<img src="in-fence.png">\n```\n',
    )
    write(tmp_path, "docs/present.webp")
    assert found(tmp_path, links_only=True) == [
        ("docs/guide.md", 3, "docs/missing.webp", "link"),
        ("docs/guide.md", 4, "docs/missing.png", "link"),
        ("docs/guide.md", 6, "manual.html", "link"),
    ]


def test_gitlab_format_reports_findings_and_stable_fingerprints(tmp_path: Path, capsys) -> None:
    doc = tmp_path / "README.md"
    doc.write_text("See [one](src/missing.py)\nand [two](src/missing.py)\n", encoding="utf-8")
    code = main(["check", "--root", str(tmp_path), "--format", "gitlab"])
    captured = capsys.readouterr()
    assert code == 1
    assert captured.err.strip()
    first = json.loads(captured.out)
    assert len(first) == 2
    assert first[0]["check_name"] == "atlasx-link"
    assert first[0]["severity"] == "major"
    assert first[0]["location"] == {"path": "README.md", "lines": {"begin": 1}}
    assert first[0]["fingerprint"] != first[1]["fingerprint"]

    # Shifting the line number keeps fingerprints identical.
    doc.write_text("\n\nSee [one](src/missing.py)\nand [two](src/missing.py)\n", encoding="utf-8")
    code = main(["check", "--root", str(tmp_path), "--format", "gitlab"])
    captured = capsys.readouterr()
    assert code == 1
    second = json.loads(captured.out)
    assert [e["location"]["lines"]["begin"] for e in second] == [3, 4]
    assert [e["fingerprint"] for e in second] == [e["fingerprint"] for e in first]


def test_gitlab_format_empty_and_json_conflict(tmp_path: Path, capsys) -> None:
    (tmp_path / "README.md").write_text("No broken paths.\n", encoding="utf-8")
    code = main(["check", "--root", str(tmp_path), "--format", "gitlab"])
    captured = capsys.readouterr()
    assert code == 0
    assert json.loads(captured.out) == []
    assert captured.err.strip()

    assert main(["check", "--root", str(tmp_path), "--json", "--format", "gitlab"]) == 2
    assert "--json cannot be combined with --format gitlab" in capsys.readouterr().err


def gitlab(root: Path, capsys, *options: str) -> list[dict]:
    """The report that is printed for GitLab, and nothing else with it."""
    main(["check", "--root", str(root), "--format", "gitlab", *options])
    return json.loads(capsys.readouterr().out)


def test_mending_one_finding_leaves_the_others_as_they_were(tmp_path, capsys):
    """GitLab then says that one is resolved, and that none is new."""
    write(tmp_path, "README.md", "See [it](docs/gone.md).\nOr read `docs/gone.md`.\n")
    write(tmp_path, "docs/guide.md", "Read `docs/gone.md` and `docs/went.md`.\n")
    before = gitlab(tmp_path, capsys)
    assert len({each["fingerprint"] for each in before}) == 4
    write(tmp_path, "README.md", "See it there.\nOr read `docs/gone.md`.\n")
    assert gitlab(tmp_path, capsys) == before[1:]


@needs_git
def test_a_fingerprint_stays_the_same_when_the_words_change(tmp_path, capsys):
    """git knows where a file went only once that is staged, and the finding is the same one."""
    write(tmp_path, "README.md", "Read `docs/old.md`.\n")
    write(tmp_path, "docs/old.md", "How it is set up.\n")

    def git(*args: str) -> None:
        who = ("-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false")
        subprocess.run(["git", "-C", str(tmp_path), *who, *args], check=True, capture_output=True)

    git("init", "-q")
    git("add", "-A")
    git("commit", "-q", "-m", "x")
    (tmp_path / "docs/old.md").rename(tmp_path / "docs/new.md")
    (before,) = gitlab(tmp_path, capsys)
    git("add", "-A")
    (after,) = gitlab(tmp_path, capsys)
    assert before["description"] == "docs/old.md does not exist"
    assert after["description"] == "docs/old.md does not exist (now docs/new.md)"
    assert after["fingerprint"] == before["fingerprint"]


@needs_git
def test_github_and_gitlab_are_given_paths_from_the_top_of_the_repository(tmp_path, capsys):
    """Both show a finding on the file that is called so from there, whatever --root is."""
    for site in ("web", "help"):
        write(tmp_path, f"{site}/docs/guide.md", "See [it](gone.md).\n")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    assert main(["check", "--root", str(tmp_path / "web"), "--format", "github"]) == 1
    assert capsys.readouterr().out.splitlines()[0] == (
        "::error file=web/docs/guide.md,line=1::docs/gone.md does not exist"
    )
    (web,) = gitlab(tmp_path / "web", capsys)
    (help_,) = gitlab(tmp_path / "help", capsys)
    assert web["location"]["path"] == "web/docs/guide.md"
    assert web["fingerprint"] != help_["fingerprint"]


@needs_git
def test_missing_file_reports_staged_and_committed_git_renames(tmp_path: Path, capsys) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "Test")
    git("config", "commit.gpgsign", "false")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "old.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "src" / "a.py").write_text("y = 2\n", encoding="utf-8")
    write(tmp_path, "README.md", "See [old](src/old.py)\nand [a](src/a.py)\n")
    git("add", ".")
    git("commit", "-m", "init")

    git("mv", "src/old.py", "src/new.py")
    git("commit", "-m", "rename old to new")

    git("mv", "src/a.py", "src/b.py")

    code = main(["check", "--root", str(tmp_path), "--json"])
    assert code == 1
    data = json.loads(capsys.readouterr().out)
    by_target = {e["target"]: e.get("moved_to", "") for e in data}
    assert by_target["src/old.py"] == "src/new.py"
    assert by_target["src/a.py"] == "src/b.py"

    code = main(["check", "--root", str(tmp_path)])
    assert code == 1
    out = capsys.readouterr().out
    assert "src/old.py does not exist (now src/new.py)" in out
    assert "src/a.py does not exist (now src/b.py)" in out
