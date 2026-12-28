"""What is read from one Kotlin file: its definitions, imports, the names it uses, and its tests."""

import pytest

from atlasx import kotlin


def entry(text: str, path: str = "src/Shop.kt") -> dict:
    return kotlin.entry(path, text.encode("utf-8"))


def defined(text: str, path: str = "src/Shop.kt") -> list[str]:
    return [f"{kind} {name}" for name, kind, _ in entry(text, path)["defines"]]


def test_each_kind_of_declaration_at_the_top_is_a_definition():
    text = """\
@file:JvmName("Shops")
package shop
import shop.money.Order
@Serializable(with = Kept::class) data class Ledger<out T : Any>(val a: Int = f(1, 2), b: Map<T, A>)
    : Base<T>(a), Kept by b, Shown where T : Kept
sealed interface Kept
fun interface Sums { fun sum(): Int }
annotation class Mark
object Till : Base()
data object Empty
typealias Total<T> = Map<T, (Int) -> Unit>
suspend inline fun <reified T : Any> refund(order: T, then: (Int) -> Unit = {}): List<T>
    where T : Kept {
}
fun List<Map<String, Int>>.total(): Int = map { it.size }
    .sum()
fun (suspend () -> Unit).start() = Unit
context(Till) internal fun Till?.open() = when (this) { null -> 1; else -> 2 }
const val LIMIT = 30
val limit: Int get() = 1
private var count: Int = 0
    private set
val <T> List<T>.last2: T
    get() { return this[1] }
val lazily by lazy { 1 }
lateinit var later: String; val after = 1
expect fun outside(): Int
actual class There { actual fun here() = 1 }
fun `adds two`() {}
fun `plain`() {}
"""
    assert defined(text) == [
        "class Ledger",
        "property Ledger.a",
        "interface Kept",
        "interface Sums",
        "method Sums.sum",
        "class Mark",
        "object Till",
        "object Empty",
        "type Total",
        "function refund",
        "function total",
        "function start",
        "function open",
        "constant LIMIT",
        "property limit",
        "property count",
        "property last2",
        "property lazily",
        "property later",
        "property after",
        "function outside",
        "actual class There",
        "actual method There.here",
        "function plain",
    ]
    assert entry(text)["receivers"] == {
        "total": ["List"],
        "open": ["Till"],
        "last2": ["List"],
    }


def test_members_are_named_after_their_class():
    text = """\
class Ledger @Inject internal constructor(private val a: Int, b: Int, vararg var c: Int) {
    constructor(a: Int) : this(a, 1) { val never = 1 }
    init { val never = 1 }
    val d = object : Kept { val never = 1 }
    val e: Int
        get() = 1
    var f = 1
        set(value) { field = value }
    fun post() { fun never() {}; class Never }
    fun String.shown() = 1
    inner class Page { val g = 1 }
    companion object { const val MOST = 1; fun of() = Ledger(1) }
    object Key { val h = 1 }
}
class Other { companion object Named : Kept { val i = 1 } }
"""
    assert defined(text) == [
        "class Ledger",
        "property Ledger.a",
        "property Ledger.c",
        "property Ledger.d",
        "property Ledger.e",
        "property Ledger.f",
        "method Ledger.post",
        "method Ledger.shown",
        "class Ledger.Page",
        "property Ledger.Page.g",
        "constant Ledger.MOST",
        "method Ledger.of",
        "object Ledger.Key",
        "property Ledger.Key.h",
        "class Other",
        "object Other.Named",
        "property Other.i",
    ]


def test_the_entries_of_an_enum_come_before_its_members():
    text = """\
enum class Colour(val rgb: Int) {
    RED(1) { override fun shown() = "red" },
    @Deprecated("no") GREEN(2), BLUE(3),
    ;
    abstract fun shown(): String
}
enum class Bare { ONE, TWO }
enum class None { ; val a = 1 }
"""
    assert defined(text) == [
        "enum Colour",
        "property Colour.rgb",
        "entry Colour.RED",
        "method Colour.RED.shown",
        "entry Colour.GREEN",
        "entry Colour.BLUE",
        "method Colour.shown",
        "enum Bare",
        "entry Bare.ONE",
        "entry Bare.TWO",
        "enum None",
        "property None.a",
    ]


def test_a_value_ends_where_the_next_declaration_starts():
    text = """\
val a =
    object : Kept {}
val b = if (x) 1
    else 2
val c = x
    ?.y
    ?: open
val d = data
fun e() = foo +
    fun() { 1 }
val f = 1
@Mark
val g = 1
val h = x as
    Int
"""
    assert defined(text) == [f"property {name}" for name in "abcd"] + ["function e"] + [
        f"property {name}" for name in "fgh"
    ]


def test_a_script_may_hold_statements():
    text = """\
#!/usr/bin/env kotlin
plugins { id("kotlin") }
val version = "1"
group = "shop"
tasks.register("x") { val never = 1 }
if (version == "1") { println("fun never() {}") }
fun refund() = 1
class Ledger
println(version)
val (one, two) = 1 to 2
"""
    assert defined(text, "build.gradle.kts") == [
        "property version",
        "function refund",
        "class Ledger",
        "property one",
        "property two",
    ]
    assert entry(text) == {"error": "line 2: 'plugins' is not read in a declaration"}


def test_code_inside_a_text_is_read_and_its_quotes_are_told_apart():
    text = '''\
val a = "fun never() { \\" ${refund("}")} $limit $ 1"
val b = """fun never() { "$total" ${sum { "}" }} \\"""
val c = $$"""$never $$there"""
val d = """"quoted""""
val e = '{'
val f = '\\''
/* fun never() { /* deeper */ } */
val g = 1 // {
'''
    assert defined(text) == [f"property {name}" for name in "abcdefg"]
    assert set(entry(text)["uses"]) == {"refund", "limit", "total", "sum", "there"}


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("fun f(]) {}", "line 1: ] closes a ("),
        ("class A {", "line 1: { is never closed"),
        ('val a = "a\n"', "line 1: a quote is never closed"),
        ('\nval a = """a"', "line 2: a quote is never closed"),
        ("/* /* */", "line 1: a comment is never closed"),
        ("val a = 1\n)", "line 2: ) closes nothing"),
        ("refund()", "line 1: 'refund' is not read in a declaration"),
        ("class A { refund() }", "line 1: 'refund' is not read in a declaration"),
        ("enum class A { B C }", "line 1: 'C' is not read in a declaration"),
        ("fun List<Int>", "line 1: 'the end' is not read in a declaration"),
        ("typealias A<B", "line 1: '<' is not read in a declaration"),
        ("class A {" * 5_000 + "}" * 5_000, "line 1: nested too deeply"),
    ],
)
def test_a_file_that_is_not_kotlin_says_why(text, why):
    assert entry(text) == {"error": why}


def test_a_file_that_nobody_wrote_is_left_out():
    text = "// Code generated by Wire protocol buffer compiler, do not edit.\nclass A\n"
    assert entry(text) == {"left out": "generated"}
    assert kotlin.definitions("A.kt", text.encode()) == {}
    assert kotlin.bindings("A.kt", text.encode()) is None


def test_imports_are_read_with_what_they_take():
    text = """\
package shop.till
import shop.money.Order
import shop.money.refund as give; import shop.rates.*
import com.squareup.`internal`.Kept
"""
    held = entry(text)
    assert held["package"] == "shop.till"
    assert [tuple(found) for found in held["imports"]] == [
        (["shop", "money", "Order"], "Order", 2),
        (["shop", "money", "refund"], "give", 3),
        (["shop", "rates"], "*", 3),
        (["com", "squareup", "internal", "Kept"], "Kept", 4),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "fun f(total: Int) = total",
        "fun f(vararg total: Int, b: Int = total) { print(total) }",
        "fun f() { val total = 1; print(total) }",
        "fun f() { val total: Int\n total = 1\n print(total) }",
        "fun f() { val (a, total) = x; print(total) }",
        "fun f() { for (total in x) print(total) }",
        "fun f() { for ((a, total) in x) { print(total) } }",
        "fun f() { for (total in x)\n print(total) }",
        "fun f() { try {} catch (total: Error) { print(total) } }",
        "fun f() { when (val total = x()) { 1 -> total } }",
        "fun f() = x.map { total -> total + 1 }",
        "fun f() = x.map { a, (b, total): Pair<Int, Int> -> total }",
        "fun f() { fun total() = 1; total() }",
        "fun f() { fun g(total: Int) = total }",
        "val f = fun(total: Int): Int { return total }",
        "class A(total: Int) { val b = total }",
        "class A(val total: Int) { fun b() = total }",
        "class A { val b = total; val total = 1 }",
        "class A { fun b() = total; companion object { val total = 1 } }",
        "class A { var b = 1\n set(total) { field = total } }",
        "fun <total> f(x: total) = 1",
        "fun f() = g(total = 1)",
        "fun f() = x.total",
        "fun f() = x?.total()",
        "fun f() = X::total",
        "fun f() { return@total 1 }",
        "fun f() { x.map total@{ 1 } }",
        "import shop.total",
    ],
)
def test_a_name_that_is_declared_near_is_not_one_from_outside(text):
    assert "total" not in entry(text)["uses"]


@pytest.mark.parametrize(
    "text",
    [
        "fun f(x: Int) = total(x)",
        "fun f() { val total = total() }",
        "fun f() { val total = 1 +\n total() }",
        "fun f(x: Triple<A, total, B>) = total()",
        "fun f() { run { val total = 1 }; total() }",
        "fun f(total: Int) {}\nfun g() = total()",
        "fun f() = when (x) { total -> 1 }",
        "fun f() = when { total -> 1 }",
        "fun f() = x.map(::total)",
        "fun f() { for (total in total()) {} }",
        "class A { val total = 1 }\nval b = total",
        'val a = "$total"',
        "@total class A",
    ],
)
def test_a_name_from_outside_is_used(text):
    assert "total" in entry(text)["uses"]


def test_a_type_that_a_declaration_takes_is_no_other():
    text = "class A<T : Kept, in U>(x: T) { fun <V> f(y: V): U = 1 }\nval z: T = 1\n"
    assert entry(text)["uses"] == ["Kept", "T"]
    assert entry("class A<T : Kept>(x: T)\nfun <V> f(): V = 1\n")["uses"] == ["Kept"]


def test_names_written_with_their_package_are_noted():
    text = "fun f() = shop.money.Order.of(1) + shop.money.refund(x.y)\nval a = shop.money.Order()\n"
    assert [tuple(found) for found in entry(text)["paths"]] == [
        ("shop.money.Order", 1),
        ("shop.money.refund", 1),
        ("x.y", 1),
    ]


def test_what_only_a_file_or_a_project_sees_is_noted():
    text = "private fun a() {}\ninternal class B { private val c = 1 }\nfun d() {}\n"
    assert (entry(text)["private"], entry(text)["internal"]) == (["a"], ["B"])
    text = "class A(b: B) : shop.Base<Int>(b), Kept by lazy { b } {}\nobject C : D\n"
    assert entry(text)["supers"] == {"A": ["Base", "Kept"], "C": ["D"]}


def test_tests_are_counted_by_their_marks():
    text = """\
class LedgerTest {
    @Test fun a() {}
    @kotlin.test.Test
    fun b() {}
    @ParameterizedTest(name = "x") @ValueSource(ints = [1]) fun c() {}
    @BeforeTest @Kept(Test::class) fun d() {}
    val e = Test()
}
"""
    assert kotlin.test_count(entry(text)) == 3


@pytest.mark.parametrize(
    ("path", "test"),
    [
        ("src/test/kotlin/Shop.kt", True),
        ("src/commonTest/kotlin/Shop.kt", True),
        ("common/test/Shop.kt", True),
        ("src/ShopTest.kt", True),
        ("src/ShopSpec.kt", True),
        ("src/main/kotlin/Shop.kt", False),
        ("src/main/kotlin/Latest.kt", False),
        ("testing/src/Shop.kt", False),
        ("src/main/kotlin/ShopTest.kt", False),
        ("src/commonMain/kotlin/test/Shop.kt", False),
        ("src/commonTest/shop/src/main/kotlin/Shop.kt", True),
    ],
)
def test_a_test_is_told_by_its_name_or_its_folder(path, test):
    assert kotlin.is_test(path) is test
