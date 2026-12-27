"""The atlas of Swift files together: what a module gives, who depends on a name, which tests cover
it, and which docs name it."""

import os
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
    "Package.swift": 'let package = Package(name: "shop", targets: [.target(name: "Money")])\n',
    "Sources/Money/Ledger.swift": (
        "public struct Ledger { public var rows: [Int] }\nstruct Till {}\nprivate struct Kept {}\n"
    ),
    "Sources/Money/Post.swift": "extension Ledger { public func post() {} }\n",
}
LEDGER = "Sources/Money/Ledger.swift"


@pytest.mark.parametrize(
    ("path", "text", "how"),
    [
        ("Sources/Money/A.swift", "let l = Ledger()\n", "uses Ledger without an import"),
        ("Sources/Money/In/A.swift", "let l = Money.Ledger()\n", "uses Ledger without an import"),
        ("Sources/App/A.swift", "import Money\nlet l = Ledger()\n", "imports Ledger from Money"),
        ("Sources/App/A.swift", "import Money\nlet l: Money.Ledger\n", "imports Ledger from Money"),
        (
            "Sources/App/A.swift",
            "import struct Money.Ledger\nlet l: Ledger\n",
            "imports Ledger from Money",
        ),
    ],
)
def test_a_name_comes_from_the_file_of_its_module_that_defines_it(tmp_path, path, text, how):
    write(tmp_path, {**MONEY, path: text})
    assert dict(dependents(tmp_path, "Ledger"))[path] == how
    assert path in dict(dependents(tmp_path, LEDGER))


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("Sources/App/A.swift", "let l = Ledger()\n"),
        ("Sources/App/A.swift", "import Other\nlet l = Ledger()\n"),
        ("Sources/App/A.swift", "import Money\nprivate struct Ledger {}\nlet l = Ledger()\n"),
        ("Sources/App/A.swift", "import Money\nlet l = Till()\n"),
        ("Sources/App/A.swift", "import struct Money.Other\nlet l = Ledger()\n"),
        ("Sources/App/A.swift", "import Money\nfunc f(Ledger: Int) { Ledger() }\n"),
        ("Sources/Money/A.swift", "let l = Kept()\n"),
        ("Sources/Money/A.swift", "let l = page.Ledger\n"),
        ("Sources/Money/A.swift", "class A { struct Ledger {}\n let l = Ledger() }\n"),
    ],
)
def test_a_name_that_is_not_that_module_s_makes_no_dependent(tmp_path, path, text):
    write(tmp_path, {**MONEY, path: text})
    assert path not in dict(dependents(tmp_path, LEDGER))


def test_what_is_not_public_is_seen_by_the_tests_that_ask(tmp_path):
    write(
        tmp_path,
        {
            **MONEY,
            "Tests/MoneyTests/A.swift": "@testable import Money\nlet t = Till()\n",
            "Tests/MoneyTests/B.swift": "import Money\nlet t = Till()\n",
        },
    )
    assert [name for name, _ in dependents(tmp_path, "Till")] == ["Tests/MoneyTests/A.swift"]


def test_a_name_of_two_modules_is_the_one_that_is_imported(tmp_path):
    write(
        tmp_path,
        {
            **MONEY,
            "Sources/Other/Ledger.swift": "public struct Ledger {}\n",
            "Sources/App/One.swift": "@testable import XCTest\nimport Money\nlet l = Ledger()\n",
            "Sources/App/Both.swift": "import Money\nimport Other\nlet l = Ledger()\n",
            "Sources/App/Said.swift": "import Money\nimport Other\nlet l = Other.Ledger()\n",
        },
    )
    users = [name for name, _ in dependents(tmp_path, LEDGER)]
    assert "Sources/App/One.swift" in users
    assert "Sources/App/Both.swift" not in users
    assert "Sources/App/Said.swift" not in users
    users = [name for name, _ in dependents(tmp_path, "Sources/Other/Ledger.swift")]
    assert users == ["Sources/App/Said.swift"]


def test_a_module_may_give_on_another(tmp_path):
    write(
        tmp_path,
        {
            **MONEY,
            "Sources/All/All.swift": "@_exported import Money\n",
            "Sources/All/Own.swift": "let l = Ledger()\n",
            "Sources/App/A.swift": "import All\nlet l = Ledger()\n",
            "Sources/App/B.swift": "import Half\nlet l = Ledger()\n",
            "Sources/Half/Half.swift": "import Money\n",
        },
    )
    users = [name for name, _ in dependents(tmp_path, "Ledger") if "Money" not in name]
    assert users == ["Sources/All/Own.swift", "Sources/App/A.swift"]


def test_what_an_extension_adds_is_used_with_its_type(tmp_path):
    write(
        tmp_path,
        {
            **MONEY,
            "Sources/App/Calls.swift": "import Money\nfunc f(l: Ledger) { l.post() }\n",
            "Sources/App/Holds.swift": "import Money\nlet l: Ledger\n",
            "Sources/App/Nameless.swift": "import Money\nfunc f() { l.post() }\n",
            "Sources/Money/More.swift": "extension Ledger { func more() { post() } }\n",
        },
    )
    users = [name for name, _ in dependents(tmp_path, "Ledger.post")]
    assert users == ["Sources/App/Calls.swift", "Sources/Money/More.swift"]
    assert [name for name, _ in dependents(tmp_path, "Sources/Money/Post.swift")] == users


def test_what_is_added_to_a_type_of_others_is_known_by_its_word(tmp_path):
    adds = "extension String { public func trimmed() {}; public var count: Int { 1 } }\n"
    write(
        tmp_path,
        {
            **MONEY,
            "Sources/Money/String.swift": adds + "extension String { public func rows() {} }\n",
            "Sources/App/Uses.swift": "import Money\nfunc f() { x.trimmed() }\n",
            "Sources/App/Common.swift": "import Money\nfunc f() { x.count }\n",
            "Sources/App/Member.swift": "import Money\nfunc f() { x.rows() }\n",
            "Sources/App/Blind.swift": "func f() { x.trimmed() }\n",
            "Sources/App/Plain.swift": "import Money\nfunc f() { trimmed() }\n",
        },
    )
    users = [name for name, _ in dependents(tmp_path, "Sources/Money/String.swift")]
    assert users == ["Sources/App/Uses.swift"]
    assert [name for name, _ in dependents(tmp_path, "String.trimmed")] == users


def test_what_a_type_has_from_another_file_is_its_own(tmp_path):
    write(
        tmp_path,
        {
            "Sources/Shop/Free.swift": "func shown() {}\n",
            "Sources/Shop/Base.swift": "class Base { func shown() {} }\n",
            "Sources/Shop/Page.swift": "class Page: Base { func f() { shown() } }\n",
            "Sources/Shop/More.swift": "extension Page { func g() { shown() } }\n",
            "Sources/Shop/Other.swift": "class Other { func f() { shown() } }\n",
        },
    )
    users = [name for name, _ in dependents(tmp_path, "Sources/Shop/Free.swift")]
    assert users == ["Sources/Shop/Other.swift"]


def test_the_module_of_a_file_is_what_its_package_says(tmp_path):
    package = """\
let package = Package(name: "x", targets: [
    .target(name: "Till-Core", path: "Code/Till"), .target(name: "Deep", path: "Code/Till/Deep"),
])
"""
    write(
        tmp_path,
        {
            "x/Package.swift": package,
            "x/Code/Till/A.swift": "public struct A {}\n",
            "x/Code/Till/Deep/B.swift": "public struct B {}\n",
            "x/Sources/Plain/C.swift": "public struct C {}\n",
            "Loose/D.swift": "public struct D {}\n",
            "App/Views/E.swift": "public struct E {}\n",
        },
    )
    write(tmp_path, {"App/Use.swift": "import Views\n"})
    modules = known(tmp_path).modules
    assert {name.rpartition("/")[2]: module for name, module in modules.items()} == {
        "Package.swift": "x",
        "A.swift": "Till_Core",
        "B.swift": "Deep",
        "C.swift": "Plain",
        "D.swift": "Loose",
        "E.swift": "Views",
        "Use.swift": "App",
    }


def test_what_a_package_file_defines_is_no_module_s(tmp_path):
    write(tmp_path, {**MONEY, "A.swift": "let x = package\n"})
    assert "A.swift" not in dict(dependents(tmp_path, "Package.swift"))


@pytest.mark.skipif(os.name == "nt", reason="a link needs a right of its own on Windows")
def test_a_link_to_a_file_of_the_repository_is_not_one_more(tmp_path):
    write(tmp_path, {"Shop/A.swift": "struct A {}\n", "app.py": "def f(): pass\n"})
    (tmp_path / "Sources/Shop").mkdir(parents=True)
    (tmp_path / "Sources/Shop/A.swift").symlink_to("../../Shop/A.swift")
    (tmp_path / "copy.py").symlink_to("app.py")
    assert [row["file"] for row in questions.find(known(tmp_path), "A").rows] == ["Shop/A.swift"]
    assert len(questions.find(known(tmp_path), "f").rows) == 2


def test_tests_that_cover_a_file_or_a_name_are_counted(tmp_path):
    tests = "import Testing\n@testable import Money\n@Test func a() { Till() }\n@Test func b() {}\n"
    write(
        tmp_path,
        {
            **MONEY,
            "Tests/MoneyTests/TillTests.swift": tests,
            "Tests/MoneyTests/OtherTests.swift": "@testable import Money\n@Test func c() {}\n",
        },
    )
    found = questions.tests(known(tmp_path), "Till")
    assert [(row["file"], row["line"], row["what"]) for row in found.rows] == [
        ("Tests/MoneyTests/TillTests.swift", 2, "2 tests; imports Till from Money")
    ]
    found = questions.tests(known(tmp_path), LEDGER)
    assert [row["file"] for row in found.rows] == ["Tests/MoneyTests/TillTests.swift"]


@pytest.mark.parametrize(
    ("written", "found"),
    [
        ("Ledger.post", True),
        ("Ledger#post", True),
        ("Ledger.post()", True),
        ("Money.Ledger.post", True),
        ("Other.Ledger.post", False),
    ],
)
def test_docs_name_a_member_with_its_type_and_module(tmp_path, written, found):
    write(tmp_path, {**MONEY, "README.md": f"See `{written}`.\n"})
    rows = questions.docs(known(tmp_path), "Ledger.post").rows
    assert [row["file"] for row in rows] == (["README.md"] if found else [])


def test_what_two_files_define_is_a_question_and_an_answer_says_what_is_not_seen(tmp_path):
    write(tmp_path, {"A/A.swift": "actor Till {}\n", "B/B.swift": "actor Till {}\n"})
    rows = questions.duplicates(known(tmp_path)).rows
    assert [row["what"] for row in rows] == ["actor Till (2 files)"] * 2
    note = questions.dependents(known(tmp_path), "Till").note
    assert "In Swift, a file that uses a member" in note
