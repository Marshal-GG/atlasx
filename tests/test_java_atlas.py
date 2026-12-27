"""The atlas of Java files together: what a package gives, who depends on a name, which tests cover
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


MONEY = {
    "src/shop/money/Ledger.java": (
        "package shop.money;\npublic class Ledger { public static int LIMIT; public void post() {} "
        "public static class Row {} }\nclass Till {}\n"
    ),
}
LEDGER = "src/shop/money/Ledger.java"


@pytest.mark.parametrize(
    ("text", "how"),
    [
        ("package shop.money;\nclass A { Ledger a; }", "uses Ledger without an import"),
        ("package app;\nimport shop.money.Ledger;\nclass A {}", "imports Ledger from shop.money"),
        (
            "package app;\nimport shop.money.*;\nclass A { Ledger a; }",
            "imports Ledger from shop.money",
        ),
        ("package app;\nclass A { shop.money.Ledger a; }", "imports Ledger from shop.money"),
        (
            "package app;\nimport shop.money.Ledger.Row;\nclass A {}",
            "imports Ledger from shop.money",
        ),
        (
            "package app;\nimport static shop.money.Ledger.LIMIT;\nclass A {}",
            "imports Ledger from shop.money",
        ),
        (
            "package app;\nimport static shop.money.Ledger.*;\nclass A {}",
            "imports Ledger from shop.money",
        ),
    ],
)
def test_a_name_comes_from_the_file_of_its_package_that_defines_it(tmp_path, text, how):
    write(tmp_path, {**MONEY, "src/A.java": text})
    assert dependents(tmp_path, "Ledger") == [("src/A.java", how)]
    assert [name for name, _ in dependents(tmp_path, LEDGER)] == ["src/A.java"]


@pytest.mark.parametrize(
    "text",
    [
        "package app;\nclass A { Ledger a; }",
        "package app;\nimport other.*;\nclass A { Ledger a; }",
        "package app;\nimport shop.money.*;\nimport other.Ledger;\nclass A { Ledger a; }",
        "package app;\nimport shop.money.*;\nclass A { Till a; }",
        "package app;\nimport shop.money.*;\nclass A { class Ledger {} Ledger a; }",
        "package app;\nimport shop.money.*;\nclass A<Ledger> { Ledger a; }",
        "package shop.money;\nclass A { Object a = page.Ledger; }",
        "package shop.money;\nclass Ledger2 { void f() { class Ledger {} new Ledger(); } }",
    ],
)
def test_a_name_that_is_not_that_file_s_makes_no_dependent(tmp_path, text):
    write(tmp_path, {**MONEY, "src/A.java": text})
    assert dependents(tmp_path, LEDGER) == []


def test_what_is_not_public_is_seen_in_its_package_alone(tmp_path):
    write(
        tmp_path,
        {
            **MONEY,
            "src/In.java": "package shop.money;\nclass In { Till a; }\n",
            "src/Out.java": "package app;\nimport shop.money.*;\nclass Out { Till a; }\n",
        },
    )
    assert [name for name, _ in dependents(tmp_path, "Till")] == ["src/In.java"]


def test_what_a_class_extends_is_not_what_it_has_from_there(tmp_path):
    base = "package shop;\npublic interface Builder { interface Builder {} }\n"
    write(
        tmp_path,
        {
            "src/Builder.java": base,
            "src/Page.java": "package shop;\nclass Page implements Builder { class Builder {} }\n",
            "src/Row.java": "package shop;\nclass Row { class In implements Builder {} }\n",
            "src/Base.java": "package shop;\nclass Base { class Cell {} }\n",
            "src/Cell.java": "package shop;\nclass Cell {}\n",
            "src/Has.java": "package shop;\nclass Has extends Base { Cell a; }\n",
        },
    )
    assert [name for name, _ in dependents(tmp_path, "src/Builder.java")] == ["src/Page.java"]
    assert dependents(tmp_path, "src/Cell.java") == []


def test_projects_in_one_folder_are_built_together(tmp_path):
    ledger = "package shop;\npublic class Ledger {}\n"
    uses = "package shop;\nclass LedgerTest { Ledger a; }\n"
    files = {
        f"{root}{name}": text
        for root in ("", "android/")
        for name, text in {
            "core/pom.xml": "",
            "core/src/Ledger.java": ledger,
            "tests/pom.xml": "",
            "tests/src/LedgerTest.java": uses,
        }.items()
    }
    write(tmp_path, {**files, "other/far/pom.xml": "", "other/far/src/LedgerTest.java": uses})
    found = [name for name, _ in dependents(tmp_path, "core/src/Ledger.java")]
    assert found == ["tests/src/LedgerTest.java"]
    found = [name for name, _ in dependents(tmp_path, "android/core/src/Ledger.java")]
    assert found == ["android/tests/src/LedgerTest.java"]
    write(tmp_path, {"more/pom.xml": "", "more/src/Ledger.java": ledger})
    assert dependents(tmp_path, "core/src/Ledger.java") == []


def test_a_member_is_taken_with_its_class(tmp_path):
    write(
        tmp_path,
        {
            **MONEY,
            "src/A.java": "package shop.money;\nclass A { void f(Ledger a) { a.post(); } }\n",
            "src/B.java": "package shop.money;\nclass B { Ledger a; }\n",
            "src/C.java": "package shop.money;\nclass C { void f() { a.post(); } }\n",
            "src/D.java": "import static shop.money.Ledger.LIMIT;\nclass D {}\n",
        },
    )
    assert [name for name, _ in dependents(tmp_path, "Ledger.post")] == ["src/A.java"]
    assert [name for name, _ in dependents(tmp_path, "Ledger.LIMIT")] == ["src/D.java"]


def test_tests_that_cover_a_file_or_a_name_are_counted(tmp_path):
    write(
        tmp_path,
        {
            **MONEY,
            "test/LedgerTest.java": (
                "package shop.money;\nclass LedgerTest { @Test void a() { Ledger.post(); } }\n"
            ),
            "test/OtherTest.java": "package shop.money;\nclass OtherTest { @Test void a() {} }\n",
        },
    )
    found = questions.tests(known(tmp_path), "Ledger.post")
    assert [(row["file"], row["what"]) for row in found.rows] == [
        ("test/LedgerTest.java", "1 test; uses Ledger without an import")
    ]
    found = questions.tests(known(tmp_path), LEDGER)
    assert [row["file"] for row in found.rows] == ["test/LedgerTest.java"]


@pytest.mark.parametrize(
    ("written", "found"),
    [
        ("Ledger.post", True),
        ("Ledger#post", True),
        ("Ledger::post", True),
        ("Ledger#post(int)", True),
        ("shop.money.Ledger.post()", True),
        ("money.Ledger#post", True),
        ("other.Ledger.post", False),
    ],
)
def test_docs_name_a_member_with_its_class_and_package(tmp_path, written, found):
    write(tmp_path, {**MONEY, "README.md": f"See `{written}`.\n"})
    rows = questions.docs(known(tmp_path), "Ledger.post").rows
    assert [row["file"] for row in rows] == (["README.md"] if found else [])


def test_what_two_files_define_is_a_question_and_an_answer_says_what_is_not_seen(tmp_path):
    write(tmp_path, {"a/Page.java": "record Page() {}", "b/Page.java": "record Page() {}"})
    rows = questions.duplicates(known(tmp_path)).rows
    assert [row["what"] for row in rows] == ["record Page (2 files)"] * 2
    note = questions.dependents(known(tmp_path), "Page").note
    assert "In Java, a file that uses a member" in note
