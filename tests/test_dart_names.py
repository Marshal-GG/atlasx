"""Names with --since, in Dart: what is reported as gone, and what is not."""

import shutil
import subprocess
from pathlib import Path

import pytest

from atlasx import dart
from atlasx.check import DEFAULT_EXCLUDES
from atlasx.names import check_names

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def write(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def repository(root: Path, files: dict[str, str]) -> Path:
    """A git repository at [root] holding [files], committed."""
    write(root, files)
    options = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    for command in (["init", "-q"], ["add", "-A"], [*options, "commit", "-q", "-m", "x"]):
        subprocess.run(["git", "-C", str(root), *command], check=True, capture_output=True)
    return root


def named(root: Path) -> list[str]:
    """Each name of README.md that went since the commit."""
    return [found.target for found in check_names(root, "HEAD", DEFAULT_EXCLUDES)]


SHOP = """\
const limit = 30;
int refund(int x) => x;
class Ledger { Ledger.empty(); int balance = 0; void post() {} }
extension Sums on List<int> { int get sum => 1; }
"""


def test_what_the_code_no_longer_defines_is_reported(tmp_path):
    readme = (
        "`refund()` `shop.limit` `Ledger.empty` `Ledger#post` `Ledger.other` `Sums.sum` `post`\n"
    )
    repository(tmp_path, {"lib/shop.dart": SHOP, "README.md": readme})
    write(tmp_path, {"lib/shop.dart": "// refund() is gone\nint give() => 1;\n"})
    assert named(tmp_path) == [
        "refund",
        "shop.limit",
        "Ledger.empty",
        "Ledger#post",
        "Ledger.other",
        "Sums.sum",
    ]


@pytest.mark.parametrize(
    ("where", "text"),
    [
        ("lib/other.dart", "void refund() {}"),
        ("lib/other.dart", "class A { void refund() {} }"),
        ("lib/other.dart", "final x = {'refund': 1};"),
        ("lib/other.dart", "final x = '${refund}';"),
        ("lib/other.g.dart", "int refund() => 1;"),
        ("lib/broken.dart", "int refund( {"),
        ("android/Shop.kt", "fun refund() {}"),
        ("lib/refund.dart", ""),
    ],
)
def test_a_name_whose_word_is_anywhere_but_the_docs_is_not_reported(tmp_path, where, text):
    repository(tmp_path, {"lib/shop.dart": SHOP, "README.md": "`refund`\n"})
    write(tmp_path, {"lib/shop.dart": "", where: text + "\n"})
    assert named(tmp_path) == []


@pytest.mark.parametrize(
    ("before", "now", "gone"),
    [
        # A build may make the name from what is marked, and from nothing that was marked before.
        ("", "@riverpod\nint fund() => 1;\n", []),
        ("", "@freezed\nabstract class _Fund {}\n", []),
        ("", "@GenerateMocks([Fund])\nvoid main() {}\n", []),
        ("", "@riverpod\nint other() => 1;\n", ["refund"]),
        ("@riverpod\nint fun() => 1;\n", "@riverpod\nint fun() => 1;\n", ["refund"]),
        ("", "@override\nint fund() => 1;\n", ["refund"]),
        # A package that is given on whole may have it.
        ("", "export 'package:money/money.dart';\n", []),
        ("", "export 'package:money/money.dart' show other;\n", ["refund"]),
        ("", "export 'money.dart';\n", ["refund"]),
    ],
)
def test_what_a_build_or_a_package_may_give_is_not_called_gone(tmp_path, before, now, gone):
    repository(tmp_path, {"lib/shop.dart": before + SHOP, "README.md": "`refund`\n"})
    write(tmp_path, {"lib/shop.dart": now})
    assert named(tmp_path) == gone


def test_a_member_went_with_its_class_though_another_class_has_one_called_so(tmp_path):
    repository(tmp_path, {"lib/shop.dart": SHOP, "README.md": "`Ledger.post` `Ledger.balance`\n"})
    write(tmp_path, {"lib/shop.dart": "class Book { int balance = 0; void post() {} }\n"})
    assert named(tmp_path) == ["Ledger.post", "Ledger.balance"]
    write(tmp_path, {"lib/shop.dart": "class Ledger {}\nclass Book { void post() {} }\n"})
    assert named(tmp_path) == ["Ledger.balance"]


def test_what_can_come_before_a_name():
    assert dart.prefixes("lib/src/shop.dart") == {
        *("lib.src.shop", "src.shop", "shop"),
        *("lib.src", "src"),
    }
