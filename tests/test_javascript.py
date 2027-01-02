"""What is read from one JavaScript or TypeScript file: its definitions, exports, imports, the names
it uses, and when it says that it cannot tell."""

import time

import pytest

from atlasx import javascript


def entry(text: str, path: str = "app.js") -> dict:
    return javascript.entry(path, text.encode("utf-8"))


def defines(text: str, path: str = "app.js") -> list[str]:
    """``kind name`` for each definition, in the order of the file."""
    return [f"{kind} {name}" for name, kind, _ in entry(text, path)["defines"]]


def names(text: str, path: str = "app.js") -> list[str]:
    return [name for name, _, _ in entry(text, path)["defines"]]


# Definitions


def test_functions_classes_and_exported_constants_are_defined_each_with_its_line():
    text = (
        "import { ref } from 'store';\n"
        "export const LIMIT = 3;\n"
        "const inner = 4;\n"
        "function refund(order) {\n"
        "  function nested() {}\n"
        "  return order;\n"
        "}\n"
        "const total = (items) => items.length;\n"
        "const later = async function () {};\n"
        "export default class Ledger {\n"
        "  rate = 0.5;\n"
        "  constructor() {}\n"
        "  async balance() { return 0; }\n"
        "  static from = (rows) => new Ledger(rows);\n"
        "  get size() { return 1; }\n"
        "  set size(value) {}\n"
        "  #hidden() {}\n"
        "  [Symbol.iterator]() {}\n"
        "}\n"
    )
    assert entry(text)["defines"] == [
        ["LIMIT", "constant", 2],
        ["refund", "function", 4],
        ["total", "function", 8],
        ["later", "function", 9],
        ["Ledger", "class", 10],
        ["Ledger.rate", "field", 11],
        ["Ledger.balance", "method", 13],
        ["Ledger.from", "method", 14],
        ["Ledger.size", "method", 15],
    ]


def test_a_constant_counts_when_it_is_exported_anywhere_in_the_file():
    assert defines("const a = 1, b = 2;\nexport { a };\n") == ["constant a"]
    assert defines("const a = 1;\nexport default a;\n") == ["constant a"]
    assert defines("const a = 1, b = 2;\nmodule.exports = { b };\n") == ["constant b"]
    assert defines("export const { a, b: c, ...d } = x, [e] = y;\n") == [
        "constant a",
        "constant c",
        "constant d",
        "constant e",
    ]


def test_code_without_semicolons_is_read_line_by_line():
    text = (
        "const a = 1\n"
        "const b = () => a\n"
        "let c\n"
        "function d() {}\n"
        "run()\n"
        "class E {\n  f = 1\n  g\n  async\n  h() {}\n}\n"
        "export { a, c }\n"
    )
    assert defines(text) == [
        "constant a",
        "function b",
        "constant c",
        "function d",
        "class E",
        "field E.f",
        "field E.g",
        "field E.async",
        "method E.h",
    ]


def test_what_a_function_gives_back_at_once_is_not_the_function():
    assert defines("export const a = (() => 1)(), b = function () {}.call(this);\n") == [
        "constant a",
        "constant b",
    ]


def test_typescript_s_types_are_defined_with_their_members():
    text = (
        "export interface Order extends Base<{ a: 1 }> {\n"
        "  id: string; pay?(): void; [key: string]: any\n"
        "}\n"
        "type Row = { id: string, total: () => number }\n"
        "type Kind = 'a' | 'b'\n"
        "enum Colour { Red, Green = 'g' }\n"
        "declare const VERSION: string\n"
        "export namespace Money { export function add() {} function hidden() {} }\n"
        "declare global { interface Window { shop: string } interface Till { open: true } }\n"
        "declare module 'express' { interface Request { shop: string } }\n"
        "declare module Old { export type Price = number }\n"
    )
    assert defines(text, "app.ts") == [
        "interface Order",
        "field Order.id",
        "method Order.pay",
        "type Row",
        "field Row.id",
        "field Row.total",
        "type Kind",
        "enum Colour",
        "field Colour.Red",
        "field Colour.Green",
        "namespace Money",
        "function Money.add",
        "namespace Old",
        "type Old.Price",
    ]


def test_a_class_in_typescript_is_read_past_its_types():
    text = (
        "export abstract class Repo<T extends { id: string } = {}> implements Store<T> {\n"
        "  private rows: Map<string, () => void> = new Map<string, () => void>()\n"
        "  constructor(private readonly db: Db, limit = 1) { super() }\n"
        "  find(id: string): { row: T } | undefined { return undefined }\n"
        "  find(id: number): { row: T }\n"
        "  abstract count(): number\n"
        "  @Input({ alias: 'n' }) name?: string\n"
        "}\n"
    )
    assert defines(text, "app.ts") == [
        "class Repo",
        "field Repo.rows",
        "field Repo.db",
        "method Repo.find",
        "method Repo.count",
        "field Repo.name",
    ]


def test_an_overloaded_function_is_one_definition():
    text = "function pay(a: string): void\nfunction pay(a: number): void\nfunction pay(a) {}\n"
    assert entry(text, "app.ts")["defines"] == [["pay", "function", 1]]


def test_a_type_that_ends_with_void_ends_its_line():
    text = "type Later = () => void\ntype Row = { id: string }\n"
    assert names(text, "app.ts") == ["Later", "Row", "Row.id"]


def test_common_js_exports_are_defined_where_they_are_given():
    text = (
        "exports.pay = function () {};\n"
        "exports.RATE = 2;\n"
        "module.exports.later = () => {};\n"
        "module.exports = { total() {}, sum: (a) => a, LIMIT: 3, ...others };\n"
    )
    assert defines(text) == [
        "function pay",
        "constant RATE",
        "function later",
        "function total",
        "function sum",
        "constant LIMIT",
    ]
    assert defines("module.exports = class Ledger { post() {} };\n") == [
        "class Ledger",
        "method Ledger.post",
    ]


@pytest.mark.parametrize(
    "opening",
    ["(function () {", "(() => {", ";(async () => {", "!function (page) {", "(page => {"],
)
def test_a_script_wrapped_in_a_function_called_at_once_is_read_inside_it(opening):
    closing = "}(this)" if opening.startswith("!") else "})()"
    assert names(f"{opening}\n  function boot() {{}}\n{closing};\nfunction after() {{}}\n") == [
        "boot",
        "after",
    ]


def test_a_function_handed_to_another_is_not_the_top_of_the_file():
    assert (
        names("run(function () {\n  function inner() {}\n});\nfoo(() => { class A {} });\n") == []
    )


# What is not code


def test_quotes_comments_and_patterns_hide_what_is_in_them():
    text = (
        "// it's } not code\n"
        "/* { function a() {} */\n"
        'const b = \'} function c() {}\', d = "\\"}";\n'
        "const e = /[/}'\"]\\/}/g, f = total / 2 / count;\n"
        "if (e) /}/.test(b);\n"
        "function g() {}\n"
    )
    assert names(text) == ["g"]


def test_a_line_ends_with_a_return_alone_too():
    assert entry("// one\rfunction a() {}\r// two\r\nfunction b() {}\n")["defines"] == [
        ["a", "function", 2],
        ["b", "function", 4],
    ]
    assert names("// one\u2028function a() {}\n") == ["a"]
    assert "error" not in entry("#!/usr/bin/env node")


def test_templates_are_read_through_the_code_in_them():
    text = (
        "const a = `} ${b.map((c) => `${c}}` + '`')} function d() {}`;\n"
        "const e = `\\` ${{ f: 1 }.f} $ \\${`;\n"
        "function g() {}\n"
    )
    assert names(text) == ["g"]
    assert "c" in entry(text)["uses"]


def test_a_slash_after_a_value_divides():
    # Read as a pattern, "/ c, d = { e: f[0] /" would hide a bracket that is then missed.
    text = "const a = (b) / c, d = { e: f[0] / 2 }, g = h++ / 2 / { i: 1 }.i;\nfunction j() {}\n"
    assert names(text) == ["j"]


def test_jsx_is_told_from_code():
    text = (
        "export const Page = () => (\n"
        '  <Layout title="it\'s >" on={() => { go(`${here}`) }}>\n'
        "    <p>Don't {count} // not a comment</p>\n"
        "    {ok ? <Menu.Item /> : <></>}\n"
        "  </Layout>\n"
        ")\n"
        "export function Other() { return a < b && c > d }\n"
    )
    assert names(text, "page.jsx") == ["Page", "Other"]
    uses = entry(text, "page.jsx")["uses"]
    assert {"Layout", "Menu.Item", "count", "here"} <= set(uses)
    assert "p" not in uses
    assert "Don" not in uses


def test_type_parameters_are_not_taken_for_jsx():
    text = (
        "type Pick = <T>(value: T) => T\n"
        "export const first = <T,>(rows: T[]) => rows[0]\n"
        "export const Row = <T extends object>(props: T) => <li>{props.name}</li>\n"
        "export function Last() { return <List<Order> rows={[]} /> }\n"
    )
    assert names(text, "page.tsx") == ["Pick", "first", "Row", "Last"]
    assert names("const a = <T>(b: T) => b\nlet c = <Foo>d\nfunction e() {}\n", "app.ts") == [
        "a",
        "e",
    ]


def test_a_file_that_can_hold_no_jsx_is_not_searched_for_it():
    # In a .tsx file, what is between "<Row>" and "</Row>" would be an element's text.
    text = "const row = <Row>rows[0];\nfunction first() {}\nconst end = '</Row>';\n"
    assert names(text, "app.ts") == ["first"]


def test_type_arguments_do_not_end_a_list_of_variables():
    text = "export const a = new Map<string, Set<number>>(), b = 1 < 2, c = 3 > 2;\n"
    assert names(text, "app.ts") == ["a", "b", "c"]


def test_a_first_line_that_names_an_interpreter_is_skipped():
    assert names("#!/usr/bin/env node's\nfunction run() {}\n") == ["run"]


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("function a() {\n  b(\n}\n", "line 3: } closes a ("),
        ("function a() {}\n)\n", "line 2: ) closes nothing"),
        ("function a() {\n", "line 1: { is never closed"),
        ("function a() {}\nlet b = 'it\n", "line 2: a quote is never closed"),
        ("function a() {}\nlet b = `${c}\n", "line 2: a template is never closed"),
        ("function a() {}\n/* b\n", "line 2: a comment is never closed"),
        ("function a() {}\nlet b = \\c\n", "line 2: '\\\\' is not read as code"),
        ("// for the class\npay(order) {\n}\n", "line 2: pay() has a body and no class"),
    ],
)
def test_a_file_that_does_not_come_out_even_is_kept_with_the_reason(text, why):
    assert entry(text) == {"error": why}


def test_a_block_after_a_call_or_a_condition_is_not_a_method():
    text = (
        "if (a) { b() }\nfor await (const c of d) { e() }\nswitch (f) { default: }\n"
        "try { g() } catch (h) { i() }\nj()\n{ k() }\nfunction* l() { }\nfunction m() { }\n"
    )
    assert names(text) == ["l", "m"]


def test_a_file_that_is_not_utf_8_is_kept_with_the_reason():
    assert javascript.entry("app.js", b"let a\nlet b = '\xe9'\n") == {"error": "line 2: not UTF-8"}


def test_a_file_nested_too_deep_is_kept_with_the_reason():
    text = "`${" * 5000 + "}`" * 5000
    assert entry(text) == {"error": "line 1: nested too deeply"}


@pytest.mark.parametrize(
    "text",
    [
        "//\n" * 20_000 + "let a = 1;\n",
        "let a = " + "b\n< " * 16_000 + "c;\n",
        "let a = " + ("<a>{[" + "<b>\nx{c(1)}</b>,\n" * 120) * 150,
        "/* " * 80_000,
        "a\n/[" * 10 + "/[" * 30_000,
    ],
    ids=[
        "a long comment",
        "comparisons",
        "elements in one never closed",
        "a comment never closed",
        "patterns never closed",
    ],
)
def test_a_strange_file_is_read_or_refused_at_once(text):
    # The processor's time, enough of it for a slow machine.  Each text is so long that a fast one
    # needs well over that without the guard.
    start = time.process_time()
    entry(text, "app.jsx")
    assert time.process_time() - start < 5


def test_a_chain_of_many_names_is_cut():
    """No question asks about a longer name, and those of a chain of thousands take gigabytes."""
    used = entry("a" + "\n.b" * 100 + ";\n")["uses"]
    assert max(name.count(".") for name in used) == 16


def test_elements_that_never_close_are_each_tried_once():
    # Each in another would double the time, until the reader gave up and gave another reason.
    text = "let a = " + "<b>{" * 18
    assert entry(text, "app.jsx") == {"error": "line 1: { is never closed"}


def test_a_function_that_gives_back_a_function_is_one():
    text = (
        "export const watch = (run: () => void): (() => void) => {\n  return run\n}\n"
        "const read = (a: string): ((b: string) => string) => (b) => a + b\n"
        "export const later: (a?: string) => void = make(1)\n"
    )
    assert defines(text, "app.ts") == [
        "function watch",
        "function read",
        "constant later",
    ]


def test_a_type_does_not_go_on_with_the_name_on_the_next_line():
    text = "interface Page {\n  mixins?: Mixin[]\n  extends?: Page\n  kind?: 'a' | undefined\n"
    text += "  is?: string\n  last: 1\n}\n"
    assert names(text, "app.ts") == [
        *("Page", "Page.mixins", "Page.extends", "Page.kind", "Page.is", "Page.last"),
    ]


def test_a_value_taken_for_a_type_ends_where_the_type_does():
    text = (
        "class Page {\n"
        "  on = this.bus as Bus<\n    Events,\n    typeof behaviour\n  >['on'];\n"
        "  as = 1\n"
        "  drag = (at: Point) => at.x * this.zoom.value >\n    THRESHOLD;\n"
        "  rows = new Map<string, Row>\n"
        "  last() {}\n"
        "}\n"
    )
    assert defines(text, "app.ts") == [
        "class Page",
        "field Page.on",
        "field Page.as",
        "method Page.drag",
        "field Page.rows",
        "method Page.last",
    ]


def test_a_type_ends_inside_the_brackets_that_hold_it():
    # Read as "<2, C = 3 } let a = b>", the comparison would take the enum's last case with it.
    text = "enum Step { First = 1 < 2, Last = 3 }\nlet a = b > (c)\n"
    assert names(text, "app.ts") == ["Step", "Step.First", "Step.Last"]


# What nobody wrote as it is


@pytest.mark.parametrize(
    "head",
    [
        "// Code generated by protoc. DO NOT EDIT.",
        "/* eslint-disable */\n/**\n * This file was automatically generated by a tool.\n */",
        "// @generated by a tool",
        "// Generated by scripts/titles.py -- do not edit.",
    ],
)
def test_a_generated_file_is_left_out(head):
    assert entry(f"{head}\nexport const a = 1;\n") == {"left out": "generated"}


def test_a_file_that_speaks_of_generating_is_not_left_out():
    text = "// Tokens are generated when a person signs in; do not log them.\nfunction a() {}\n"
    assert names(text) == ["a"]
    assert names("function a() {}\n// @generated below\n") == ["a"]


def test_a_minified_file_is_left_out():
    dense = "function a(b){return b+1}" * 100
    assert entry(dense) == {"left out": "minified"}
    assert entry("function a() {}\n", "lib/shop.min.js") == {"left out": "minified"}
    # One long line of data is not a minified file.
    assert names(f"export const DATA = '{'x' * 9000}';\nfunction a() {{}}\n") == ["DATA", "a"]


def test_a_large_minified_file_is_left_out_before_its_tokens_are_read(monkeypatch):
    def read(*_, **__):
        raise AssertionError("its tokens were read")

    monkeypatch.setattr(javascript, "_Tokens", read)
    assert entry("function a(b){return b+1}" * 8000) == {"left out": "minified"}


def test_a_large_file_that_somebody_wrote_is_read():
    picture = f"export const PICTURE = '{'x' * 200_000}';\n"
    assert names(picture + "function a() {}\n") == ["PICTURE", "a"]
    many = [f"b{number}" for number in range(5000)]
    assert names("".join(f"function {name}() {{ return 1; }}\n" for name in many)) == many


@pytest.mark.parametrize(
    ("path", "held"),
    [
        ("src/app.ts", True),
        ("src/page.tsx", True),
        ("build/pack.cjs", True),
        ("node_modules/shop/index.js", False),
        ("web/dist/app.js", False),
        ("tsconfig.json", True),
        ("web/jsconfig.json", True),
        ("web/package.json", True),
        ("package-lock.json", False),
        ("app.py", False),
    ],
)
def test_the_files_the_atlas_holds(path, held):
    assert javascript.indexed(path) is held


# Imports and exports


def test_every_form_of_import_says_what_it_takes():
    text = (
        "import './side.js';\n"
        "import Ledger, { refund, total as sum } from './money';\n"
        "import * as core from './core';\n"
        "import type { Order } from './types';\n"
        "import { type Row, type } from './rows';\n"
        "import rates from './rates.json' with { type: 'json' };\n"
    )
    assert entry(text, "app.ts")["imports"] == [
        ["./side.js", [], 1, None],
        [
            "./money",
            [["default", "Ledger"], ["refund", "refund"], ["total", "sum"]],
            2,
            None,
        ],
        ["./core", [], 3, "core"],
        ["./types", [["Order", "Order"]], 4, None],
        ["./rows", [["Row", "Row"], ["type", "type"]], 5, None],
        ["./rates.json", [["default", "rates"]], 6, None],
    ]


def test_require_says_what_it_takes_when_it_is_said_on_the_spot():
    text = (
        "const { refund, total: sum } = require('./money');\n"
        "const core = require('./core');\n"
        "const one = require('./core').first;\n"
        "const made = require('./core').make(1);\n"
        "require('./side');\n"
        "const other = require(name);\n"
    )
    assert entry(text)["imports"] == [
        ["./money", [["refund", "refund"], ["total", "sum"]], 1, None],
        ["./core", [["module.exports", "core"]], 2, "core"],
        ["./core", [["first", "one"]], 3, None],
        ["./core", [["make", None]], 4, None],
        ["./side", [], 5, None],
    ]


def test_an_import_made_later_is_read_when_its_path_is_plain_text():
    text = (
        "const { refund } = await import('./money');\n"
        "const core = await import(`./core`);\n"
        "import('./a').then(({ b, c: d }) => b);\n"
        "import('./e').then((f) => f.g);\n"
        "const Page = lazy(() => import('./Page'));\n"
        "const h = (await import('./i')).j;\n"
        "import(`./${name}`);\n"
        "thing.import('./not');\n"
    )
    assert entry(text)["imports"] == [
        ["./money", [["refund", "refund"]], 1, None],
        ["./core", [], 2, "core"],
        ["./a", [["b", "b"], ["c", "d"]], 3, None],
        ["./e", [], 4, "f"],
        ["./Page", [["default", None]], 5, None],
        ["./i", [["j", "h"]], 6, None],
    ]


def test_exports_say_what_the_file_gives_and_from_where():
    text = (
        "export function refund() {}\n"
        "const a = 1;\n"
        "export { a as first };\n"
        "export { default as Button, menu } from './ui';\n"
        "export * from './all';\n"
        "export * as shapes from './shapes';\n"
        "export default refund;\n"
    )
    assert entry(text)["exports"] == [
        ["refund", "refund", None],
        ["first", "a", None],
        ["Button", "default", "./ui"],
        ["menu", "menu", "./ui"],
        ["*", "*", "./all"],
        ["shapes", "*", "./shapes"],
        ["default", "refund", None],
    ]


def test_a_component_handed_to_a_function_is_still_the_default_export():
    assert entry("const Button = () => {};\nexport default memo(Button);\n")["exports"] == [
        ["default", "Button", None]
    ]
    assert entry("export default connect(a, b)(Thing);\n")["exports"] == [
        ["default", "Thing", None]
    ]
    assert entry("export default start(a, b);\n")["exports"] == []
    # What createStore gives back is a store, and no other name of the reducer.
    assert entry("export default createStore(reducer);\n")["exports"] == []


def test_common_js_exports_say_what_the_file_gives():
    assert entry("class Ledger {}\nmodule.exports = Ledger;\n")["exports"] == [
        ["module.exports", "Ledger", None]
    ]
    assert entry("module.exports = { a, b: c };\n")["exports"] == [
        ["a", "a", None],
        ["b", "c", None],
    ]
    assert entry("module.exports = require('./lib');\nexports.money = require('./money');\n")[
        "exports"
    ] == [
        ["module.exports", "module.exports", "./lib"],
        ["*", "*", "./lib"],
        ["money", "module.exports", "./money"],
    ]


def test_a_literal_that_is_exported_is_a_constant():
    text = (
        "module.exports = { on: true, off: null };\nexports.none = null;\nexports.no = undefined;\n"
    )
    assert defines(text) == ["constant on", "constant off", "constant none"]
    assert [name for name, _, _ in entry(text)["exports"]] == ["on", "off", "none"]


# The names used, and the tests


def test_the_names_used_leave_out_where_they_are_declared():
    text = (
        "import { ref } from './store';\n"
        "function refund(order) { return ledger.balance(order).rate; }\n"
        "const later = { refund: 1, total, pay() {} };\n"
        "export { refund };\n"
    )
    uses = entry(text)["uses"]
    assert "refund" not in uses
    assert "ref" not in uses
    assert "pay" not in uses
    assert {"ledger", "ledger.balance", ".balance", ".rate", "order", "total", ".refund"} <= set(
        uses
    )


def test_tests_are_counted_by_their_calls():
    text = (
        "describe('money', () => {\n"
        "  it('adds', () => {});\n"
        "  test.only('pays', () => {});\n"
        "  it.each([1, 2])('takes %s', () => {});\n"
        "  test.each`a${1}`('reads', () => {});\n"
        "  it.each<[string, number]>([['a', 1]])('types %s', () => {});\n"
        "  test('stands before a block', () => {})\n"
        "  { run(); }\n"
        "  /x/.test('no');\n"
        "  const no = { test(a) { return a; } };\n"
        "  test.describe('no', () => {});\n"
        "});\n"
    )
    assert entry(text, "money.test.ts")["tests"] == 6


@pytest.mark.parametrize(
    ("path", "test"),
    [
        ("src/money.test.ts", True),
        ("src/money.spec.jsx", True),
        ("src/money-test.js", True),
        ("src/__tests__/money.js", True),
        ("test/helpers.mjs", True),
        ("src/money.js", False),
        ("src/contest.js", False),
        ("src/latest/money.js", False),
    ],
)
def test_test_files_are_known_by_their_name_or_folder(path, test):
    assert javascript.is_test(path) is test
