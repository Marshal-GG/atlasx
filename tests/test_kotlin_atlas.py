"""The atlas of Kotlin files together: which file a name comes from, who depends on it, which
tests cover it, and which docs name it."""

from pathlib import Path

import pytest

from atlasx import atlas, questions


def write(root: Path, files: dict[str, str]) -> Path:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def known(root: Path, **settings) -> questions.Atlas:
    chosen = atlas.Settings(**settings)
    return questions.Atlas(atlas.refresh(root, chosen).index, chosen)


def users(root: Path, name: str) -> dict[str, str]:
    """What the files that depend on [name] do with it, less the one that defines it."""
    rows = questions.dependents(known(root), name).rows
    return {row["file"]: row["what"] for row in rows if "in its own" not in row["what"]}


MONEY = """\
package shop.money
fun refund() = 1
class Ledger { val total = 1; fun post() {} ; companion object { val most = 1 } }
fun Ledger.shown() = 1
enum class Colour { RED }
"""


@pytest.mark.parametrize(
    ("text", "how"),
    [
        ("import shop.money.refund", "imports refund from shop.money"),
        ("import shop.money.refund as give", "imports refund from shop.money"),
        ("import shop.money.*\nfun f() = refund()", "imports refund from shop.money"),
        ("fun f() = shop.money.refund()", "imports refund from shop.money"),
        ("package shop.money\nfun f() = refund()", "uses refund without an import"),
        ('package shop.money\nval a = "${refund()}"', "uses refund without an import"),
    ],
)
def test_a_name_comes_from_the_file_of_its_package_that_defines_it(tmp_path, text, how):
    write(tmp_path, {"src/Money.kt": MONEY, "src/App.kt": text})
    assert users(tmp_path, "refund") == {"src/App.kt": how}


@pytest.mark.parametrize(
    "text",
    [
        "fun f() = refund()",
        "package shop\nfun f() = refund()",
        "import shop.money.*",
        "import shop.rates.refund",
        "import shop.rates.refund\nimport shop.money.*\nfun f() = refund()",
        "package shop.money\nprivate fun refund() = 1\nval a = refund()",
        "package shop.money\nfun f(refund: Int) = refund",
        "package shop.money\nclass A { fun refund() = 1; val b = refund() }",
        "package shop.money\nopen class A { fun refund() = 1 }\nclass B : A() { val b = refund() }",
        "package shop.money\n// refund()\nval a = 1",
        "package shop.money\nval a = x.refund()",
    ],
)
def test_a_name_that_is_not_that_file_s_makes_no_dependent(tmp_path, text):
    write(
        tmp_path,
        {
            "src/Money.kt": MONEY,
            "src/Rates.kt": "package shop.rates\nfun refund() = 1\n",
            "src/App.kt": text,
        },
    )
    assert "src/App.kt" not in users(tmp_path, "money.refund")


def test_what_a_class_has_from_a_class_of_another_file_is_its_own(tmp_path):
    write(
        tmp_path,
        {
            "src/Money.kt": MONEY,
            "src/Base.kt": "package shop.base\nopen class Base { fun refund() = 1 }\n",
            "src/Middle.kt": "package shop.base\nopen class Middle : Base()\n",
            "src/App.kt": "package shop.money\nimport shop.base.Middle\n"
            "class App : Middle() { val a = refund() }\n",
        },
    )
    assert users(tmp_path, "money.refund") == {}


def test_a_member_is_taken_with_its_class(tmp_path):
    write(
        tmp_path,
        {
            "src/Money.kt": MONEY,
            "src/A.kt": "import shop.money.Ledger\nval a = Ledger().total\n",
            "src/B.kt": "import shop.money.Ledger\nval a = Ledger()\n",
            "src/C.kt": "import shop.money.Ledger.Companion.most\nval a = most\n",
            "src/D.kt": "import shop.money.Colour.RED\nval a = RED\n",
            "src/E.kt": "import shop.money.Colour.*\nval a = RED\n",
        },
    )
    assert set(users(tmp_path, "Ledger.total")) == {"src/A.kt"}
    assert set(users(tmp_path, "Ledger")) == {"src/A.kt", "src/B.kt", "src/C.kt"}
    assert set(users(tmp_path, "Ledger.most")) == {"src/C.kt"}
    assert set(users(tmp_path, "Colour.RED")) == {"src/D.kt", "src/E.kt"}


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("import shop.money.shown\nval a = x.shown()", True),
        ("import shop.money.*\nval a = x.shown()", True),
        ("package shop.money\nval a = x.shown()", True),
        ("val a = x.shown()", False),
        # It may be a member of what stands before it.
        ("package shop.money\nclass Page { fun shown() = 1 }\nval a = Page().shown()", False),
    ],
)
def test_an_extension_is_used_after_a_dot(tmp_path, text, found):
    write(tmp_path, {"src/Money.kt": MONEY, "src/App.kt": text})
    assert ("src/App.kt" in users(tmp_path, "shown")) is found


def test_an_extension_that_a_value_may_have_itself_says_nothing_without_an_import(tmp_path):
    write(
        tmp_path,
        {
            "src/Money.kt": "package shop.money\nfun Ledger.close() = 1\n",
            "src/A.kt": "package shop.money\nval a = x.close()\n",
            "src/B.kt": "import shop.money.close\nval a = x.close()\n",
        },
    )
    assert set(users(tmp_path, "close")) == {"src/B.kt"}


def test_a_name_of_two_projects_is_the_one_of_its_own(tmp_path):
    main = "package shop\nclass Main\nfun start() = 1\n"
    write(
        tmp_path,
        {
            "one/build.gradle.kts": "",
            "one/src/main/kotlin/Main.kt": main,
            "one/src/test/kotlin/Use.kt": "package shop\nval a = Main()\n",
            "two/build.gradle": "",
            "two/src/Main.kt": main,
            "two/src/Use.kt": "package shop\nval a = Main()\n",
            "three/build.gradle.kts": "",
            "three/src/Use.kt": "package shop\nval a = Main()\n",
        },
    )
    found = known(tmp_path)
    into = {(edge.importer, edge.target) for edge in found.edges}
    assert into == {
        ("one/src/test/kotlin/Use.kt", "one/src/main/kotlin/Main.kt"),
        ("two/src/Use.kt", "two/src/Main.kt"),
    }


def test_the_source_folders_of_one_project_may_each_define_a_name(tmp_path):
    write(
        tmp_path,
        {
            "build.gradle.kts": "",
            "money/src/commonMain/Money.kt": "package shop\nexpect fun refund(): Int\n",
            "money/src/jvmMain/Money.jvm.kt": "package shop\nactual fun refund() = 1\n",
            "money/src/jsMain/Money.js.kt": "package shop\nactual fun refund() = 2\n",
            "till/src/Till.kt": "import shop.refund\n",
        },
    )
    assert set(users(tmp_path, "refund")) == {"till/src/Till.kt"}
    assert questions.duplicates(known(tmp_path)).rows == []


def test_what_is_internal_to_a_project_is_seen_in_another_only_by_name(tmp_path):
    write(
        tmp_path,
        {
            "one/build.gradle.kts": "",
            "one/Money.kt": "package shop\ninternal fun refund() = 1\n",
            "one/Use.kt": "package shop\nval a = refund()\n",
            "two/build.gradle.kts": "",
            "two/Use.kt": "package shop\nval a = refund()\n",
            "two/Named.kt": "import shop.refund\nval a = refund()\n",
        },
    )
    assert set(users(tmp_path, "refund")) == {"one/Use.kt", "two/Named.kt"}


def test_tests_that_cover_a_file_or_a_name_are_counted(tmp_path):
    write(
        tmp_path,
        {
            "src/main/kotlin/Money.kt": MONEY,
            "src/test/kotlin/MoneyTest.kt": "package shop.money\n"
            "class MoneyTest { @Test fun a() { refund() }\n@Test fun b() { Ledger() } }\n",
            "src/main/kotlin/App.kt": "import shop.money.refund\n",
        },
    )
    found = questions.tests(known(tmp_path), "refund")
    assert [(row["file"], row["line"], row["what"]) for row in found.rows] == [
        ("src/test/kotlin/MoneyTest.kt", None, "2 tests; uses refund without an import")
    ]
    found = questions.tests(known(tmp_path), "src/main/kotlin/Money.kt")
    assert [row["what"] for row in found.rows] == [
        "2 tests; uses Ledger and refund without an import"
    ]


@pytest.mark.parametrize(
    ("written", "name", "found"),
    [
        ("Ledger.post()", "Ledger.post", True),
        ("Ledger#post", "Ledger.post", True),
        ("Ledger::post", "Ledger.post", True),
        ("shop.money.Ledger", "Ledger", True),
        ("money.refund()", "refund", True),
        ("shop.refund()", "refund", False),
        ("Ledger.shown()", "shown", True),
        ("Page.shown()", "shown", False),
    ],
)
def test_docs_name_a_definition_by_its_package_or_what_it_extends(tmp_path, written, name, found):
    write(tmp_path, {"src/Money.kt": MONEY, "README.md": f"See `{written}`.\n"})
    rows = questions.docs(known(tmp_path), name).rows
    assert ([row["file"] for row in rows] == ["README.md"]) is found


def test_what_two_files_define_is_a_question_and_an_answer_says_what_is_not_seen(tmp_path):
    write(
        tmp_path,
        {"src/Money.kt": MONEY, "src/Rates.kt": "package shop.rates\nfun refund() = 1\n"},
    )
    found = questions.duplicates(known(tmp_path))
    assert [row["file"] for row in found.rows] == ["src/Money.kt", "src/Rates.kt"]
    assert (
        "In Kotlin, a file that uses a member"
        in questions.dependents(known(tmp_path), "Ledger").note
    )


def test_what_is_private_to_a_file_is_not_taken_from_it(tmp_path):
    write(
        tmp_path,
        {
            "src/Money.kt": "package shop\nprivate fun refund() = 1\nval a = refund()\n",
            "src/App.kt": "package shop\nval b = refund()\n",
        },
    )
    assert users(tmp_path, "refund") == {}
