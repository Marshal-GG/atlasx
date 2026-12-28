"""What is read from one Java file: its definitions, imports, the names it uses, and its tests."""

import pytest

from atlasx import java


def entry(text: str, path: str = "src/Shop.java") -> dict:
    return java.entry(path, text.encode("utf-8"))


def defined(text: str) -> list[str]:
    return [f"{kind} {name}" for name, kind, _ in entry(text)["defines"]]


def used(body: str) -> set[str]:
    """What a method with [body] uses, but for what follows a dot alone."""
    found = entry(f"class Shop {{ void f() {{\n{body}\n}} }}\n")
    assert "error" not in found, found
    return {name for name in found["uses"] if not name.startswith(".")}


def test_each_kind_of_declaration_is_a_definition():
    text = """\
package shop;
import java.util.*;
@Deprecated(since = "1") public final class Ledger<T extends Comparable<T> & Kept, U>
    extends base.Base<T> implements Kept, Map.Entry<T, U> {
  private static final int LIMIT = 30, other[] = {1, 2};
  Map<String, List<int[]>> rows = new HashMap<String, List<int[]>>();
  int grid[][] = {};
  @Nullable String @Nullable [] marked;
  static { rows(); }
  { rows(); }
  public Ledger(int a) throws IOException { this.a = a; }
  <V> Ledger(V v) {}
  public static <A, B extends A> Map<A, B> map(A a, B... b) throws X, Y { int inner; return null; }
  abstract void bare();
  native int[] listed()[];
  @Override public String toString() { return ""; }
  default void given() {}
  static class Row { int cell; }
  enum Kind implements Kept {
    PLAIN, @Old PAID(1) { @Override int day() { return 1; } int hidden; }, LAST,;
    int day() { return 0; }
  }
  enum Empty { A, B }
  ;
}
interface Kept { int KEPT = 1; void keep(); interface Inner {} }
@interface Mark { String value() default "a"; int[] days() default {1, 2}; }
record Page<T>(@Id int number, List<T> rows, String... more) implements Kept {
  static int count;
  Page { check(number); }
  Page(int number) { this(number, null); }
  int half() { return number / 2; }
}
sealed interface Till permits Drawer {}
non-sealed class Drawer implements Till { int sealed, record; Object record() { return null; } }
class $Odd_1 {}
"""
    assert defined(text) == [
        "class Ledger",
        "field Ledger.LIMIT",
        "field Ledger.other",
        "field Ledger.rows",
        "field Ledger.grid",
        "field Ledger.marked",
        "method Ledger.map",
        "method Ledger.bare",
        "method Ledger.listed",
        "method Ledger.toString",
        "method Ledger.given",
        "class Ledger.Row",
        "field Ledger.Row.cell",
        "enum Ledger.Kind",
        "constant Ledger.Kind.PLAIN",
        "constant Ledger.Kind.PAID",
        "constant Ledger.Kind.LAST",
        "method Ledger.Kind.day",
        "enum Ledger.Empty",
        "constant Ledger.Empty.A",
        "constant Ledger.Empty.B",
        "interface Kept",
        "field Kept.KEPT",
        "method Kept.keep",
        "interface Kept.Inner",
        "annotation Mark",
        "method Mark.value",
        "method Mark.days",
        "record Page",
        "component Page.number",
        "component Page.rows",
        "component Page.more",
        "field Page.count",
        "method Page.half",
        "interface Till",
        "class Drawer",
        "field Drawer.sealed",
        "field Drawer.record",
        "class $Odd_1",
    ]
    found = entry(text)
    assert found["defines"][0] == ["Ledger", "class", 3]
    assert found["closed"] == ["$Odd_1", "Drawer", "Kept", "Mark", "Page", "Till"]
    assert found["package"] == "shop"
    assert found["supers"]["Ledger"] == ["Base", "Kept", "Entry"]


def test_imports_are_read_whole():
    text = """\
package shop.app;
import shop.money.Ledger;
import static shop.money.Ledger.LIMIT;
import shop.money.*;
import static shop.money.Ledger.*;
import module java.base;
void main() { print(); }
"""
    assert entry(text)["imports"] == [
        [["shop", "money", "Ledger"], "Ledger", 2],
        [["shop", "money", "Ledger", "LIMIT"], "LIMIT", 3],
        [["shop", "money"], "*", 4],
        [["shop", "money", "Ledger"], "*", 5],
    ]
    assert defined(text) == ["function main"]
    assert {".Ledger", ".LIMIT", "print"} == set(entry(text)["uses"])


def test_a_file_of_a_module_defines_nothing():
    for start in ("module", "@Deprecated open module"):
        text = f"import a.B;\n{start} shop.app {{ requires transitive a.b; exports c; }}\n"
        assert entry(text)["defines"] == []
        assert entry(text)["uses"] == [".B"] if start == "module" else ["Deprecated"]


@pytest.mark.parametrize(
    ("body", "names"),
    [
        ("Page x = y; x();", {"Page", "y"}),
        ("int x = 1; x();", set()),
        ("final Page[] x = {}; x();", {"Page"}),
        ("List<Page> x; x();", {"List", "Page"}),
        ("List<? extends Page>[] x = y; x();", {"List", "Page", "y"}),
        ("web.Page x; x();", {"web", "web.Page"}),
        ("@Nullable Page[] x; x();", {"Nullable", "Page"}),
        ("for (Page x : y) { x(); }", {"Page", "y"}),
        (
            "try (Page x = y()) { x(); } catch (A | web.B e) { e(); }",
            {"Page", "y", "A", "web", "web.B"},
        ),
        ("run(x -> x(y)); ", {"run", "y"}),
        ("run((x, z) -> x(z, y)); ", {"run", "y"}),
        ("run((Page x, int z) -> { x(z); });", {"run", "Page"}),
        ("run(x, z);", {"run", "x", "z"}),
        ("if (y instanceof Page x && x.ok) { x(); }", {"y", "Page"}),
        ("if (y instanceof Page(int x, Row z)) { x(z); }", {"y", "Page", "Row"}),
        (
            "switch (y) { case Page x when x.ok -> x(); case A -> z(); default -> {} }",
            {"y", "Page", "A", "z"},
        ),
        ("return x;", {"x"}),
        ("throw x;", {"x"}),
        ("if (a) x = 1; else z = 2;", {"a", "x", "z"}),
        ("boolean x = a < b && c > d; d();", {"a", "b", "c", "d"}),
        ("new Page<Row>() { int x; void g() { x(); } };", {"Page", "Row"}),
        ("class Row {} new Row();", set()),
        ("record Row(Page x) {} new Row(y);", {"Page", "y"}),
        ("outer: for (;;) { break outer; } while (a) { continue; }", {"a"}),
        ("a ? b : c;", {"a", "b", "c"}),
        ("Page.of(Row::new).x();", {"Page", "Page.of", "Row"}),
        ("shop.money.Ledger.of();", {"shop", "shop.money"}),
        ("@Old(since = X) int a = b;", {"Old", "X", "b"}),
        (
            'x = \'a\' + "a\\"b" + \'\\\'\' + """\n  a "b" \\""" c\n""" + 0x1p-2 + 1e+9 + .5 + "";',
            {"x"},
        ),
        ("/* a // */ x(); // y()\n", {"x"}),
        ("x[0] = y[z];", {"x", "y", "z"}),
    ],
)
def test_a_use_is_a_name_that_is_not_the_function_s_own(body, names):
    assert used(body) == names


def test_what_a_declaration_takes_is_its_own():
    text = """\
class Ledger<Row extends Kept> extends Builder<Row> {
  Row row;
  static class Builder {}
  <T extends Row> T post(T page, @Mark("a") Page... pages) { page(pages); return row; }
  void other(Ledger this, int[] cells) { cells(); new T(); }
  Builder made;
  void later() { page(); }
}
"""
    uses = {name for name in entry(text)["uses"] if name[0] != "."}
    assert uses == {"Builder", "Kept", "Ledger", "Mark", "Page", "T", "page"}
    assert {".row", ".Builder"} <= set(entry(text)["uses"])


def test_a_name_with_its_package_is_noted():
    text = "class A { shop.money.Ledger a; Object b = shop.money.Ledger.of(); int c = x.y.z; }\n"
    assert entry(text)["paths"] == [["shop.money.Ledger", 1]]


@pytest.mark.parametrize(
    ("path", "text", "count"),
    [
        ("src/test/A.java", "class A { @Test void a() {} @Before void b() {} }", 1),
        ("src/test/A.java", "class A { @org.junit.Test(timeout = 1) public void a() {} }", 1),
        (
            "src/test/A.java",
            "class A { @ParameterizedTest @ValueSource(ints = 1) void a(int b) {} }",
            1,
        ),
        (
            "src/test/A.java",
            "class A { public void testA() {} void testB() {} public void testC(int a) {} }",
            1,
        ),
        ("src/main/A.java", "class A { public void testA() {} }", 0),
        ("src/test/A.java", "class A { Object a = new B() { @Test void c() {} }; }", 0),
        ("src/test/A.java", "enum A { B { @Test void c() {} } }", 0),
    ],
)
def test_tests_are_counted_by_their_mark_or_their_name(path, text, count):
    assert java.test_count(entry(text, path)) == count


@pytest.mark.parametrize(
    ("path", "yes"),
    [
        ("src/test/java/A.java", True),
        ("javatests/A.java", True),
        ("src/integrationTest/A.java", True),
        ("java/LedgerTest.java", True),
        ("java/LedgerTests.java", True),
        ("java/LedgerTestCase.java", True),
        ("java/LedgerIT.java", True),
        ("java/TestLedger.java", True),
        ("java/Testing.java", False),
        ("java/Latest.java", False),
        ("src/testing/A.java", False),
        # What is built for others is no test: JUnit itself has a class called so.
        ("src/main/java/org/junit/RepeatedTest.java", False),
        ("boot/src/main/java/org/boot/test/A.java", False),
        ("src/dockerTest/shop/src/main/java/A.java", True),
        ("domain/main/test/A.java", True),
    ],
)
def test_a_test_is_known_by_its_folder_or_its_name(path, yes):
    assert java.is_test(path) is yes


def test_code_that_nobody_wrote_here_is_left_out():
    text = "// Generated by the protocol buffer compiler.  DO NOT EDIT!\nclass A {}\n"
    assert entry(text) == {"left out": "generated"}
    assert java.definitions("A.java", text.encode()) == {}


def test_a_build_file_is_held_and_not_read():
    assert java.indexed("a/pom.xml")
    assert not java.indexed("a/web.xml")
    assert java.entry("a/pom.xml", b"<project>") == {}


@pytest.mark.parametrize(
    "text",
    [
        "class A {",
        "class A }",
        "class A",
        "class A extends B { int }",
        "class A { int 3; }",
        "class A { int a }",
        "class A { void f() }",
        "class A { f() {} }",
        "class A { x = 1; }",
        "class A = 1;",
        "class A { int a, 3; }",
        "class A { int a = 1 }",
        "class A<T { }",
        "enum A { b c }",
        "record A { }",
        "import a.b",
        "import ;",
        "module a { requires b;",
        "module a = b;",
        'class A { String a = "b; }',
        'class A { String a = """b; }',
        "class A { @Old }",
        "class A { int if; }",
        "class A { /* b }",
    ],
)
def test_what_is_not_read_is_refused_with_its_line(text):
    assert entry(text)["error"].startswith("line ")
    assert java.definitions("A.java", text.encode()) is None
    assert java.bindings("A.java", text.encode()) is None
