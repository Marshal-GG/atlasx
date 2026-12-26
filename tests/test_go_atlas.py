"""The atlas of Go files together: what a package gives, who depends on a name, which tests cover
it, and which docs name it."""

from pathlib import Path

import pytest

from atlasx import atlas, questions


def write(root: Path, files: dict[str, str]) -> Path:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def known(root: Path) -> questions.Atlas:
    settings = atlas.Settings()
    return questions.Atlas(atlas.refresh(root, settings).index, settings)


def dependents(root: Path, name: str) -> list[tuple[str, str]]:
    found = questions.dependents(known(root), name)
    return [(row["file"], row["what"]) for row in found.rows]


SHOP = {
    "go.mod": "module a.b/shop\n",
    "money/ledger.go": "package money\ntype Ledger struct { Balance int }\nconst Key = 1\n",
    "money/post.go": "package money\nfunc (l *Ledger) Post() {}\nfunc Refund() {}\n",
}
IMPORT = 'package app\nimport "a.b/shop/money"\n'


@pytest.mark.parametrize(
    ("path", "text", "how"),
    [
        ("app/app.go", IMPORT + "var l money.Ledger\n", "imports Ledger from a.b/shop/money"),
        (
            "app/app.go",
            'package app\nimport m "a.b/shop/money"\nvar l = m.Ledger{}\n',
            "imports Ledger from a.b/shop/money",
        ),
        (
            "app/app.go",
            'package app\nimport . "a.b/shop/money"\nvar l = Ledger{}\n',
            "imports Ledger from a.b/shop/money",
        ),
        ("money/app.go", "package money\nvar l Ledger\n", "uses Ledger without an import"),
        (
            "money/app_test.go",
            'package money_test\nimport "a.b/shop/money"\nvar l money.Ledger\n',
            "imports Ledger from a.b/shop/money",
        ),
    ],
)
def test_a_name_comes_from_the_file_of_its_package_that_defines_it(tmp_path, path, text, how):
    write(tmp_path, {**SHOP, path: text})
    found = [name for name, _ in dependents(tmp_path, "money/ledger.go")]
    assert found == sorted([path, "money/post.go"])
    assert dict(dependents(tmp_path, "Ledger"))[path] == how


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("app/app.go", IMPORT + "var l = money.Other\n"),
        ("app/app.go", 'package app\nimport "a.b/other/money"\nvar l money.Ledger\n'),
        ("app/app.go", 'package app\nimport m "a.b/shop/money"\nvar l money.Ledger\n'),
        ("app/app.go", "package app\nvar l Ledger\n"),
        ("app/app.go", IMPORT + "type Ledger int\nvar l Ledger\n"),
        ("app/app.go", 'package app\nimport . "a.b/shop/money"\ntype Ledger int\nvar l Ledger\n'),
        ("money/app.go", "package main\nvar l Ledger\n"),
        ("money/app_test.go", "package money_test\nvar l Ledger\n"),
        ("money/app.go", "package money\nfunc f(Ledger int) { Ledger() }\n"),
        ("money/app.go", "package money\nvar x = page.Ledger\n"),
    ],
)
def test_a_name_that_is_not_that_package_s_makes_no_dependent(tmp_path, path, text):
    write(tmp_path, {**SHOP, path: text})
    how = dict(dependents(tmp_path, "money.Ledger")).get(path, "")
    assert "import" not in how
    assert path not in dict(dependents(tmp_path, "money/ledger.go"))


def test_a_method_may_stand_in_another_file_than_its_type(tmp_path):
    uses = "var l money.Ledger\nfunc f() { l.Post() }\n"
    write(
        tmp_path,
        {
            **SHOP,
            "app/calls.go": IMPORT + uses,
            "app/holds.go": IMPORT + "var other money.Ledger\n",
            "app/nameless.go": "package app\nfunc g() { l.Post() }\n",
        },
    )
    assert dependents(tmp_path, "Ledger.Post") == [
        ("app/calls.go", "imports Ledger from a.b/shop/money")
    ]
    assert [name for name, _ in dependents(tmp_path, "money/post.go")] == ["app/calls.go"]


def test_a_field_named_in_a_value_is_no_other_name(tmp_path):
    write(
        tmp_path,
        {
            **SHOP,
            "money/types.go": "package money\ntype Page struct { Key int }\n"
            "type Rows map[int]int\n",
            "money/page.go": "package money\nvar p = Page{Key: 1}\n",
            "money/rows.go": "package money\nvar r = Rows{Key: 1}\n",
            "app/rows.go": 'package app\nimport . "a.b/shop/money"\nvar r = Rows{Key: 1}\n',
        },
    )
    found = [name for name, how in dependents(tmp_path, "Key") if "constant" in how]
    assert found == ["app/rows.go", "money/rows.go"]
    assert [name for name, _ in dependents(tmp_path, "Page.Key")] == ["money/page.go"]


def test_what_a_test_defines_is_seen_by_the_tests_of_its_folder(tmp_path):
    write(
        tmp_path,
        {
            **SHOP,
            "money/export_test.go": "package money\nfunc Kept() {}\n",
            "money/a_test.go": "package money\nvar x = Kept()\n",
            "money/b_test.go": 'package money_test\nimport "a.b/shop/money"\n'
            "var x = money.Kept()\n",
            "money/c.go": "package money\nvar y = Kept()\n",
            "app/d_test.go": IMPORT + "var x = money.Kept()\n",
        },
    )
    found = [name for name, _ in dependents(tmp_path, "Kept")]
    assert found == ["money/a_test.go", "money/b_test.go"]


def test_a_program_beside_a_package_does_not_name_it(tmp_path):
    write(
        tmp_path,
        {
            **SHOP,
            "money/a.go": "//go:build ignore\npackage main\nfunc main() {}\n",
            "money/b.go": "//go:build ignore\npackage main\n",
            "money/c.go": "//go:build ignore\npackage main\n",
            "app/app.go": IMPORT + "var l money.Ledger\n",
        },
    )
    assert "app/app.go" in dict(dependents(tmp_path, "Ledger"))


def test_two_modules_of_one_name_are_each_their_own(tmp_path):
    example = {
        "go.mod": "module a.b/example\n",
        "money/m.go": "package money\nfunc Refund() {}\n",
        "app.go": 'package app\nimport "a.b/example/money"\nvar x = money.Refund()\n',
    }
    files = {f"{root}/{name}": text for root in ("one", "two") for name, text in example.items()}
    write(tmp_path, {**files, "three/go.mod": "module a.b/c\n", "three/app.go": example["app.go"]})
    assert [name for name, _ in dependents(tmp_path, "one/money/m.go")] == ["one/app.go"]
    assert [name for name, _ in dependents(tmp_path, "two/money/m.go")] == ["two/app.go"]


def test_a_module_within_a_module_has_its_own_paths(tmp_path):
    write(
        tmp_path,
        {
            **SHOP,
            "tools/go.mod": "module c.d/tools\n",
            "tools/gen/gen.go": "package gen\nfunc Make() {}\n",
            "app/right.go": 'package app\nimport "c.d/tools/gen"\nvar x = gen.Make()\n',
            "app/wrong.go": 'package app\nimport "a.b/shop/tools/gen"\nvar y = gen.Make()\n',
        },
    )
    assert [name for name, _ in dependents(tmp_path, "Make")] == ["app/right.go"]


def test_tests_that_cover_a_file_or_a_name_are_counted(tmp_path):
    write(
        tmp_path,
        {
            **SHOP,
            "money/post_test.go": "package money\nfunc TestA() { Refund() }\nfunc TestB() {}\n",
            "money/other_test.go": "package money\nfunc TestC() {}\n",
        },
    )
    found = questions.tests(known(tmp_path), "Refund")
    assert [(row["file"], row["what"]) for row in found.rows] == [
        ("money/post_test.go", "2 tests; uses Refund without an import")
    ]
    found = questions.tests(known(tmp_path), "money/post.go")
    assert [row["file"] for row in found.rows] == ["money/post_test.go"]


@pytest.mark.parametrize(
    ("written", "found"),
    [
        ("Ledger.Post", True),
        ("(*Ledger).Post", True),
        ("(*Ledger).Post()", True),
        ("money.(*Ledger).Post", True),
        ("money.Ledger.Post()", True),
        ("coins.Ledger.Post()", False),
        ("(Ledger).Post", False),
    ],
)
def test_docs_name_a_method_as_go_writes_it(tmp_path, written, found):
    write(tmp_path, {**SHOP, "README.md": f"See `{written}`.\n"})
    rows = questions.docs(known(tmp_path), "Ledger.Post").rows
    assert [row["file"] for row in rows] == (["README.md"] if found else [])
    rows = questions.find(known(tmp_path), written).rows
    assert [row["what"] for row in rows] == (["method Ledger.Post"] if found else [])


def test_a_package_is_called_by_its_path_and_an_answer_says_what_is_not_seen(tmp_path):
    write(tmp_path, {**SHOP, "app/app.go": IMPORT + "var l money.Ledger\n"})
    for name in ("a.b/shop/money", "shop/money"):
        assert "app/app.go" in dict(dependents(tmp_path, name))
    assert "In Go, a file that uses a method" in questions.dependents(known(tmp_path), "Post").note


def test_main_is_where_a_program_starts_and_no_copy(tmp_path):
    text = "package main\nfunc main() {}\nfunc run() {}\n"
    write(tmp_path, {"go.mod": "module a.b/c\n", "a/a.go": text, "b/b.go": text})
    rows = questions.duplicates(known(tmp_path)).rows
    assert [(row["file"], row["what"]) for row in rows] == [
        ("a/a.go", "function run (2 files)"),
        ("b/b.go", "function run (2 files)"),
    ]


def test_a_member_may_be_called_as_the_files_of_another_language_end(tmp_path):
    write(tmp_path, {"app.py": "class Page:\n    def go(self): pass\n", "README.md": "`Page.go`"})
    assert [row["file"] for row in questions.docs(known(tmp_path), "Page.go").rows] == ["README.md"]
    write(tmp_path, {**SHOP, "Page.go": "package shop\n"})
    assert questions.find(known(tmp_path), "Page.go").rows[0]["file"] == "Page.go"
