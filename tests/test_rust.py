"""What is read from one Rust file: its definitions, modules, imports, the names it uses, and its
tests."""

import pytest

from atlasx import rust, scanner


def entry(text: str, path: str = "src/shop.rs") -> dict:
    return rust.entry(path, text.encode("utf-8"))


def defined(text: str) -> list[str]:
    return [f"{kind} {name}" for name, kind, _ in entry(text)["defines"]]


def test_each_kind_of_declaration_at_the_top_is_a_definition():
    text = """\
#![allow(dead_code)]
pub(crate) const fn limit<const N: usize>() -> [u8; { N + 1 }] { [0; { N + 1 }] }
pub async unsafe extern "C" fn refund(x: impl Fn(u8) -> Vec<Vec<u8>>)
    -> Kept<{ 1 + 1 }> where u8: Copy {}
#[derive(Debug)] pub struct Order<'a, T: 'a = u8>(pub &'a T) where T: Copy;
struct Unit;
struct Ledger<T> where T: Copy { pub(in crate::shop) total: Map<T, u8>, #[serde(skip)] r#type: u8, }
union Bits { whole: u32, parts: [u8; 4] }
enum Colour { Red = 1 << 2, Green(u8, u8), #[default] Blue { depth: Map<u8, u8>, wide: u8 }, }
pub unsafe auto trait Kept {}
trait Alias = Kept + Send;
type Sums<T> = Vec<(T, u8)>;
const MOST: u8 = { if 1 < 2 { 3 } else { 4 } };
const _: () = assert!(MOST > 1);
static mut COUNT: u8 = 0;
extern crate alloc as more;
extern "C" { fn outside(x: u8); static WALL: u8; type Opaque; }
macro_rules! sums { ($x:expr) => { fn made() {} }; }
pub macro newer($x:expr) { $x }
use std::io;
mod other;
"""
    assert defined(text) == [
        "function limit",
        "function refund",
        "struct Order",
        "struct Unit",
        "struct Ledger",
        "field Ledger.total",
        "field Ledger.type",
        "union Bits",
        "field Bits.whole",
        "field Bits.parts",
        "enum Colour",
        "variant Colour.Red",
        "variant Colour.Green",
        "variant Colour.Blue",
        "field Colour.Blue.depth",
        "field Colour.Blue.wide",
        "trait Kept",
        "trait Alias",
        "type Sums",
        "constant MOST",
        "static COUNT",
        "function outside",
        "static WALL",
        "type Opaque",
        "macro sums!",
        "macro newer!",
    ]


@pytest.mark.parametrize(
    ("head", "name"),
    [
        ("impl Ledger", "Ledger"),
        ("impl<T: Fn(u8) -> u8> Kept for crate::shop::Ledger<T> where T: Copy", "Ledger"),
        ("unsafe impl<'a> Kept for &'a mut Ledger<'a>", "Ledger"),
        ("impl const Kept for *const Ledger", "Ledger"),
        ("impl !Kept for Ledger", "Ledger"),
        ("impl<F> Kept for F where F: for<'a> Fn(&'a u8)", None),
        ("impl<const N: usize> Kept for [u8; N]", None),
        ("impl Kept for (Ledger, u8)", None),
        ("impl Kept for dyn Sums + Send", "Sums"),
        ("impl Kept for dyn Fn(u8)", None),
        ("impl<'b> dyn for<'a> Sums<'a> + 'b", "Sums"),
        ("impl<T> Kept for shop::T", "T"),
        ("impl <u8 as Kept>::Held", None),
    ],
)
def test_what_is_implemented_belongs_to_its_type(head, name):
    text = head + " { const MOST: u8 = 1; type Item = u8; pub fn post(&self) { fn inner() {} } }\n"
    expected = [f"constant {name}.MOST", f"type {name}.Item", f"method {name}.post"]
    assert defined(text) == (expected if name else [])


def test_the_members_of_a_trait_are_its_own():
    text = "trait Kept: Send { type Held; const N: u8 = 1; fn keep(&self); fn drop(self) {} }\n"
    assert defined(text) == [
        "trait Kept",
        "type Kept.Held",
        "constant Kept.N",
        "method Kept.keep",
        "method Kept.drop",
    ]


def test_what_is_in_an_inline_module_is_named_after_it():
    text = """\
struct Ledger;
mod imp {
    use super::Ledger;
    impl Ledger { fn post() {} }
    impl Own { fn keep() {} }
    struct Own;
    pub mod deep { pub fn refund() {} }
}
"""
    assert defined(text) == [
        "struct Ledger",
        "module imp",
        "method Ledger.post",
        "method imp.Own.keep",
        "struct imp.Own",
        "module imp.deep",
        "function imp.deep.refund",
    ]
    assert entry(text)["modules"] == ["imp", "imp.deep"]


def test_the_declarations_that_a_macro_is_given_are_read():
    text = """\
cfg_unix! { pub fn open() {} impl Ledger { fn post() {} } }
pin_project! { #[derive(Debug)] struct Kept { #[pin] held: u8 } }
lazy_static! { static ref WALL: u8 = 1; }
cfg_if! { if #[cfg(a)] { fn one() {} } else if #[cfg(b)] { fn two() {} } else { fn three() {} } }
table! { posts (id) { id -> Integer, } fn never() {} }
table! { fn never() {} posts (id) }
quick!(fn unread() {});
macro_rules! makes { () => { fn unread() {} } }
"""
    assert defined(text) == [
        "function open",
        "method Ledger.post",
        "struct Kept",
        "field Kept.held",
        "static WALL",
        "function one",
        "function two",
        "function three",
        "macro makes!",
    ]


def test_a_macro_written_in_code_is_called_as_code_calls_it():
    text = """\
#[proc_macro] pub fn table(input: TokenStream) -> TokenStream { input }
#[proc_macro_attribute] pub fn main(a: TokenStream, b: TokenStream) -> TokenStream { b }
#[proc_macro_derive(Kept, attributes(keep))] pub fn derive_kept(input: TokenStream) {}
"""
    assert defined(text) == [
        "macro table!",
        "macro main",
        "macro Kept",
        "function derive_kept",
    ]


def test_quotes_and_comments_are_told_from_code():
    text = """\
//! fn never() {}
/* fn never() {} /* deeper */ fn never() {} */
const A: &str = "fn never() { \\" \\
  {";
const B: &str = r#"fn never() { " {"#;
const C: &[u8] = br"{\\";
const D: [char; 4] = ['{', '\\'', '\\u{7B}', '"'];
const E: u8 = b'{';
fn held<'a>(x: &'a u8) -> f64 { x.0.1; 1..2; 1.5e-3 }
"""
    assert defined(text) == [
        *(f"constant {name}" for name in "ABCDE"),
        "function held",
    ]


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("fn f(]) {}", "line 1: ] closes a ("),
        ("fn f() {", "line 1: { is never closed"),
        ('\nconst A: &str = r#"a";', "line 2: a quote is never closed"),
        ("fn f() {} \\", "line 1: '\\\\' is not read as code"),
        ("/* /* */", "line 1: a comment is never closed"),
        ("fn f();\nlet x = 1;", "line 2: 'let' is not read in a declaration"),
        ("struct A { b }", "line 1: 'b' is not read in a declaration"),
        ("fn (x) {}", "line 1: 'fn' is not read in a declaration"),
        ("const A: u8 = 1", "line 1: 'the end' is not read in a declaration"),
        ("mod a = 1;", "line 1: '=' is not read in a declaration"),
        ("# fn f() {}", "line 1: '#' is not read in a declaration"),
        ("{" * 100_000, "line 1: { is never closed"),
        ("mod a {" * 5_000 + "}" * 5_000, "line 1: nested too deeply"),
    ],
)
def test_a_file_that_is_not_rust_says_why(text, why):
    assert entry(text) == {"error": why}


@pytest.mark.parametrize(
    ("text", "held"),
    [
        ("// @generated by bindgen\nfn f() {}\n", {"left out": "generated"}),
        ("/* automatically generated by rust-bindgen */\nfn f() {}\n", {"left out": "generated"}),
    ],
)
def test_a_file_that_nobody_wrote_is_left_out(text, held):
    assert entry(text) == held
    assert rust.definitions("src/a.rs", text.encode()) == {}
    assert rust.bindings("src/a.rs", text.encode()) is None


@pytest.mark.parametrize(
    "text", ["//! Generated by hand.\nfn f() {}\n", "/*! Generated by hand. */\nfn f() {}\n"]
)
def test_what_a_module_says_it_does_does_not_leave_it_out(text):
    assert defined(text) == ["function f"]


def test_imports_are_read_with_what_they_take():
    text = """\
use crate::money::{self, Order as Sale, rates::*, deep::{refund, r#type}};
pub(crate) use ::serde;
use super::*;
fn f() { use shop::Kept as _; }
#[cfg(test)] use std::io;
extern crate alloc;
extern crate self as shop;
fn g(x: impl Kept + use<'_>) {}
macro_rules! m { () => { use $crate::unread; } }
"""
    assert [tuple(held) for held in entry(text)["imports"]] == [
        ("", ["crate", "money"], "money", 1, False, False),
        ("", ["crate", "money", "Order"], "Sale", 1, False, False),
        ("", ["crate", "money", "rates", "*"], "*", 1, False, False),
        ("", ["crate", "money", "deep", "refund"], "refund", 1, False, False),
        ("", ["crate", "money", "deep", "type"], "type", 1, False, False),
        ("", ["", "serde"], "serde", 2, True, False),
        ("", ["super", "*"], "*", 3, False, False),
        ("", ["shop", "Kept"], "_", 4, False, False),
        ("", ["std", "io"], "io", 5, False, True),
        ("", ["", "alloc"], "alloc", 6, False, False),
        ("", ["crate"], "shop", 7, False, False),
    ]


def test_modules_in_files_of_their_own_are_read_wherever_they_are_named():
    text = """\
pub mod money;
#[path = "odd/place.rs"] #[cfg(unix)] mod unix;
#[cfg(test)] mod tests;
cfg_rt! { mod task; what even is this }
mod imp { mod deep; }
"""
    assert [tuple(held) for held in entry(text)["mods"]] == [
        ("", "money", 1, None, False),
        ("", "unix", 2, "odd/place.rs", False),
        ("", "tests", 3, None, True),
        ("", "task", 4, None, False),
        ("imp", "deep", 5, None, False),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "fn f(total: u8) { g(total) }",
        "fn f((a, total): (u8, u8)) -> u8 { total }",
        "fn f() { let total = 1; g(total) }",
        "fn f() { let (mut total, b): (u8, u8) = x; g(total) }",
        "fn f() { if let Some(total) = x { g(total) } }",
        "fn f() { let Some(ref total) = x else { return }; g(total) }",
        "fn f() { for (i, total) in x { g(total) } }",
        "fn f() { match x { Some(total) if total > 1 => g(total), _ => 1 } }",
        "fn f() { match x { Some(total) => { total } None => 1 } }",
        "fn f() { x.map(|total| total + 1) }",
        "fn f() { x.map(move |a, &total: &u8| -> u8 { total }) }",
        "fn f<const total: u8>() { g(total) }",
        "fn f() { x.total }",
        "fn f() { x.total() }",
        "fn f() { Ledger { total: 1 } }",
        "use money::{a, total};",
        "#[serde(total)] struct A;",
        "macro_rules! m { ($total:expr) => { $total } }",
    ],
)
def test_a_name_that_a_function_declares_is_not_one_from_outside(text):
    assert "total" not in entry(text)["uses"]


@pytest.mark.parametrize(
    "text",
    [
        "fn f(x: u8) { total(x) }",
        "fn f() { let total = total(1); }",
        "fn f() { { let total = 1; } total(1) }",
        "fn f(total: u8) {} fn g() { total() }",
        "fn f() { x.map(total) }",
        "fn f() { match x { Some(y) => total, _ => 1 } }",
        "fn f() { let g = |total| 1; total() }",
        'fn f() { println!("{}", total) }',
        "fn f() { total::<u8>(1) }",
        '#[serde(default = "total")] struct A;',
    ],
)
def test_a_name_from_outside_is_used(text):
    assert "total" in entry(text)["uses"]


@pytest.mark.parametrize("row", ["let ", "for a ", "move | "])
def test_a_long_row_that_declares_is_read_once(monkeypatch, row):
    seen = []
    after = scanner.Tokens.after
    monkeypatch.setattr(
        scanner.Tokens, "after", lambda self, token: seen.append(token) or after(self, token)
    )
    assert entry("fn f() { " + row * 500 + "}\nfn g() {}")["defines"] == [
        ["f", "function", 1],
        ["g", "function", 2],
    ]
    assert len(seen) < 5000


def test_a_type_that_a_declaration_takes_is_no_other():
    text = "fn f<T, U: Held<T>>(x: T) -> U {} struct A<K = u8>(K); impl<V> Kept for A<V> {}"
    assert entry(text)["uses"] == ["A", "Held", "Kept", "u8"]


def test_paths_are_read_with_the_line_where_each_is_first():
    text = """\
fn f() {
    money::refund();
    crate::shop::Ledger::<u8>::open().post();
    ::serde::to_string!(x);
    money::refund();
    <Ledger as Kept>::keep();
    vec![1];
}
#[serde(with = "crate::dates")] struct A;
#[doc = "crate::never"] struct B;
#[cfg(test)] mod tests { fn g() { super::f(); } }
"""
    assert [tuple(held) for held in entry(text)["paths"]] == [
        ("", "::serde::to_string!", False, 4),
        ("", "crate::dates", False, 9),
        ("", "crate::shop::Ledger", False, 3),
        ("", "money::refund", False, 2),
        ("", "vec!", False, 7),
        ("tests", "super::f", True, 11),
    ]
    assert {".Ledger", ".refund", ".keep", "vec!", "to_string!"} <= set(entry(text)["uses"])


def test_what_only_tests_use_is_told_apart():
    text = """\
fn f() { one(); }
#[test] fn t() { two(); }
#[cfg(all(test, unix))] mod tests { fn u() { three(); } }
#[cfg(not(test))] fn g() { four(); }
"""
    held = entry(text)
    assert {"one", "four"} <= set(held["uses"])
    assert not {"two", "three"} & set(held["uses"])
    assert {"two", "three"} <= set(held["tests use"])
    assert "one" in entry("#![cfg(test)]\nfn e() {}\nfn f() { one(); }\n")["tests use"]


def test_tests_are_counted_by_their_marks():
    text = """\
#[test] fn a() {}
#[tokio::test(flavor = "current_thread")] async fn b() {}
#[cfg(test)] mod tests { #[test] #[should_panic] fn c() {} }
proptest! { #[test] fn d(x in 0..3) {} }
#[inline] fn test() {}
"""
    assert rust.test_count(entry(text)) == 4


@pytest.mark.parametrize(
    ("path", "test"),
    [
        ("tests/shop.rs", True),
        ("crates/shop/tests/common/mod.rs", True),
        ("src/tests.rs", True),
        ("src/shop_test.rs", True),
        ("src/test_shop.rs", True),
        ("src/shop.rs", False),
        ("src/testing.rs", False),
        ("examples/shop.rs", False),
    ],
)
def test_a_test_is_told_by_its_name_or_its_folder(path, test):
    assert rust.is_test(path) is test


def test_what_a_crate_says_of_itself():
    text = b"""\
[package]
name = "shop-core"
[lib]
path = "code/shop.rs"
[[bin]]
name = "till"
path = "code/till.rs"
[dependencies]
my-money = { path = "../money" }
rates = { workspace = true }
serde = "1"
[target.'cfg(unix)'.dependencies]
nix-ish = { path = "../nix" }
[workspace.dependencies]
rates = { path = "rates", version = "1" }
[patch.crates-io]
serde = { path = "../serde" }
"""
    assert rust.entry("shop/Cargo.toml", text) == {
        "crate": "shop_core",
        "library": "code/shop.rs",
        "listed": ["my_money", "nix_ish", "rates", "serde"],
        "needs": {"my_money": "../money", "nix_ish": "../nix", "rates": "*", "serde": "../serde"},
        "package": "shop_core",
        "roots": [["bins", "till", "code/till.rs"]],
        "workspace": {"rates": "rates"},
    }
    assert rust.entry("Cargo.toml", b"[package\n") == {}
    assert rust.entry("Cargo.toml", b'package = "a"\nbin = 1\nlib = 2\n')["needs"] == {}
