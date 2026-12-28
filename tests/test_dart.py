"""What is read from one Dart file: its definitions, imports, the names it uses, and its tests."""

import pytest

from atlasx import dart
from atlasx.scanner import Scopes


def entry(text: str, path: str = "lib/shop.dart") -> dict:
    return dart.entry(path, text.encode("utf-8"))


def defined(text: str) -> list[str]:
    return [f"{kind} {name}" for name, kind, _ in entry(text)["defines"]]


def test_each_kind_of_declaration_at_the_top_is_a_definition():
    text = """\
abstract final class Ledger<T extends Order> extends Book<T> with Sums implements Kept {}
mixin Sums on Book {}
mixin class Both {}
class Alias = Book with Sums;
enum Colour { red, green }
extension Totals on List<Order> {}
extension type OrderId(int id) implements int {}
typedef Compare<T> = int Function(T a, T b);
typedef int Older(Order a);
Map<String, List<int>> refund(Order order) => {};
int get total => 1;
set total(int value) {}
const limit = 30, other = <int, int>{1: 2}, last = 3;
final (int, String) pair = (1, 'a');
late var count = 0;
external void outside();
void Function(int)? handler;
"""
    assert defined(text) == [
        "class Ledger",
        "mixin Sums",
        "class Both",
        "class Alias",
        "enum Colour",
        "field Colour.red",
        "field Colour.green",
        "extension Totals",
        "type OrderId",
        "field OrderId.id",
        "type Compare",
        "type Older",
        "function refund",
        "getter total",
        "constant limit",
        "constant other",
        "constant last",
        "constant pair",
        "variable count",
        "function outside",
        "variable handler",
    ]


def test_members_are_named_after_their_class():
    text = """\
class Ledger {
  const Ledger(this.rows) : assert(rows != null), held = const {}, sums = switch (rows) {
    _ => 1,
  }, last = 1;
  Ledger.empty() : rows = [], count = next++ {
    void inner() {}
  }
  factory Ledger.from(Map<String, int> data) = Other;
  Ledger._();
  final List<int> rows, held;
  static late final Map<int, String> sums;
  @override
  (int, int) size() => (1, 2);
  @Deprecated('x') static Future<void> post<T>(T entry) async { if (true) {} }
  bool get isEmpty { return true; }
  int operator +(int other) => 1;
  int operator [](int at) => 1;
  build() => null;
  void sync() {}
}
"""
    assert defined(text) == [
        "class Ledger",
        "constructor Ledger.empty",
        "constructor Ledger.from",
        "constructor Ledger._",
        "field Ledger.rows",
        "field Ledger.held",
        "field Ledger.sums",
        "method Ledger.size",
        "method Ledger.post",
        "getter Ledger.isEmpty",
        "method Ledger.build",
        "method Ledger.sync",
    ]


def test_a_constructor_in_the_head_of_a_class_makes_its_fields():
    text = """\
class const Point(final int x, {required var Map<int, int> y = const {}, int z}) {
  this : assert(x > 0) { print(x); }
  new named(int a);
}
class Empty(int x);
extension type Rates(Map<String, int> held) {}
"""
    assert defined(text) == [
        "class Point",
        "field Point.x",
        "field Point.y",
        "constructor Point.named",
        "class Empty",
        "type Rates",
        "field Rates.held",
    ]


def test_a_constructor_in_the_head_may_have_a_name():
    text = """\
extension type const OrderId._(int id) {}
extension type Rates<T>.of(Map<String, T> held) {}
class Ledger<T>.empty(final int rows) { Ledger(); }
class const Book.new(final int pages);
enum Coin.worth(final int cents) { one.worth(1); }
class Alias.plain;
"""
    assert defined(text) == [
        "type OrderId",
        "constructor OrderId._",
        "field OrderId.id",
        "type Rates",
        "constructor Rates.of",
        "field Rates.held",
        "class Ledger",
        "constructor Ledger.empty",
        "field Ledger.rows",
        "class Book",
        "field Book.pages",
        "enum Coin",
        "constructor Coin.worth",
        "field Coin.cents",
        "field Coin.one",
        "class Alias",
    ]


@pytest.mark.parametrize(
    ("takes", "field"),
    [
        ("(double ascent, double descent)? both", "both"),
        ("(int, int) _bits", "_bits"),
        ("Offset Function(Offset) apply", "apply"),
        ("({int rows, int pages}) size", "size"),
        ("int apply(int row)", "apply"),
        ("@Kept(total) Map<int, List<int>> held", "held"),
    ],
)
def test_the_type_of_what_the_head_takes_makes_no_field(takes, field):
    assert defined(f"extension type Rates({takes});") == ["type Rates", f"field Rates.{field}"]
    assert defined(f"class Rates(int a, {{required final {takes} = (b, c), int d}});") == [
        "class Rates",
        f"field Rates.{field}",
    ]


def test_a_constructor_is_written_without_its_class():
    text = """\
class Ledger {
  factory({String? path}) { return Ledger._(); }
  factory(Set<String> options) => Ledger._();
  const factory(int a) = Other;
  new(int a);
  const new(this.b);
  factory parse(String text) => Ledger._();
  const factory of(int a) = Other;
  new read(String text) : b = 1;
  factory Ledger.from(int a) => Ledger._();
  int factory() => 1;
}
"""
    assert defined(text) == [
        "class Ledger",
        "constructor Ledger.parse",
        "constructor Ledger.of",
        "constructor Ledger.read",
        "constructor Ledger.from",
        "method Ledger.factory",
    ]


@pytest.mark.parametrize(
    "mark",
    ["@old", "@Kept(1)", "@a.Kept.of(1)", "@Kept<int>(1)", "@Kept<int>.of()", "@a.Kept<int>.of(1)"],
)
def test_what_a_mark_is_made_of_is_passed(mark):
    text = f"{mark} class Ledger {{ {mark} {mark} int rows; }}\nenum Coin {{ {mark} one, two }}"
    assert defined(text) == [
        "class Ledger",
        "field Ledger.rows",
        "enum Coin",
        "field Coin.one",
        "field Coin.two",
    ]


def test_the_values_of_an_enum_come_before_its_members():
    text = "enum Coin { @old one(1), two<int>(2), three.big(); const Coin(this.of); final int of; }"
    assert defined(text) == [
        "enum Coin",
        "field Coin.one",
        "field Coin.two",
        "field Coin.three",
        "field Coin.of",
    ]


def test_an_extension_without_a_name_defines_nothing():
    assert (
        defined("extension on String { bool get blank => true; }\nextension<T> on List<T> {}") == []
    )


def test_code_inside_a_text_is_read_and_its_quotes_are_told_apart():
    text = """\
final a = 'It\\'s ${refund({'a': "}"})} and $total';
final b = '''${sum}' ''' r'$raw\\' "x";
final c = 1;
"""
    found = entry(text)
    assert defined(text) == ["constant a", "constant b", "constant c"]
    assert {"refund", "total", "sum"} <= set(found["uses"])
    assert "raw" not in found["uses"]


def test_comments_may_hold_comments():
    assert defined("/* a /* b */ class C {} */ class D {} // class E {}\n") == ["class D"]


def test_imports_are_read_with_what_they_take():
    text = """\
library shop;
import 'dart:io';
import "money.dart" deferred as money show refund, Ledger hide Ledger;
import 'web.dart' if (dart.library.io) 'file.dart';
export 'src/rates.dart' hide secret;
part 'shop.g.dart';
"""
    assert [tuple(held) for held in entry(text)["imports"]] == [
        ("import", "dart:io", 2, None, [], None),
        ("import", "money.dart", 3, ["refund", "Ledger"], ["Ledger"], "money"),
        ("import", "web.dart", 4, None, [], None),
        ("import", "file.dart", 4, None, [], None),
        ("export", "src/rates.dart", 5, None, ["secret"], None),
        ("part", "shop.g.dart", 6, None, [], None),
    ]
    assert entry("part of 'shop.dart';\n")["part of"] == 1


@pytest.mark.parametrize(
    "text",
    [
        "void f(int total) { print(total); }",
        "void f({int? total, List<int> other}) => total;",
        "void f() { final total = 1; print(total); }",
        "void f() { for (final total in x) print(total); }",
        "final f = (total) => total;",
        "final f = (a, total) { print(total); };",
        "class A { A(this.x, int total) : y = total; }",
    ],
)
def test_a_name_that_a_function_declares_is_not_the_one_at_the_top(text):
    assert "total" not in entry(text)["uses"]


@pytest.mark.parametrize(
    "text",
    [
        "void f(int x) { print(total); }",
        "f() => g(const total());",
        "f() { final total(:rate) = x; }",
        "void f() { { final total = 1; } print(total); }",
        "void f(int total) {} final x = total;",
        "void f() { if (total) { return total; } }",
        "void f() => {total: 1};",
        "@total void f() {}",
        "final f = (a) => total;",
    ],
)
def test_a_name_from_outside_is_used(text):
    assert "total" in entry(text)["uses"]


def test_what_follows_a_dot_or_names_what_is_given_is_a_member():
    uses = set(entry("final x = order.rows..add(1)?.last(total: 3, of: Order.empty());")["uses"])
    assert {"order", ".rows", ".add", ".last", ".total", ".of", "Order", "Order.empty"} <= uses
    assert not {"total", "rows", "of"} & uses


def test_a_member_of_the_class_is_not_the_name_that_an_import_gives():
    text = "class A { int total = 1; int f() => total; }\nint g() => limit;"
    uses = set(entry(text)["uses"])
    assert ".total" in uses
    assert "total" not in uses
    assert "limit" in uses


def test_tests_are_counted():
    text = (
        "main() { group('a', () { test('b', () {}); testWidgets('c', (t) async {}); }); x.test(); }"
    )
    assert entry(text)["tests"] == 2


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("lib/shop.g.dart", "class A {}"),
        ("lib/shop.freezed.dart", "class A {}"),
        ("lib/shop.dart", "// GENERATED CODE - DO NOT MODIFY BY HAND\nclass A {}"),
    ],
)
def test_what_a_program_wrote_is_left_out(path, text):
    assert entry(text, path) == {"left out": "generated"}
    assert dart.definitions(path, text.encode()) == {}
    assert dart.bindings(path, text.encode()) is None


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("class A {\n", "line 1: { is never closed"),
        ("class A {}\n}", "line 2: } closes nothing"),
        ("f(]) {}", "line 1: ] closes a ("),
        ("final a = 'x;\n", "line 1: a quote is never closed"),
        ("final a = '${x';\n", "line 1: a quote is never closed"),
        ("/* a", "line 1: a comment is never closed"),
        ("final a = 1", "line 1: 'the end' is not read in a declaration"),
        ("class A { f() ", "line 1: { is never closed"),
        ("f(int x)", "line 1: a declaration does not end"),
        ("class A {\n  int operator +;\n}\nint b;", "line 2: a declaration does not end"),
        ("\n{{name}}", "line 2: '{' is not read in a declaration"),
        ("class A", "line 1: class has no body"),
    ],
)
def test_a_file_that_is_not_dart_says_why(text, why):
    assert entry(text) == {"error": why}
    assert dart.definitions("a.dart", text.encode()) is None
    assert dart.bindings("a.dart", text.encode()) is None


def test_the_scope_that_starts_last_says_whose_a_name_is():
    scopes = Scopes()
    scopes.add("total", 0, 100, True)
    scopes.add("total", 10, 20)
    assert [scopes.of("total", at) for at in (5, 15, 30, 200)] == [True, False, True, None]
    assert scopes.of("other", 5) is None


def test_a_script_may_name_its_interpreter():
    assert defined("#!/usr/bin/env dart\nmain() {}") == ["function main"]


def test_a_package_is_known_by_one_line_of_its_pubspec():
    assert dart.entry("pubspec.yaml", b"# name: no\nname: shop\nversion: 1.0.0\n") == {
        "name": "shop"
    }
    assert dart.entry("pubspec.yaml", b"version: 1.0.0\n") == {}
    assert dart.indexed("app/pubspec.yaml")
    assert not dart.indexed("app/other.yaml")


@pytest.mark.parametrize(
    ("path", "test"),
    [
        ("test/shop_test.dart", True),
        ("shop_test.dart", True),
        ("lib/shop_test.dart", False),
        ("shop_test/lib/src/test/shop.dart", False),
        ("test/shop/lib/shop.dart", True),
        ("test/helpers.dart", True),
        ("app/integration_test/app.dart", True),
        ("lib/shop.dart", False),
        ("lib/testing.dart", False),
    ],
)
def test_a_test_is_known_by_its_name_or_folder(path, test):
    assert dart.is_test(path) is test
