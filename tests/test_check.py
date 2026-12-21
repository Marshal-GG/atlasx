import json
import shutil
import subprocess
from pathlib import Path

import pytest

from atlasx.check import check
from atlasx.cli import main


def write(root: Path, relative: str, text: str = "") -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def found(root: Path, **options) -> list[tuple[str, int, str, str]]:
    findings, _ = check(root, **options)
    return [(f.doc, f.line, f.target, f.kind) for f in findings]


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
        "A claim.[^1]\n\n[^1]: Some text, and [the guide](docs/gone.md).\n",
    )
    assert found(tmp_path) == [("README.md", 3, "docs/gone.md", "link")]


def test_a_link_out_of_the_repository_is_skipped(tmp_path):
    write(tmp_path, "README.md", "[x](../elsewhere.md)\n")
    assert found(tmp_path) == []


def test_a_path_written_as_code_is_checked(tmp_path):
    write(tmp_path, "README.md", "The rule is in `src/rules.py`; it was in `src/old.py:42`.\n")
    write(tmp_path, "src/rules.py")
    assert found(tmp_path) == [("README.md", 1, "src/old.py", "code")]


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


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_in_a_git_repository_ignored_docs_are_not_read(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    write(tmp_path, ".gitignore", "notes/\n")
    write(tmp_path, "notes/draft.md", "[x](gone.md)\n")
    write(tmp_path, "README.md", "[x](gone.md)\n")
    assert found(tmp_path) == [("README.md", 1, "gone.md", "link")]


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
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


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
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
