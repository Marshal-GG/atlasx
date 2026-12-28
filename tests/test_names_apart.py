"""Names with --since that only tests, test data or examples defined: who can still mean them."""

import shutil
from pathlib import Path

import pytest
from test_names import git, repository, write

from atlasx.check import DEFAULT_EXCLUDES
from atlasx.cli import main
from atlasx.languages import reader_of
from atlasx.names import _apart, check_names

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")

# Each language: its own code, a test and an example, and how a function is written in it.
LANGUAGES = {
    "python": ("shop/app.py", "tests/test_app.py", "examples/till/app.py", "def {}():\n    pass\n"),
    "javascript": (
        "src/app.js",
        "src/__tests__/app.js",
        "examples/till/app.js",
        "export function {}() {{}}\n",
    ),
    "typescript": (
        "src/app.ts",
        "test/app.spec.ts",
        "examples/till/app.tsx",
        "export function {}(): void {{}}\n",
    ),
    "dart": ("lib/app.dart", "test/app_test.dart", "example/lib/main.dart", "void {}() {{}}\n"),
    "rust": ("src/lib.rs", "tests/app.rs", "examples/till.rs", "pub fn {}() {{}}\n"),
    "kotlin": (
        "src/main/kotlin/com/shop/App.kt",
        "src/test/kotlin/com/shop/AppTest.kt",
        "examples/till/App.kt",
        "fun {}() {{}}\n",
    ),
    "go": (
        "shop/app.go",
        "money/app_test.go",
        "examples/till/app.go",
        "package p\nfunc {}() {{}}\n",
    ),
    "swift": (
        "Sources/Shop/App.swift",
        "Tests/ShopTests/AppTests.swift",
        "Examples/Till/App.swift",
        "public func {}() {{}}\n",
    ),
    "java": (
        "src/main/java/com/shop/App.java",
        "src/test/java/com/shop/AppTest.java",
        "examples/till/App.java",
        "class {} {{}}\n",
    ),
    "c": ("src/app.c", "tests/app.c", "docs/examples/till.c", "int {}(void) {{ return 0; }}\n"),
    "c++": ("src/app.cc", "test/app_test.cc", "examples/till.cc", "int {}() {{ return 0; }}\n"),
}


def reported(root: Path, tests: tuple[str, ...] = ()) -> list[tuple[str, str]]:
    """Each doc, and the name in it that went from the code since the commit."""
    found = check_names(root, "HEAD", DEFAULT_EXCLUDES, tests=tests)
    return [(finding.doc, finding.target) for finding in found]


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_name_of_a_test_or_an_example_is_reported_only_beside_it(tmp_path, language):
    own, test, example, code = LANGUAGES[language]
    names = {own: "GiveMoney", test: "FakeOrder", example: "ShowTill"}
    said = "`GiveMoney` `FakeOrder` `ShowTill`\n"
    beside = [f"{Path(path).parent.as_posix()}/README.md" for path in (test, example)]
    docs = dict.fromkeys(["README.md", "docs/guide.md", *beside], said)
    repository(tmp_path, {path: code.format(name) for path, name in names.items()} | docs)
    for path in names:
        write(tmp_path, path, code.format("Other"))
    assert set(reported(tmp_path)) == {
        *((doc, "GiveMoney") for doc in docs),
        (beside[0], "FakeOrder"),
        (beside[1], "ShowTill"),
    }


@pytest.mark.parametrize(
    ("file", "folder"),
    [
        ("shop/app.py", None),
        ("tests/unit/money/test_app.py", "tests/"),
        ("shop/tests/data.py", "shop/tests/"),
        # Only its name says that it is a test: what is meant is the folder it is in.
        ("shop/money/test_app.py", "shop/money/"),
        ("test_app.py", "/"),
        ("examples/till/tests/app.py", "examples/"),
        ("shop/example/app.py", "shop/example/"),
        ("shop/examples_of/app.py", None),
        ("shop/counterexample/app.py", None),
        ("shop/example.py", None),
        # The package that new projects in Java and Kotlin are made with.
        ("src/main/java/com/example/shop/App.java", None),
        ("src/main/java/org/example/App.java", None),
        ("src/main/kotlin/net/example/App.kt", None),
        ("examples/src/main/java/com/example/App.java", "examples/"),
        ("telecom/example/app.py", "telecom/example/"),
        # Data that tests read, in the folders whose Markdown is not checked either.
        ("src/__fixtures__/shop.ts", "src/__fixtures__/"),
        ("money/testdata/shop.go", "money/testdata/"),
        # A plan of matches is a list of fixtures.
        ("league/fixtures/table.py", None),
        ("solution/app.py", None),
    ],
)
def test_the_folder_of_tests_or_examples_that_holds_a_file(file, folder):
    assert _apart(file, reader_of(file), ()) == folder


def test_the_docs_that_can_mean_a_name_of_a_test(tmp_path):
    code = "class FakeOrder: pass\n"
    folders = ["", "docs/", "shop/", "shop/tests/", "shop/tests/unit/", "shop/tests/unit/money/"]
    folders += ["shop/tests/unit/money/deep/", "shop/tests/web/", "tests/"]
    docs = {f"{folder}README.md": "`FakeOrder`\n" for folder in folders}
    repository(tmp_path, {"shop/tests/unit/money/orders.py": code} | docs)
    write(tmp_path, "shop/tests/unit/money/orders.py", "class PlainOrder: pass\n")
    assert [doc for doc, _ in reported(tmp_path)] == [
        "shop/tests/README.md",
        "shop/tests/unit/README.md",
        "shop/tests/unit/money/README.md",
    ]


def test_a_member_of_a_class_of_a_test_is_the_test_s_own_too(tmp_path):
    code = "class FakeOrder:\n    total = 0\n"
    readme = "`FakeOrder.total` `FakeOrder.other`\n"
    repository(tmp_path, {"tests/orders.py": code, "README.md": readme, "tests/README.md": readme})
    write(tmp_path, "tests/orders.py", "")
    assert reported(tmp_path) == [
        ("tests/README.md", "FakeOrder.total"),
        ("tests/README.md", "FakeOrder.other"),
    ]


def test_a_name_of_a_test_with_its_package_before_it_is_meant_in_any_doc(tmp_path):
    code = "class Client:\n    def get(self):\n        pass\n"
    said = [f"`{before}Client{after}`" for after in ("", ".get", ".other") for before in PLACES]
    repository(tmp_path, {"shop/test_client.py": code, "README.md": "\n".join(said) + "\n"})
    write(tmp_path, "shop/test_client.py", "")
    assert [name for _, name in reported(tmp_path)] == [
        "shop.test_client.Client",
        "shop.test_client.Client.get",
        "shop.test_client.Client.other",
    ]


PLACES = ("", "test_client.", "shop.", "shop.test_client.")


def test_a_name_that_the_code_and_a_test_defined_is_the_code_s(tmp_path):
    code = "def refund():\n    pass\n"
    files = {"a_tests/tests/app.py": code, "shop/app.py": code, "README.md": "`refund`\n"}
    repository(tmp_path, files)
    git(tmp_path, "rm", "-q", "-r", "a_tests", "shop")
    assert reported(tmp_path) == [("README.md", "refund")]


def test_the_tests_setting_says_what_else_is_a_test(tmp_path, capsys):
    code, readme = "def refund():\n    pass\n", "`refund`\n"
    repository(
        tmp_path, {"checks/unit/app.py": code, "README.md": readme, "checks/README.md": readme}
    )
    write(tmp_path, "checks/unit/app.py", "")
    assert len(reported(tmp_path)) == 2
    assert reported(tmp_path, tests=("checks/*",)) == [("checks/README.md", "refund")]
    # A file named on its own: what is meant is the folder it is in.
    assert reported(tmp_path, tests=("checks/unit/app.py",)) == []
    write(tmp_path, "pyproject.toml", '[tool.atlasx]\ntests = ["checks/*"]\n')
    assert main(["check", "--root", str(tmp_path), "--since", "HEAD"]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert [line.split(":")[0] for line in lines if "refund" in line] == ["checks/README.md"]
