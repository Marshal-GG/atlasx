"""The atlas of Dart files together: which file an import reaches, who depends on a name, which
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


def reached(root: Path) -> list[tuple[str, str, tuple[str, ...]]]:
    return [(edge.importer, edge.target, edge.names) for edge in known(root).edges]


def rows(answer: questions.Answer) -> list[str]:
    return [f"{row['file']}: {row['what']}" for row in answer.rows]


MONEY = """\
int refund(int x) => x;
const limit = 3;
class Ledger { int balance = 0; void post() {} }
int _hidden() => 1;
"""


def test_an_import_takes_the_names_that_the_file_uses(tmp_path):
    write(
        tmp_path,
        {
            "lib/money.dart": MONEY,
            "lib/app.dart": "import 'money.dart';\nmain() { refund(1); _hidden(); }\n",
            "lib/own.dart": "import 'money.dart';\nint refund() => 1;\nmain() => refund();\n",
            "bin/run.dart": "import '../lib/money.dart' as money;\nmain() => money.limit;\n",
            "bin/bare.dart": "import '../lib/money.dart' as money;\nmain() => limit;\n",
            "bin/shown.dart": "import '../lib/money.dart' show Ledger;\nmain() => limit;\n",
            "bin/hidden.dart": "import '../lib/money.dart' hide limit;\nmain() => limit;\n",
        },
    )
    assert reached(tmp_path) == [
        ("bin/bare.dart", "lib/money.dart", ()),
        ("bin/hidden.dart", "lib/money.dart", ()),
        ("bin/run.dart", "lib/money.dart", ("limit",)),
        ("bin/shown.dart", "lib/money.dart", ("Ledger",)),
        ("lib/app.dart", "lib/money.dart", ("refund",)),
        ("lib/own.dart", "lib/money.dart", ()),
    ]


def test_a_package_of_the_repository_is_reached_by_its_name(tmp_path):
    write(
        tmp_path,
        {
            "packages/money/pubspec.yaml": "name: money\n",
            "packages/money/lib/money.dart": MONEY,
            "app/pubspec.yaml": "name: app\ndependencies:\n  money:\n    path: ../money\n",
            "app/lib/a.dart": "import 'package:money/money.dart';\nimport 'package:x/x.dart';\n",
            "app/lib/b.dart": "import 'package:app/a.dart';\nimport 'dart:io';\n",
        },
    )
    assert [held[:2] for held in reached(tmp_path)] == [
        ("app/lib/a.dart", "packages/money/lib/money.dart"),
        ("app/lib/b.dart", "app/lib/a.dart"),
    ]


def test_two_packages_of_one_name_say_nothing_but_to_their_own_files(tmp_path):
    held = "import 'package:shop/money.dart';\n"
    write(
        tmp_path,
        {
            "one/pubspec.yaml": "name: shop\n",
            "one/lib/money.dart": MONEY,
            "one/bin/a.dart": held,
            "two/pubspec.yaml": "name: shop\n",
            "two/lib/money.dart": MONEY,
            "app/a.dart": held,
        },
    )
    assert [found[:2] for found in reached(tmp_path)] == [("one/bin/a.dart", "one/lib/money.dart")]


def test_dependents_follow_a_name_through_the_files_that_export_it(tmp_path):
    write(
        tmp_path,
        {
            "lib/src/money.dart": MONEY,
            "lib/src/all.dart": "export 'money.dart' show refund, limit;\n",
            "lib/shop.dart": "export 'src/all.dart' hide limit;\n",
            "bin/a.dart": "import '../lib/shop.dart';\nmain() => refund(1);\n",
            "bin/b.dart": "import '../lib/shop.dart';\nmain() => limit;\n",
            "bin/c.dart": "import '../lib/shop.dart';\nmain() => Ledger();\n",
        },
    )
    money = "lib/src/money"
    assert rows(questions.dependents(known(tmp_path), "refund")) == [
        f"bin/a.dart: imports refund from lib/shop (which has it from {money})",
        f"lib/shop.dart: imports refund from lib/src/all (which has it from {money})",
        f"lib/src/all.dart: imports refund from {money}",
    ]
    assert rows(questions.dependents(known(tmp_path), "limit")) == [
        f"lib/src/all.dart: imports limit from {money}"
    ]


@pytest.mark.parametrize("names", ["abcd", "dcba"])
def test_exports_are_followed_whatever_the_files_are_called(tmp_path, names):
    first, second, third, last = names
    write(
        tmp_path,
        {
            f"{first}.dart": MONEY,
            f"{second}.dart": f"export '{first}.dart';\n",
            f"{third}.dart": f"export '{second}.dart';\n",
            f"{last}.dart": f"import '{third}.dart';\nmain() => refund(1);\n",
        },
    )
    found = [row["file"] for row in questions.dependents(known(tmp_path), "refund").rows]
    assert f"{last}.dart" in found


def test_exports_that_go_in_a_ring_come_to_an_end(tmp_path):
    write(
        tmp_path,
        {
            "a.dart": "export 'b.dart';\nint one() => 1;\n",
            "b.dart": "export 'a.dart';\nint two() => 2;\n",
            "c.dart": "import 'a.dart';\nmain() => two();\n",
        },
    )
    assert "c.dart: imports two from a (which has it from b)" in rows(
        questions.dependents(known(tmp_path), "two")
    )


def test_the_parts_of_a_library_see_each_other_and_its_imports(tmp_path):
    write(
        tmp_path,
        {
            "money.dart": MONEY,
            "shop.dart": "import 'money.dart';\npart 'a.dart';\npart 'b.dart';\nfinal x = _one;\n",
            "a.dart": "part of 'shop.dart';\nint _one() => refund(1);\n",
            "b.dart": "part of 'shop.dart';\nclass Order { final y = _one(); }\n",
            "c.dart": "import 'shop.dart';\nfinal z = Order();\n",
        },
    )
    there = known(tmp_path)
    assert rows(questions.dependents(there, "refund")) == ["a.dart: imports refund from money"]
    assert rows(questions.dependents(there, "_one")) == [
        "b.dart: imports _one from a",
        "shop.dart: imports _one from a",
    ]
    assert rows(questions.dependents(there, "Order")) == [
        "c.dart: imports Order from shop (which has it from b)"
    ]


def test_an_extension_is_used_where_what_it_adds_is(tmp_path):
    write(
        tmp_path,
        {
            "ext.dart": "extension Sums on List<int> { int get sum => 1; }\n",
            "a.dart": "import 'ext.dart';\nfinal x = [1].sum;\n",
            "b.dart": "import 'ext.dart';\nfinal x = [1].length;\n",
        },
    )
    there = known(tmp_path)
    assert rows(questions.dependents(there, "Sums.sum")) == ["a.dart: imports Sums from ext"]


def test_what_takes_the_names_of_a_file_from_another_depends_on_it(tmp_path):
    write(
        tmp_path,
        {
            "lib/src/money.dart": MONEY + "int twice() => refund(1);\n",
            "lib/shop.dart": "export 'src/money.dart';\n",
            "test/shop_test.dart": "import '../lib/shop.dart';\nmain() { refund(1); }\n",
            "test/other_test.dart": "import '../lib/shop.dart';\nmain() { post(1); }\n",
        },
    )
    found = known(tmp_path)
    assert rows(questions.dependents(found, "lib/src/money.dart")) == [
        "lib/shop.dart: imports lib/src/money",
        "test/shop_test.dart: imports refund from lib/shop (which has it from lib/src/money)",
    ]
    assert rows(questions.tests(found, "lib/src/money.dart")) == [
        "test/shop_test.dart: 0 tests; imports refund from lib/shop "
        "(which has it from lib/src/money)",
    ]


def test_tests_that_cover_a_name_are_counted(tmp_path):
    write(
        tmp_path,
        {
            "pubspec.yaml": "name: shop\n",
            "lib/money.dart": MONEY,
            "lib/app.dart": "import 'money.dart';\nfinal x = Ledger();\n",
            "test/money_test.dart": (
                "import 'package:shop/money.dart';\n"
                "main() { test('a', () { Ledger().post(); }); test('b', () {}); }\n"
            ),
        },
    )
    assert rows(questions.tests(known(tmp_path), "Ledger.post")) == [
        "test/money_test.dart: 2 tests; imports Ledger from lib/money"
    ]


@pytest.mark.parametrize("written", ["Ledger", "Ledger.post()", "Ledger#post", "money.Ledger"])
def test_docs_name_a_definition_with_a_dot_or_a_hash(tmp_path, written):
    write(tmp_path, {"lib/money.dart": MONEY, "README.md": f"Use `{written}`.\n"})
    name = "Ledger.post" if "post" in written else "Ledger"
    assert rows(questions.docs(known(tmp_path), name)) == ["README.md: "]


def test_what_two_files_define_is_a_question(tmp_path):
    same = "class Aa {}\nmixin Bb {}\nenum Cc { x }\nextension Dd on int {}\nconst ee = 1;\n"
    write(tmp_path, {"a.dart": same, "b.dart": same})
    assert questions.duplicates(known(tmp_path)).summary == (
        "4 names defined in more than one file"
    )


def test_an_answer_says_what_is_not_seen_in_dart(tmp_path):
    write(tmp_path, {"money.dart": MONEY})
    assert (
        "In Dart, a file that uses a member" in questions.dependents(known(tmp_path), "refund").note
    )
