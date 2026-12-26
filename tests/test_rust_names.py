"""Names with --since, in Rust: what is reported as gone, and what is not."""

import shutil
import subprocess
from pathlib import Path

import pytest

from atlasx import rust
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
pub const LIMIT: u8 = 30;
pub fn refund(x: u8) -> u8 { x }
pub struct Ledger { balance: u8 }
impl Ledger { pub fn post(&self) {} }
macro_rules! total { () => {} }
"""


def test_what_the_code_no_longer_defines_is_reported(tmp_path):
    readme = (
        "`refund()` `shop::LIMIT` `crate::shop::LIMIT` `Ledger::post` `Ledger.post()` "
        "`Ledger#balance` `::shop::Ledger` `total!` `total!()`\n"
        "`total![1]`\n`other::LIMIT` `post` `std::shop::LIMIT` `Vec::post`\n"
    )
    repository(tmp_path, {"src/shop.rs": SHOP, "README.md": readme})
    write(tmp_path, {"src/shop.rs": "// refund() is gone\nfn give() {}\n"})
    assert named(tmp_path) == [
        "refund",
        "shop::LIMIT",
        "crate::shop::LIMIT",
        "Ledger::post",
        "Ledger.post",
        "Ledger#balance",
        "::shop::Ledger",
        "total!",
        "total!",
    ]


@pytest.mark.parametrize(
    ("where", "text"),
    [
        ("src/other.rs", "fn refund() {}"),
        ("src/other.rs", "struct A { refund: u8 }"),
        ("src/other.rs", "make! { refund }"),
        ("src/other.rs", 'const A: &str = "refund";'),
        ("src/other.rs", "macro_rules! refund { () => {} }"),
        ("src/broken.rs", "fn refund( {"),
        ("src/made.rs", "// @generated\nfn refund() {}"),
        ("lib/shop.py", "def refund(): pass"),
        ("Cargo.toml", "[features]\nrefund = []"),
        ("src/refund.rs", ""),
    ],
)
def test_a_name_whose_word_is_anywhere_but_the_docs_is_not_reported(tmp_path, where, text):
    repository(tmp_path, {"src/shop.rs": SHOP, "README.md": "`refund`\n"})
    write(tmp_path, {"src/shop.rs": "", where: text + "\n"})
    assert named(tmp_path) == []


@pytest.mark.parametrize(
    ("before", "now", "gone"),
    [
        # A macro or a derive may make the name from what it is given, if it is new.
        ("", "getters! { total, }\n", []),
        ("", "getters!(Total);\n", []),
        ("", "getters! { other }\n", ["get_total"]),
        ("getters! { total }\n", "getters! { total }\n", ["get_total"]),
        ("", "fn f() {\n        getters!(total);\n}\n", ["get_total"]),
        ("", 'println!("total");\n', ["get_total"]),
        ("", "#[derive(Getters)]\npub struct Total;\n", []),
        ("", "#[derive(Debug, Clone)]\npub struct Total;\n", ["get_total"]),
        ("", "#[getters(all)]\npub struct Total;\n", []),
        ("", "#[inline]\npub fn total() {}\n", ["get_total"]),
        # A crate that is given on whole may have it, and so may a file that a build writes.
        ("", "pub use money::*;\n", []),
        ("", "pub(crate) use money::rates::*;\n", []),
        ("", "pub use crate::money::*;\n", ["get_total"]),
        ("", "use money::*;\n", ["get_total"]),
        ("", 'include!(concat!(env!("OUT_DIR"), "/made.rs"));\n', []),
    ],
)
def test_what_a_macro_or_a_crate_may_give_is_not_called_gone(tmp_path, before, now, gone):
    shop = before + "pub fn get_total() {}\n"
    repository(tmp_path, {"src/shop.rs": shop, "README.md": "`get_total`\n"})
    write(tmp_path, {"src/shop.rs": now})
    assert named(tmp_path) == gone


def test_a_crate_is_called_as_its_manifest_says(tmp_path):
    readme = "`shop::LIMIT` `shop::money::LIMIT` `other::LIMIT` `src::LIMIT`\n"
    manifest = '[package]\nname = "shop"\n'
    repository(tmp_path, {"Cargo.toml": manifest, "src/money.rs": SHOP, "README.md": readme})
    write(tmp_path, {"src/money.rs": ""})
    assert named(tmp_path) == ["shop::LIMIT", "shop::money::LIMIT"]
    write(tmp_path, {"Cargo.toml": "[workspace]\n"})
    assert named(tmp_path) == []


def test_a_member_went_with_its_type_though_another_type_has_one_called_so(tmp_path):
    repository(tmp_path, {"src/shop.rs": SHOP, "README.md": "`Ledger::post`\n"})
    write(tmp_path, {"src/shop.rs": "struct Book;\nimpl Book { fn post() {} }\n"})
    assert named(tmp_path) == ["Ledger::post"]


def test_what_can_come_before_a_name():
    assert rust.prefixes("crates/shop-core/src/money/mod.rs") == {
        *("crates", "crates.shop_core", "crates.shop_core.money"),
        *("shop_core", "shop_core.money", "money", "crate"),
        *("crate.crates", "crate.crates.shop_core", "crate.crates.shop_core.money"),
        *("crate.shop_core", "crate.shop_core.money", "crate.money"),
    }
