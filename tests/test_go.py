"""What is read from one Go file: its definitions, imports, the names it uses, and its tests."""

import pytest

from atlasx import go


def entry(text: str, path: str = "shop/shop.go") -> dict:
    return go.entry(path, text.encode("utf-8"))


def defined(text: str) -> list[str]:
    return [f"{kind} {name}" for name, kind, _ in entry(text)["defines"]]


def used(body: str) -> set[str]:
    """What a function with [body] uses, but for what follows a dot alone."""
    found = entry(f"package shop\nfunc f() {{\n{body}\n}}\n")
    return {name for name in found["uses"] if not name.startswith(".")}


def test_each_kind_of_declaration_is_a_definition():
    text = """\
//go:build linux
package shop
type Ledger[K comparable, V any] struct {
	Balance, kept int `json:"balance"`
	*Other
	money.Coins `json:"coins"`
	Kept[int]
	rows [3]int
	nested struct { Inner int }
	then func(x int) (y Page)
}
type Size [limit * 2]int
type List [limit]int
type Grid [limit * 2]struct{ A int }
type Spot[T *int,] struct{}
type Total = map[string]int
type Reads interface { Read(p []byte) (n int, err error); Other; ~int | Page }
type ( First struct{}; Second struct { A int } )
const Limit = 30
const (
	One = iota
	Two
	_
)
var first, second = 1, func() int { return 1 }
var (
	third chan
		int
	fourth = []int{
		1,
	}
)
func (l *Ledger[K, V]) Post(ctx Context, n ...int) (out *Page, err error) { return }
func (Ledger[K, V]) Shown() {}
func (l *(Ledger)) Kept2() {}
func (hidden Page,) Turned() {}
func Refund(x int) struct{ y int } { return 1 }
func Map[S ~[]E, E any](s S) S
func outside(x int) int
func init() {}
func _() {}
"""
    assert defined(text) == [
        "struct Ledger",
        "field Ledger.Balance",
        "field Ledger.kept",
        "field Ledger.Other",
        "field Ledger.Coins",
        "field Ledger.Kept",
        "field Ledger.rows",
        "field Ledger.nested",
        "field Ledger.then",
        "type Size",
        "type List",
        "type Grid",
        "struct Spot",
        "type Total",
        "interface Reads",
        "method Reads.Read",
        "struct First",
        "struct Second",
        "field Second.A",
        "constant Limit",
        "constant One",
        "constant Two",
        "variable first",
        "variable second",
        "variable third",
        "variable fourth",
        "method Ledger.Post",
        "method Ledger.Shown",
        "method Ledger.Kept2",
        "method Page.Turned",
        "function Refund",
        "function Map",
        "function outside",
    ]
    assert entry(text)["defines"][1] == ["Ledger.Balance", "field", 4]


def test_imports_are_read_with_the_name_they_are_given():
    text = 'package shop\nimport "fmt"\nimport (\n\tm "a.b/money"; . "a.b/all"\n\t_ "c"\n)\n'
    assert entry(text)["imports"] == [
        ["fmt", "", 2],
        ["a.b/money", "m", 4],
        ["a.b/all", ".", 4],
        ["c", "_", 5],
    ]
    assert entry(text)["package"] == "shop"


@pytest.mark.parametrize(
    ("body", "names"),
    [
        ("x := y\nx()", {"y"}),
        ("x := x\nx()", {"x"}),
        ("x, z := y, 1\nx(z)", {"y"}),
        ("x = y", {"x", "y"}),
        ("if v, ok := x[k]; ok { v() } else if w := v; w > 1 { v(w) } else { w() }\nv()", None),
        ("for i, e := range list { i(e) }\ni()", {"list", "i"}),
        ("for _, i := range []Page{a, {b}} { i() }\ni()", {"Page", "a", "b", "i"}),
        ("for _, i := range []*web.Page{} { i() }", {"web", "web.Page"}),
        ("for _, i := range []struct{ a int }{} { i() }", {"int"}),
        ("if v := func() int { return w }(); v > 1 { v() }", {"int", "w"}),
        ("if v := struct{ a int }{w}; v.a > 1 { v() }", {"int", "w"}),
        ("x := func() int { return w }\nx()", {"int", "w"}),
        ("x := 1; if y { x() }\nx()", {"y"}),
        ("for i := 0; i < n; i++ { i() }", {"n"}),
        ("switch s := y.(type) {\ncase *Foo:\n\ts()\n}", {"y", "Foo"}),
        ("select {\ncase m := <-ch:\n\tm()\ncase n := <-ch:\n\tn(o)\n}", {"ch", "o"}),
        ("select {\ncase m := <-ch:\ncase n := <-ch:\n\tm()\n}", {"ch", "m"}),
        ("var a, b Kept = c, a\na(b)", {"Kept", "c", "a"}),
        ("var (\n\ta = 1\n\tb = a\n)\nb()", set()),
        ("const a = Limit\na()", {"Limit"}),
        ("type row struct { cell Page }\nvar r row\nr()", {"Page"}),
        ("func(a, b int, c ...string) { a(b, c, d) }(e)", {"int", "string", "d", "e"}),
        ("func(int, Page) {}", {"int", "Page"}),
        ("func() (out Page, err error) { return out, err }", {"Page", "error"}),
        ("outer:\n\tfor {\n\t\tbreak outer\n\t\tcontinue outer\n\t\tgoto outer\n\t}", set()),
        ("money.Post(l.balance)", {"money", "money.Post", "l", "l.balance"}),
        ("a.b.c()", {"a", "a.b"}),
        (
            'rows := []struct { name, want string; in int }{{name: "x", want: w}}',
            {"string", "int", "w"},
        ),
        ("x[a:b]", {"x", "a", "b"}),
        ("switch {\ncase One,\n\tTwo:\n}", {"One", "Two"}),
        ("defer func() { recover() }()", {"recover"}),
        ("var r interface { Read(p []byte) (n int) }\nr()", {"byte", "int"}),
        ("x := 'a' + `raw \\` + \"a\\\"b\" + 0x1p-2 + 1e+9 + .5 + 'é' + '\\''\nx()", set()),
    ],
)
def test_a_use_is_a_name_that_is_not_the_function_s_own(body, names):
    if names is None:
        names = {"x", "k", "v"}
    assert used(body) == names


def test_what_a_method_of_an_interface_takes_is_its_own():
    text = "package shop\ntype R interface { Read(p []byte) (n Size, err error) }\n"
    assert entry(text)["uses"] == ["Size", "byte", "error"]


@pytest.mark.parametrize(
    ("value", "names", "keys"),
    [
        ("Page{Title: t}", {"Page", "t"}, [["Page", "Title"]]),
        ("&web.Page{Title: t}", {"web", "web.Page", "t"}, [["web.Page", "Title"]]),
        ("List[int]{Title: t}", {"List", "int", "t"}, [["List", "Title"]]),
        ("map[string]int{Key: t}", {"string", "int", "Key", "t"}, []),
        ("[...]Page{First: t}", {"Page", "First", "t"}, []),
        ("[]Page{{Title: t}}", {"Page", "t"}, [["Page", "Title"]]),
        ("[]*Page{a, {Title: t}}", {"Page", "a", "t"}, [["Page", "Title"]]),
        ("map[Kind]map[Kind]int{A: {B: t}}", {"Kind", "int", "A", "B", "t"}, []),
        ('map[string]web.Page{"a": {Title: t}}', {"string", "web", "web.Page", "t"}, None),
        ("map[string]struct{ n int }{Key: {n: t}}", {"string", "int", "Key", "t"}, []),
        ("Table{{Title: t}}", {"Table", "t"}, []),
    ],
)
def test_a_name_before_a_colon_is_a_field_or_a_key(value, names, keys):
    text = f"package shop\nfunc f() {{ _ = {value} }}\n"
    keys = [["web.Page", "Title"]] if keys is None else keys
    assert used(f"_ = {value}") == names
    assert entry(text)["keys"] == keys


@pytest.mark.parametrize(
    ("name", "count"),
    [
        ("TestAdds", 1),
        ("Test_adds", 1),
        ("Test", 1),
        ("FuzzAdds", 1),
        ("ExampleAdds", 1),
        ("BenchmarkAdds", 0),
        ("Tests", 0),
        ("Testing", 0),
        ("TestMain", 0),
        ("TestMainMenu", 1),
    ],
)
def test_what_the_go_command_runs_as_a_test_is_counted(name, count):
    text = f"package shop\nfunc {name}(t *testing.T) {{}}\nfunc (s S) TestIt() {{}}\n"
    assert go.test_count(entry(text, "shop/shop_test.go")) == count
    assert go.test_count(entry(text, "shop/shop.go")) == 0
    assert go.is_test("shop/shop_test.go")
    assert not go.is_test("shop/shop.go")


def test_code_that_nobody_wrote_here_is_left_out():
    text = "// Code generated by stringer. DO NOT EDIT.\npackage shop\n"
    assert entry(text) == {"left out": "generated"}
    assert "left out" not in entry("package shop\n// Code generated by stringer. DO NOT EDIT.\n")
    for folder in ("vendor", "a/vendor/b", "testdata"):
        assert not go.indexed(f"{folder}/a.go")
        assert go.definitions(f"{folder}/a.go", b"package a\nfunc F() {}\n") == {}
    assert go.indexed("a/vendor.go")
    assert go.indexed("a/go.mod")
    assert not go.indexed("a/go.sum")


@pytest.mark.parametrize(
    "text",
    [
        "package shop\nfunc f() {",
        "package shop\nfunc f() }",
        "package shop\nx := 1\n",
        "package shop\nfunc\n",
        "package shop\nfunc f {}\n",
        "package shop\nfunc (3) f() {}\n",
        "package shop\nimport fmt\n",
        "package shop\nvar 3 = 1\n",
        "package shop\nfunc f() {} func g() {}\n",
        "package shop\nvar x = `a\n",
        "package shop\n(\n)\n",
        "package shop\nvar x = 'a\n",
    ],
)
def test_what_is_not_read_is_refused_with_its_line(text):
    assert entry(text)["error"].startswith("line ")
    assert go.definitions("a.go", text.encode()) is None
    assert go.bindings("a.go", text.encode()) is None


def test_the_path_of_a_module_is_read_from_its_own_file():
    assert entry("// x\nmodule a.b/shop // y\n\ngo 1.22\n", "go.mod") == {"module": "a.b/shop"}
    assert entry('module "a.b/shop"\n', "go.mod") == {"module": "a.b/shop"}
    assert entry("go 1.22\n", "go.mod") == {}
