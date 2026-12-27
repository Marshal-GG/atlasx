"""What is read from one Swift file: its definitions, imports, the names it uses, and its tests."""

import pytest

from atlasx import swift


def entry(text: str, path: str = "Sources/Shop/Shop.swift") -> dict:
    return swift.entry(path, text.encode("utf-8"))


def defined(text: str, path: str = "Sources/Shop/Shop.swift") -> list[str]:
    return [f"{kind} {name}" for name, kind, _ in entry(text, path)["defines"]]


def used(body: str) -> set[str]:
    """What a function with [body] uses, but for what follows a dot alone."""
    found = entry(f"func f() {{\n{body}\n}}\n")
    assert "error" not in found, found
    return {name for name in found["uses"] if not name.startswith(".")}


def test_each_kind_of_declaration_at_the_top_is_a_definition():
    text = """\
import Foundation
@available(iOS 15, *) public final class Ledger<Row: Codable>: Base<Row>, Kept where Row: Hashable {
}
@MainActor
struct Page {}
indirect enum Tree { case leaf }
public actor Till {}
public protocol Kept: AnyObject {}
typealias Total<T> = Dictionary<String, (Int) -> T>
@discardableResult public func refund<T>(_ order: T, on day: Date = .now) async throws -> [T]
    where T: Kept {
    let inner = 1
    func nested() {}
    return []
}
func quiet() throws(Failure) {}
let limit = 30, other: Dictionary<String, Int> = [:]
private(set) var count: Int = 0 {
    didSet { print(oldValue) }
}
var shown: String {
    get { "" }
    set(given) { print(given) }
}
var date: Date??
let (first, second) = (1, 2)
let made = Factory()
    .build { $0 + 1 }
    .done()
infix operator +++: AdditionPrecedence
precedencegroup Close { higherThan: AdditionPrecedence }
func +++ (a: Int, b: Int) -> Int { a }
func < <T>(a: Page, b: T) -> Bool { true }
@freestanding(expression) macro url(_ text: String) -> URL = #externalMacro(module: "A", type: "B")
macro plain = #externalMacro(module: "A", type: "B")
#Preview { Page() }
func `default`() {}
func `adds two`() {}
let _ = 1; let after = 2
"""
    assert defined(text) == [
        "class Ledger",
        "struct Page",
        "enum Tree",
        "case Tree.leaf",
        "actor Till",
        "protocol Kept",
        "type Total",
        "function refund",
        "function quiet",
        "constant limit",
        "constant other",
        "variable count",
        "variable shown",
        "variable date",
        "constant first",
        "constant second",
        "constant made",
        "macro url",
        "macro plain",
        "function default",
        "constant after",
    ]


def test_members_are_named_after_their_type():
    text = """\
class Ledger {
    static let shared = Ledger()
    lazy var rows: [Page] = { [] }()
    weak var till: Till?, page: Page?
    private(set) public var open = false
    class func make() -> Ledger { Ledger() }
    class var kind: Int { 1 }
    init?(rows: [Page]) {}
    init!<T>(_ t: T) {}
    convenience init() { self.init(rows: []) }
    deinit { close() }
    subscript(index: Int) -> Page { get { rows[index] } set { rows[index] = newValue } }
    func post(_ page: Page) {}
    static func == (a: Ledger, b: Ledger) -> Bool { true }
    enum Kind: String, CaseIterable {
        case plain = "p", paid(on: Date, by: String)
        case `default`
        var label: String { rawValue }
    }
}
extension Ledger.Kind: Codable where Row == Int {
    var short: String { "" }
}
extension Array where Element == Page {
    func total() -> Int { 0 }
}
extension [Page] { func unnamed() {} }
extension Page? { var isEmptyOrNil: Bool { true } }
protocol Kept {
    associatedtype Row: Codable
    var rows: [Row] { get }
    func keep(_ row: Row)
    init(row: Row)
}
"""
    assert defined(text) == [
        "class Ledger",
        "property Ledger.shared",
        "property Ledger.rows",
        "property Ledger.till",
        "property Ledger.page",
        "property Ledger.open",
        "method Ledger.make",
        "property Ledger.kind",
        "method Ledger.post",
        "enum Ledger.Kind",
        "case Ledger.Kind.plain",
        "case Ledger.Kind.paid",
        "case Ledger.Kind.default",
        "property Ledger.Kind.label",
        "property Ledger.Kind.short",
        "method Array.total",
        "property Page.isEmptyOrNil",
        "protocol Kept",
        "type Kept.Row",
        "property Kept.rows",
        "method Kept.keep",
    ]


def test_code_for_one_build_is_read_like_the_rest():
    text = """\
#if os(iOS) && canImport(UIKit) // the phone
func open() {}
#elseif DEBUG
func open() {}
#else
func close() {}
#endif
let made = Page()
    #if DEBUG
    .shown()
    #endif
    .done()
"""
    assert defined(text) == ["function open", "function close", "constant made"]


def test_texts_are_told_from_code():
    text = '''\
let a = "x \\(name(of: "y")) \\" z", b = #"raw \\ " \\#(held) "#, c = """
  several "quoted" lines \\(kept)
  """
let d = #""""#, e = ##"a"#b"##, g = ""
let h = /"[^"/]+\\/"/, i = #/a"b/#, j = total/count/2
let k = text.contains(/\\d"/) ? 1 : 2
let l = 1.5e-3 + 0x1p-2 + .5 + 1_000
/* a /* nested */ comment */ let z = 1
'''
    assert defined(text) == [f"constant {name}" for name in "abcdeghijklz"]
    assert {"name", "held", "kept", "total", "count"} <= set(entry(text)["uses"])


def test_imports_say_what_they_take():
    text = """\
import Foundation
@testable import Shop
@_exported import Money
public import Till
import struct Money.Ledger
import Shop.Pages
@preconcurrency import class Till.Drawer
"""
    assert entry(text)["imports"] == [
        ["Foundation", "", False, False, 1],
        ["Shop", "", True, False, 2],
        ["Money", "", False, True, 3],
        ["Till", "", False, True, 4],
        ["Money", "Ledger", False, False, 5],
        ["Shop", "", False, False, 6],
        ["Till", "Drawer", False, False, 7],
    ]


def test_who_may_see_a_name_is_kept():
    text = """\
public struct A {}
open class B {}
package func c() {}
private struct D {}
fileprivate let e = 1
struct F {}
public private(set) var i = 1
private extension F { func g() {} }
public extension F { struct H {} }
"""
    assert entry(text)["public"] == ["A", "B", "c", "i"]
    assert entry(text)["private"] == ["D", "e"]


@pytest.mark.parametrize(
    ("body", "names"),
    [
        ("let x = y\nx()", {"y"}),
        ("let x = x\nx()", {"x"}),
        ("let (x, _) = y, z = 1\nx(z)", {"y"}),
        ("let a = 1, b = a\nb()", {"a"}),
        ("var x: Page = y\nx = z", {"Page", "y", "z"}),
        ("let x = Dictionary<Key, Page>(), y = 2\ny()", {"Dictionary", "Key", "Page"}),
        ("if let x = y { x() } else { x() }", {"y", "x"}),
        ("if let x = y, let z = x { z() }", {"y"}),
        ("if let x { x() }", {"x"}),
        ("if let x, x.ok { x() }", {"x"}),
        ("guard let x = y else { return }\nx()", {"y"}),
        ("while let x = y.next() { x() }\nx()", {"y", "y.next", "x"}),
        ("for x in xs where x.ok { x() }\nx()", {"xs", "x"}),
        ("for (i, x) in x.all() { x(i) }", {"x", "x.all"}),
        ("for try await x in xs { x() }", {"xs"}),
        ("for case let x? in xs { x() }", {"xs"}),
        (
            "switch y {\ncase let .paid(x, on: d) where d > 1:\n x(d)\ncase .o(let z):\n x(z)\n}",
            None,
        ),
        (
            "switch y {\ncase One, Two.three: return\ndefault: break\n}",
            {"y", "One", "Two", "Two.three"},
        ),
        ("if case .paid(let x) = y { x() }", {"y"}),
        ("do { try a() } catch let e as Failure { e() } catch { error() }", {"a", "Failure"}),
        ("error()", {"error"}),
        ("run { a, b in a(b, c) }", {"run", "c"}),
        ("run { (a: Page, b) -> Int in a(b) }", {"run", "Page", "Int"}),
        ("run { [weak self, x = y, z] in x(z) }", {"run", "y", "z"}),
        ("run { @Sendable [weak x] a in a(x) }", {"run", "Sendable", "x"}),
        ("run { a(b) }", {"run", "a", "b"}),
        ("run { for a in b { a() } }", {"run", "b"}),
        ("run { $0.a($1) }", {"run"}),
        ("func g<T: Kept>(_ a: T, to b: Page) -> T { a(b) }\ng()", {"Kept", "Page"}),
        ("struct Row { let cell: Page }\nRow()", {"Page"}),
        ("typealias Row = Page\nRow()", {"Page"}),
        ("send(to: x, by : y)", {"send", "x", "by", "y"}),
        ("x[safe: i] = [key: v]", {"x", "i", "key", "v"}),
        ("await a(some)\nany\nlet b: some Kept = open", {"a", "some", "any", "Kept", "open"}),
        ("a ? b : c", {"a", "b", "c"}),
        ("Shop.Page.open()", {"Shop", "Shop.Page"}),
        ("x?.y!.z(.w)", {"x"}),
        ("\\Page.title", {"Page", "Page.title"}),
        ("@Kept var x = 1\nx()", {"Kept"}),
        ("`default`()", {"default"}),
        ('print("a \\(x) b")', {"print", "x"}),
        ("newValue()", {"newValue"}),
        ("let x = y as\n    x()\nx()", {"y", "x"}),
        ("lazy var a = b\na()", {"b"}),
    ],
)
def test_a_use_is_a_name_that_is_not_the_function_s_own(body, names):
    assert used(body) == ({"y", "x"} if names is None else names)


def test_what_a_declaration_takes_is_its_own():
    text = """\
class Ledger<Row> {
    var rows: [Row] = []
    var open: Bool { get { flag } set(given) { given(newValue) } }
    init(rows: [Row]) { rows() }
    subscript(at index: Int) -> Row { index }
    func post(_ page: Page, by who: Who = me) { page(who); rows(); Ledger2() }
    enum Kind { case paid(on: Date, Who) }
}
"""
    uses = {name for name in entry(text)["uses"] if name[0] != "."}
    assert uses == {"Bool", "Date", "Int", "Ledger2", "Page", "Who", "flag", "me"}
    assert ".rows" in entry(text)["uses"]


@pytest.mark.parametrize(
    ("path", "text", "count"),
    [
        (
            "Tests/ShopTests/A.swift",
            "class A: XCTestCase { func testAdds() {}; func helps() {} }",
            1,
        ),
        ("Tests/ShopTests/A.swift", "class A { func testing(_ a: Int) {} }\nfunc testB() {}", 0),
        ("Sources/Shop/A.swift", "class A { func testAdds() {} }", 0),
        (
            "Tests/ShopTests/A.swift",
            "@Test func adds() {}\n@Suite struct A { @Test(.tags(.b)) func c() {} }",
            2,
        ),
        ("Tests/ShopTests/A.swift", "@Test(arguments: [1]) func testAdds(a: Int) {}", 1),
        ("Tests/ShopTests/A.swift", "@Testing.Test func adds() {}", 1),
    ],
)
def test_tests_are_counted_by_their_mark_or_their_name(path, text, count):
    assert swift.test_count(entry(text, path)) == count


@pytest.mark.parametrize(
    ("path", "yes"),
    [
        ("Tests/ShopTests/A.swift", True),
        ("Shop/test/A.swift", True),
        ("ShopTests/A.swift", True),
        ("Shop/LedgerTests.swift", True),
        ("Shop/LedgerSpec.swift", True),
        ("Shop/Latest.swift", False),
        ("Shop/Contests/A.swift", False),
    ],
)
def test_a_test_is_known_by_its_folder_or_its_name(path, yes):
    assert swift.is_test(path) is yes


def test_code_that_nobody_wrote_here_is_left_out():
    assert entry("// DO NOT EDIT.\n// Generated by the protoc.\nstruct A {}\n") == {
        "left out": "generated"
    }
    for folder in ("Pods/A", "Carthage/B", ".build/c", "Sources/Shop/Shop.docc/Tutorials"):
        assert not swift.indexed(f"{folder}/a.swift")
        assert swift.definitions(f"{folder}/a.swift", b"struct A {}") == {}
    assert swift.indexed("Sources/Shop/Podsy/a.swift")


def test_only_a_script_holds_statements_outside_functions():
    text = "let a = 1\nprint(a)\nfor b in c { b() }\nfunc d() {}\n"
    for path in ("Sources/run/main.swift", "Package.swift", "Package@swift-5.9.swift"):
        assert defined(text, path) == ["constant a", "function d"]
    assert defined("#!/usr/bin/swift\n" + text) == ["constant a", "function d"]
    assert "error" in entry("func d() {}\nprint(a)\n")


@pytest.mark.parametrize(
    "text",
    [
        "struct A {",
        "struct A }",
        "struct A",
        "func f",
        "func f<T() {}",
        "let 3 = 1",
        'let a = "b',
        'let a = #"b"',
        "let a = #/b",
        "struct A { x = 1 }",
        "case a",
        "struct A { case a }",
        "extension { }",
        "let a = 1 /* b",
    ],
)
def test_what_is_not_read_is_refused_with_its_line(text):
    assert entry(text)["error"].startswith("line ")
    assert swift.definitions("a.swift", text.encode()) is None
    assert swift.bindings("a.swift", text.encode()) is None


def test_a_package_lists_its_modules():
    text = """\
let package = Package(name: "shop", products: [.library(name: "S", targets: ["S"])], targets: [
    .target(name: "Shop", dependencies: [.product(name: "X"), .target(name: "Till")]),
    .target(name: "Till", path: "Till/Code/", resources: [.copy(path: "a")]),
    .testTarget(name: "Shop-Tests", dependencies: ["Shop"], path: "Tests"),
    .macro(name: "Marks"),
])
"""
    assert entry(text, "Package.swift")["targets"] == [
        ["Shop", ""],
        ["Till", ""],
        ["Till", "Till/Code"],
        ["Shop-Tests", "Tests"],
        ["Marks", ""],
    ]
    assert "targets" not in entry(text)
