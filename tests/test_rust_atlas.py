"""The atlas of Rust files together: where a path leads, who depends on a name, which tests cover
it, and which docs name it."""

from pathlib import Path

import pytest

from atlasx import atlas, questions, rust


def write(root: Path, files: dict[str, str]) -> Path:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def known(root: Path, **settings) -> questions.Atlas:
    chosen = atlas.Settings(**settings)
    return questions.Atlas(atlas.refresh(root, chosen).index, chosen)


def crate(name: str, more: str = "") -> str:
    return f'[package]\nname = "{name}"\nversion = "1.0.0"\n{more}'


def users(root: Path, name: str) -> dict[str, str]:
    """What the files that depend on [name] do with it, less the one that defines it."""
    rows = questions.dependents(known(root), name).rows
    return {row["file"]: row["what"] for row in rows if "in its own" not in row["what"]}


MONEY = (
    "pub fn refund() {}\npub struct Ledger { pub total: u8 }\nimpl Ledger { pub fn post() {} }\n"
)


@pytest.mark.parametrize(
    ("library", "text"),
    [
        ("mod money; mod app;", "use crate::money::refund;"),
        ("mod money; mod app;", "use crate::money::{self, refund as give};"),
        ("mod money; mod app;", "use super::money::refund;"),
        ("mod money; mod app;", "fn f() { crate::money::refund(); }"),
        ("mod money; mod app;", "use super::money; fn f() { money::refund(); }"),
        ("mod money; mod app;", "use crate::money as m; fn f() { m::refund(); }"),
        ("mod money; mod app;", "use super::*; fn f() { money::refund(); }"),
        ("mod money; mod app;", "use crate::money::*; fn f() { refund(); }"),
        ("mod money; mod app;", "fn f() { use crate::money::*; refund() }"),
        ("mod money; mod app;", "mod inner { use super::super::money::refund; }"),
        ("mod money; mod app;", '#[serde(default = "crate::money::refund")] struct A;'),
        ("mod money; mod app;", "macro_rules! m { () => { $crate::money::refund() } }"),
        # The first edition of the language starts from the top of the crate.
        ("mod money; mod app;", "use money::refund;"),
        # What a file gives on is taken from the file it is in.
        ("mod money; mod app; pub use money::refund;", "use crate::refund;"),
        ("mod money; mod app; pub use money::refund as give;", "use crate::give;"),
        ("mod money; mod app; pub use money::*;", "use crate::refund;"),
        ("mod money; mod app; use money::*;", "use super::*; fn f() { refund(); }"),
        ("mod money; mod app; pub use money as m;", "use crate::m::refund;"),
        ("mod money; mod app; mod a { pub use crate::money::*; }", "use crate::a::refund;"),
    ],
)
def test_a_path_leads_to_the_file_that_defines_its_name(tmp_path, library, text):
    write(
        tmp_path,
        {
            "Cargo.toml": crate("shop"),
            "src/lib.rs": library,
            "src/money.rs": MONEY,
            "src/app.rs": text,
        },
    )
    assert "src/app.rs" in users(tmp_path, "refund")


@pytest.mark.parametrize(
    "text",
    [
        "fn f() { refund(); }",
        "fn refund() {} use crate::money::*; fn f() { refund(); }",
        "use crate::money::*; fn f(refund: u8) { refund; }",
        "use std::money::refund;",
        "use crate::other::refund;",
        "use super::super::money::refund;",
        "// crate::money::refund()",
        'const A: &str = "crate::money::refund";',
        "use crate::money::Ledger;",
    ],
)
def test_a_name_that_is_not_that_file_s_makes_no_dependent(tmp_path, text):
    write(
        tmp_path,
        {
            "Cargo.toml": crate("shop"),
            "src/lib.rs": "mod money; mod app; mod other;",
            "src/money.rs": MONEY,
            "src/other.rs": "pub fn refund() {}",
            "src/app.rs": text,
        },
    )
    assert "src/app.rs" not in users(tmp_path, "money::refund")


def test_modules_are_found_where_the_compiler_looks(tmp_path):
    write(
        tmp_path,
        {
            "Cargo.toml": crate("shop"),
            "src/lib.rs": 'mod a; mod b; #[path = "odd/c.rs"] mod c; mod d { mod e; } mod f;',
            "src/a.rs": "mod inner;",
            "src/a/inner.rs": "",
            "src/b/mod.rs": "mod inner;",
            "src/b/inner.rs": "",
            "src/odd/c.rs": "mod inner;",
            "src/odd/inner.rs": "",
            "src/d/e.rs": "",
            "src/f.rs": "mod f;",
            "src/main.rs": "",
            "src/bin/till.rs": "mod shared;",
            "src/bin/shared.rs": "",
            "tests/all/main.rs": "",
            "tests/one.rs": "mod common;",
            "tests/common/mod.rs": "",
            "build.rs": "",
        },
    )
    assert known(tmp_path).modules == {
        "build.rs": "shop::build",
        "src/a.rs": "shop::a",
        "src/a/inner.rs": "shop::a::inner",
        "src/b/inner.rs": "shop::b::inner",
        "src/b/mod.rs": "shop::b",
        "src/bin/shared.rs": "shop::bins::shared",
        "src/bin/till.rs": "shop::bins::till",
        "src/d/e.rs": "shop::d::e",
        "src/f.rs": "shop::f",
        "src/lib.rs": "shop",
        "src/main.rs": "shop::main",
        "src/odd/c.rs": "shop::c",
        "src/odd/inner.rs": "shop::c::inner",
        "tests/all/main.rs": "shop::tests::all",
        "tests/common/mod.rs": "shop::tests::one::common",
        "tests/one.rs": "shop::tests::one",
    }


def test_the_modules_of_a_program_are_found_beside_it(tmp_path):
    write(
        tmp_path,
        {
            "Cargo.toml": crate("till"),
            "src/main.rs": "mod a; mod d { mod e; }",
            "src/a.rs": "mod inner;",
            "src/a/inner.rs": "",
            "src/d/e.rs": "",
        },
    )
    assert known(tmp_path).modules == {
        "src/a.rs": "till::a",
        "src/a/inner.rs": "till::a::inner",
        "src/d/e.rs": "till::d::e",
        "src/main.rs": "till",
    }


def test_a_file_that_no_mod_names_has_the_place_that_its_path_says(tmp_path):
    write(
        tmp_path,
        {
            "Cargo.toml": crate("shop"),
            "src/lib.rs": "modules!();",
            "src/ser/mod.rs": "mod kept; pub fn refund() {}",
            "src/ser/kept.rs": "use crate::ser::refund;",
            "scripts/tool.rs": "fn main() {}",
        },
    )
    assert known(tmp_path).modules == {
        "scripts/tool.rs": "scripts/tool",
        "src/lib.rs": "shop",
        "src/ser/kept.rs": "shop::ser::kept",
        "src/ser/mod.rs": "shop::ser",
    }
    assert set(users(tmp_path, "refund")) == {"src/ser/kept.rs"}


def test_modules_that_go_in_a_ring_come_to_an_end(tmp_path):
    write(
        tmp_path,
        {
            "Cargo.toml": crate("shop"),
            "src/lib.rs": '#[path = "lib.rs"] mod again; mod a; mod b;',
            "src/a.rs": "pub use crate::b::*; pub use super::b::missing; pub fn refund() {}",
            "src/b.rs": "pub use crate::a::*; pub use super::a::missing; fn f() { refund() }",
        },
    )
    assert set(users(tmp_path, "refund")) == {"src/b.rs"}
    entries = {name: rust.entry(name, (tmp_path / name).read_bytes()) for name in ("src/lib.rs",)}
    assert rust._Linker(entries).places == {"src/lib.rs": [(0, ())]}


@pytest.mark.parametrize(
    ("needs", "text", "found"),
    [
        ('[dependencies]\nmoney-core = { path = "../money" }', "money_core", True),
        ('[dev-dependencies]\nm = { path = "../money", package = "money-core" }', "m", True),
        ("[dependencies]\nmoney-core.workspace = true", "money_core", True),
        ("[target.'cfg(unix)'.dependencies]\nmoney-core.workspace = true", "money_core", True),
        ('[dependencies]\npatched = "1"', "patched", True),
        ('[dependencies]\nmoney-core = "1"', "money_core", False),
        ("", "money_core", False),
        ('[dependencies]\nmoney-core = { path = "../gone" }', "money_core", False),
    ],
)
def test_a_crate_of_the_repository_is_reached_where_a_manifest_says_so(
    tmp_path, needs, text, found
):
    write(
        tmp_path,
        {
            "Cargo.toml": (
                '[workspace]\nmembers = ["*"]\n[workspace.dependencies]\n'
                'money-core = { path = "money" }\n[patch.crates-io]\n'
                'patched = { path = "money" }\n'
            ),
            "money/Cargo.toml": crate("money-core"),
            "money/src/lib.rs": MONEY,
            "shop/Cargo.toml": crate("shop", needs),
            "shop/src/lib.rs": f"use {text}::refund;",
        },
    )
    assert ("shop/src/lib.rs" in users(tmp_path, "refund")) is found


def test_the_tests_and_programs_of_a_crate_know_it_by_its_name(tmp_path):
    write(
        tmp_path,
        {
            "Cargo.toml": crate("shop-core", '[lib]\nname = "shop"\n'),
            "src/lib.rs": "pub mod money;",
            "src/money.rs": MONEY,
            "src/main.rs": "fn main() { shop::money::refund(); }",
            "tests/money.rs": "use shop::money::*;\n#[test]\nfn t() { refund(); }\n",
            "tests/other.rs": "use shop_core::money::refund;\n",
        },
    )
    assert set(users(tmp_path, "refund")) == {"src/main.rs", "tests/money.rs"}
    found = questions.tests(known(tmp_path), "src/money.rs")
    assert [row["what"] for row in found.rows] == ["1 test; imports shop::money"]


def test_the_macros_of_a_crate_need_no_import(tmp_path):
    write(
        tmp_path,
        {
            "Cargo.toml": crate("shop", '[dependencies]\nsums = { path = "sums" }\n'),
            "src/lib.rs": "#[macro_use] extern crate sums;\n#[macro_use] mod macros;\n"
            "mod app; mod b; mod c;",
            "src/macros.rs": "macro_rules! add { () => {} }\nmacro_rules! twice { () => {} }\n",
            "src/app.rs": "fn f() { add!(); total!(); }",
            "src/b.rs": "macro_rules! twice { () => {} }\nfn f() { twice!(); vec![]; }",
            "src/c.rs": "fn f() { twice!(); }",
            "sums/Cargo.toml": crate("sums"),
            "sums/src/lib.rs": "mod inner;",
            "sums/src/inner.rs": "#[macro_export]\nmacro_rules! total { () => {} }\n",
            "sums/src/other.rs": "use crate::total; fn f() { crate::total!(); }",
        },
    )
    assert set(users(tmp_path, "add!")) == {"src/app.rs"}
    assert set(users(tmp_path, "total")) == {"src/app.rs", "sums/src/other.rs"}
    assert users(tmp_path, "macros::twice") == {}
    assert "src/c.rs" not in users(tmp_path, "b::twice")


def test_what_an_inline_module_gives_is_found_by_the_file_s_own_name(tmp_path):
    write(
        tmp_path,
        {
            "Cargo.toml": crate("shop"),
            "src/lib.rs": "mod os; mod a; mod b; mod c; mod d;",
            "src/os.rs": "pub use self::imp::open;\npub use deep::*;\n"
            "mod imp { pub fn open() {} pub fn shut() {} }\npub mod deep { pub fn read() {} }\n"
            "pub mod far { pub fn go() {} }",
            "src/a.rs": "use crate::os::open;",
            "src/b.rs": "use crate::os::read;",
            "src/c.rs": "use crate::os::deep::read;",
            "src/d.rs": "use crate::os::far::go;",
        },
    )
    assert set(users(tmp_path, "imp::open")) == {"src/a.rs"}
    assert users(tmp_path, "imp::shut") == {}
    assert set(users(tmp_path, "deep::read")) == {"src/b.rs", "src/c.rs"}
    assert set(users(tmp_path, "far::go")) == {"src/d.rs"}


def test_a_method_needs_its_type_and_its_own_name(tmp_path):
    write(
        tmp_path,
        {
            "Cargo.toml": crate("shop"),
            "src/lib.rs": "mod money; mod a; mod b; mod c;",
            "src/money.rs": MONEY,
            "src/a.rs": "use crate::money::Ledger; fn f() { Ledger::post(); }",
            "src/b.rs": "use crate::money::Ledger;",
            "src/c.rs": "fn f(x: u8) { x.post(); }",
        },
    )
    assert set(users(tmp_path, "Ledger::post")) == {"src/a.rs"}
    assert set(users(tmp_path, "Ledger")) == {"src/a.rs", "src/b.rs"}


def test_the_variants_of_an_enum_may_all_be_taken(tmp_path):
    write(
        tmp_path,
        {
            "Cargo.toml": crate("shop"),
            "src/lib.rs": "mod colour; mod a; mod b;",
            "src/colour.rs": "pub enum Colour { Red, Green }",
            "src/a.rs": "use crate::colour::Colour::*; fn f() { Red; }",
            "src/b.rs": "use crate::colour::Colour::{Green}; fn f() { Green; }",
        },
    )
    assert set(users(tmp_path, "Colour::Red")) == {"src/a.rs"}
    assert set(users(tmp_path, "Colour::Green")) == {"src/b.rs"}


def test_tests_beside_the_code_are_told_apart(tmp_path):
    write(
        tmp_path,
        {
            "Cargo.toml": crate("shop"),
            "src/lib.rs": "mod money; mod app;",
            "src/money.rs": MONEY
            + "#[cfg(test)]\nmod tests {\n#[test]\nfn t() { super::refund(); }\n}",
            "src/app.rs": "#[cfg(test)]\nmod tests {\nuse crate::money::Ledger;\n"
            "#[test]\nfn t() { Ledger::post(); }\n}\n",
        },
    )
    found = questions.tests(known(tmp_path), "refund")
    assert [(row["file"], row["what"]) for row in found.rows] == [
        ("src/money.rs", "1 test; uses it in its own tests")
    ]
    found = questions.tests(known(tmp_path), "Ledger::post")
    assert [(row["file"], row["line"], row["what"]) for row in found.rows] == [
        ("src/app.rs", 3, "1 test; imports Ledger from shop::money in its tests")
    ]
    found = questions.tests(known(tmp_path), "src/money.rs")
    assert [row["file"] for row in found.rows] == ["src/app.rs", "src/money.rs"]


@pytest.mark.parametrize("written", ["Ledger::post", "shop::money::Ledger::post()", "Ledger#post"])
def test_docs_name_a_definition_with_the_signs_of_the_language(tmp_path, written):
    write(
        tmp_path,
        {
            "Cargo.toml": crate("shop"),
            "src/lib.rs": "mod money;",
            "src/money.rs": MONEY,
            "README.md": f"See `{written}`.\n",
        },
    )
    found = questions.docs(known(tmp_path), "Ledger::post")
    assert [row["file"] for row in found.rows] == ["README.md"]


def test_an_answer_names_things_as_rust_does_and_says_what_is_not_seen(tmp_path):
    write(
        tmp_path,
        {
            "Cargo.toml": crate("shop"),
            "src/lib.rs": "mod money; mod other;",
            "src/money.rs": MONEY,
            "src/other.rs": "pub fn refund() {}",
        },
    )
    found = questions.find(known(tmp_path), "post")
    assert [row["what"] for row in found.rows] == ["method Ledger::post"]
    assert (
        "In Rust, a file that uses a method" in questions.dependents(known(tmp_path), "post").note
    )
    found = questions.duplicates(known(tmp_path))
    assert [row["file"] for row in found.rows] == ["src/money.rs", "src/other.rs"]


@pytest.mark.parametrize("text", ["use *;", "impl Ledger { mod test { use super::*; } }"])
def test_what_no_compiler_takes_leads_nowhere(text):
    entry = rust.entry("src/lib.rs", f"{text}\npub fn post() {{}}\n".encode())
    assert "error" not in entry
    assert rust.link({"src/lib.rs": entry}, atlas.Settings())[1] == []
