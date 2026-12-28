"""What is read from one C or C++ file: its definitions, what it includes, the names it uses, and
its tests."""

import pytest

from atlasx import c


def entry(text: str, path: str = "src/shop.cc") -> dict:
    return c.entry(path, text.encode("utf-8"))


def defined(text: str, path: str = "src/shop.cc") -> list[str]:
    found = entry(text, path)
    assert "error" not in found, found
    return [f"{kind} {name}" for name, kind, _ in found["defines"]]


def used(body: str, path: str = "src/shop.cc") -> set[str]:
    """What a function with [body] uses, but for what follows a dot alone."""
    found = entry(f"void f() {{\n{body}\n}}\n", path)
    assert "error" not in found, found
    return {name for name in found["uses"] if not name.startswith(".")}


# Definitions


def test_each_kind_of_declaration_of_c_is_a_definition():
    text = """\
#ifndef SHOP_H
#define SHOP_H
#define LIMIT 30
#define MAX(a, b) \\
    ((a) > (b) ? (a) : (b))
struct ledger;
struct ledger {
    int rows, *cells[2];
    unsigned open : 1, : 3, paid : 2;
    unsigned : 0;
    struct page { int number; } first;
    union { int whole; char parts[4]; };
    int (*post)(struct ledger *held, int amount);
    int (*tables[2])(void);
    enum { NEAR, FAR } where;
    char *note CHECKED(NOT_NULL);
    int count checked(positive);
    uint8_t PRIVATE(state)[32];
};
typedef struct ledger ledger;
typedef struct till till;
typedef struct { int x; } point;
typedef struct entry { int id; } entry_t, *entry_ptr;
typedef int (*compare_fn)(const void *, const void *);
typedef ULONG (__stdcall *status_fn)(NTSTATUS);
typedef unsigned long big;
enum kind { PLAIN, PAID = MAX(1, 2), LAST, };
union cell { int a; };
extern int shared;
extern const char *names[];
int total = 3, *next, grid[2][3] = {{1, 2, 3}};
static const struct ledger empty = { .rows = 1 };
int post(struct ledger *held);
static inline int twice(int a) { return a * 2; }
struct ledger *find(const char *name) { return 0; }
void (*signal_of(int number))(int) { return 0; }
int (plain)(int a) { return a; }
int (within(int a)) { return a; }
int (later(int a));
EXPORTED(int) shown(void) { return 1; }
static void NAME(made)(void) { }
int old(a, b) int a; char *b; { return a; }
main() { return 0; }
#endif
"""
    assert defined(text, "src/shop.h") == [
        "macro LIMIT",
        "macro MAX",
        "struct ledger",
        "field ledger.rows",
        "field ledger.cells",
        "field ledger.open",
        "field ledger.paid",
        "struct page",
        "field page.number",
        "field ledger.first",
        "field ledger.whole",
        "field ledger.parts",
        "field ledger.post",
        "field ledger.tables",
        "constant NEAR",
        "constant FAR",
        "field ledger.where",
        "field ledger.note",
        "field ledger.count",
        "struct point",
        "field point.x",
        "struct entry",
        "field entry.id",
        "type entry_t",
        "type entry_ptr",
        "type compare_fn",
        "type status_fn",
        "type big",
        "enum kind",
        "constant PLAIN",
        "constant PAID",
        "constant LAST",
        "union cell",
        "field cell.a",
        "variable total",
        "variable next",
        "variable grid",
        "variable empty",
        "function twice",
        "function find",
        "function signal_of",
        "function plain",
        "function within",
        "function shown",
        "function old",
        "function main",
    ]
    found = entry(text, "src/shop.h")
    assert found["defines"][0] == ["LIMIT", "macro", 3]
    assert found["closed"] == ["empty", "twice"]
    assert found["declared"] == ["later", "names", "post", "shared", "till"]


def test_a_long_row_of_calls_is_read_once():
    # Each of them may be an old function, whose types stand before the next "{".
    assert defined("f(a) int a;" * 3000, "a.c") == ["variable a"]


def test_a_long_row_of_macros_is_read_once(monkeypatch):
    seen = []
    after = c._File._after_a_mark
    monkeypatch.setattr(
        c._File, "_after_a_mark", lambda self, *at: seen.append(at) or after(self, *at)
    )
    # Each of them may stand after the name, and only the last one tells.
    assert defined("int count" + " NULL" * 3000 + " other;", "a.c") == ["variable other"]
    assert len(seen) == len(set(seen))


def test_a_long_row_of_names_in_a_function_is_read_once(monkeypatch):
    seen = []
    note = c._File._local
    monkeypatch.setattr(c._File, "_local", lambda self, *at: seen.append(at) or note(self, *at))
    # Each of them may be declared by the one before it, and the last two are for sure.
    assert used("LEDGER " * 300 + "page, *back; page = back;", "a.c") == {"LEDGER"}
    assert len(seen) < 400


def test_each_kind_of_declaration_of_c_plus_plus_is_a_definition():
    text = """\
namespace shop::money {
inline namespace v1 { int inner; }
class Till;
class EXPORTED Drawer;
template <typename T, int N = 3>
class EXPORTED Ledger final : public base::Kept<T, N>, private Other {
  Q_OBJECT
 public:
  using value = T;
  typedef T* pointer;
  explicit Ledger(int a) : rows_(a), cells_{1, 2} { }
  ~Ledger() override;
  INLINE ~Ledger() { }
  INLINE Ledger(char b) { }
  Ledger(const Ledger&) = delete;
  virtual int post(const T& held, int amount = 3) const = 0;
  static Ledger* make() { return nullptr; }
  template <typename U> auto each(U&& call) -> decltype(call(1)) { return call(1); }
  bool operator==(const Ledger& other) const { return true; }
  explicit operator bool() const { return true; }
  [[nodiscard]] bool empty() const noexcept(true) ABSL_LOCKS(mu_) { return true; }
  friend void peek(Ledger&);
  enum class Kind : int { plain, paid };
  enum { NEAR };
  struct Row { int cell = 1; };
 protected slots:
  void tick();
 private:
  std::map<std::string, std::vector<int>> rows_;
  int cells_[2], last_{3};
  static constexpr int kLimit = 3;
  bool override = true;
  int* held_ GUARDED_BY(mu_) = nullptr;
};
template <> struct hash<Ledger> { int size; };
template <typename T> constexpr bool is_page = false;
template <> constexpr bool is_page<Row> = one_of<Row, Cell, Page>;
template <typename T> concept Paid = requires(T t) { t.paid(); };
template <typename T> requires Paid<T> void settle(T t) { }
template <typename T> void Ledger<T>::tick() { }
template <typename T> Ledger<T>::~Ledger() { }
Drawer::~Drawer() { }
struct Ledger<T>::Row::Cell { int width; };
int money::Ledger<int>::count = 0;
timeval Till::now() const try { return {}; } catch (const Error& e) { throw; }
void free_one(int, char* name) { }
bool shop::money::ready() { return true; }
Page front(1, "a"), back{2};
Status declared(int number);
static_assert(sizeof(int) == 4, "small");
using std::string;
using namespace other;
namespace fs = std::filesystem;
extern "C" { int from_c(void) { return 0; } }
extern "C" const Table table;
auto made() RETURNS(make(1))
auto later() -> int { return 1; }
struct page seen{1, 2};
FUZZ_TEST(Ledger, Posts).WithSeeds({1});
}
"""
    assert defined(text) == [
        "variable inner",
        "class Ledger",
        "type Ledger.value",
        "type Ledger.pointer",
        "method Ledger.post",
        "method Ledger.make",
        "method Ledger.each",
        "method Ledger.empty",
        "enum Ledger.Kind",
        "constant Ledger.Kind.plain",
        "constant Ledger.Kind.paid",
        "constant Ledger.NEAR",
        "struct Ledger.Row",
        "field Ledger.Row.cell",
        "method Ledger.tick",
        "field Ledger.rows_",
        "field Ledger.cells_",
        "field Ledger.last_",
        "field Ledger.kLimit",
        "field Ledger.override",
        "field Ledger.held_",
        "variable is_page",
        "type Paid",
        "function settle",
        "struct Ledger.Row.Cell",
        "field Ledger.Row.Cell.width",
        "method Till.now",
        "function free_one",
        "function ready",
        "variable front",
        "variable back",
        "function from_c",
        "function made",
        "function later",
        "variable seen",
    ]
    found = entry(text)
    assert found["supers"] == {"Ledger": ["Kept", "Other"]}
    assert found["declared"] == ["Drawer", "Till", "declared", "table"]
    assert found["spaces"]["inner"] == found["spaces"]["Ledger"] == "shop::money"
    assert found["opens"] == ["other", "shop", "shop::money"]
    assert found["within"] == ["Ledger", "Till"]


def test_a_word_of_c_plus_plus_is_a_name_in_c():
    text = "struct a { int class, new; int namespace; };\nint template(int this) { return this; }\n"
    names = ["struct a", "field a.class", "field a.new", "field a.namespace", "function template"]
    assert defined(text, "a.c") == names
    assert defined(text, "a.h") == names


@pytest.mark.parametrize(
    "sign",
    [
        "namespace a {}",
        "namespace a::inline b { }",
        "namespace { }",
        "template <typename T> void f();",
        "class A { };",
        "struct A { private: int b; };",
        "bool operator+(A a);",
        "int a = b::c;",
    ],
)
def test_a_header_is_c_plus_plus_when_it_holds_what_only_that_has(sign):
    # In C a struct within another stands beside it.
    text = f"{sign}\nstruct Page {{ struct Row {{ int cell; }}; }};\n"
    assert "struct Page.Row" in defined(text, "a.h")
    assert "struct Row" in defined("struct Page { struct Row { int cell; }; };\n", "a.h")


# The preprocessor


def test_every_part_that_a_condition_may_leave_out_is_read():
    text = """\
#if A
int first;
#elif defined(B)
int second;
#else
int third;
# define LAST 1
#endif
#if 0
int never don't;
#define NEVER 1
#include "never.h"
#else
int always;
#endif
#if 1
int one;
#else
int other;
#endif
#if 1
#elif B
int more;
#endif
"""
    assert defined(text) == [
        "variable first",
        "variable second",
        "variable third",
        "macro LAST",
        "variable always",
        "variable one",
    ]
    assert entry(text)["imports"] == []


def test_a_part_whose_brackets_do_not_pair_is_left_for_one_whose_do():
    text = """\
#ifdef __cplusplus
extern "C" {
#endif
int first(void) {
#ifdef A
  if (a) {
#else
  if (b) {
#endif
  }
#ifdef B
  if ((c) {
#else
  c();
#endif
}
int second;
#ifdef __cplusplus
}
#endif
"""
    assert defined(text, "a.c") == ["function first", "variable second"]
    assert {"a", "c"} <= set(entry(text, "a.c")["uses"])


def test_parts_that_need_each_other_are_taken_together():
    text = """\
#ifdef A
int first(void) {
#else
int first(int a) {
#endif
#ifndef A
  if (a) {
#else
  if (b) {
#endif
  }
}
namespace shop {
#ifdef DEBUG
int second;
#else
int third;
}
#endif
"""
    assert defined(text) == ["function first", "variable third"]
    # What was taken for first is taken again.
    assert entry(text)["uses"] == ["A", "DEBUG", "b"]


def test_a_part_that_is_no_code_is_left_out():
    text = """\
#if SIZE != 8
  Sorry, this code only copes with 8 x 8. /* deliberate */
#endif
int first;
#ifndef B
#error "say B, or" \\
  "do not"
     "--with-b"
#endif
"""
    assert defined(text, "a.c") == ["variable first"]
    several = "".join(f"#if A{n}\n  Sorry, {n}.\n#endif\n" for n in range(4))
    assert entry(several, "a.c")["error"] == "line 11: ',' is not read in a declaration"
    long = "#if A\n  Sorry, this.\n" + "\n" * 12 + "#endif\n"
    assert entry(long, "a.c")["error"].startswith("line 2:")


def test_what_is_included_is_read():
    text = """\
#include "money/ledger.h" // the ledger
# include <stdio.h>
#include MADE_OF(NAME)
/* #include "a.h" */
const char *a = "\\
#include \\"b.h\\"";
#import "c.h"
"""
    assert entry(text)["imports"] == [
        ["money/ledger.h", True, 1],
        ["stdio.h", False, 2],
        ["c.h", True, 7],
    ]


def test_the_lines_for_the_preprocessor_use_names():
    text = """\
#if defined(HAS_ROWS) && LIMIT(2) > 0x1F
#define TWICE(a, ...) (post(a) + row->cell + 'x' /* why */ + "text" + sizeof(__VA_ARGS__))
#endif
"""
    assert entry(text)["uses"] == [".cell", "HAS_ROWS", "LIMIT", "post", "row"]


def test_the_name_by_which_a_header_is_read_once_is_no_definition():
    text = "// The ledger.\n#ifndef A_H\n#define A_H\n#ifndef B\n#define B\n#endif\n#endif\n"
    assert defined(text, "a.h") == ["macro B"]
    assert defined(text, "a.c") == ["macro A_H", "macro B"]
    assert defined("#ifndef A\n#define A 1\n#endif\n", "a.h") == ["macro A"]
    assert defined("#include <b.h>\n#ifndef A\n#define A\n#endif\n", "a.h") == ["macro A"]


def test_comments_and_texts_hold_no_code():
    text = """\
int a; // int b; \\
int c;
/* int d; " */ int e = '"'; char *f = "/* \\" // " ; int g = 1'000 + '/*';
const char* h = R"x(int i; )" { )x"; auto j = u8R"(})"; int k \\
  = 0x1p-3 + .5e+3;
"""
    assert defined(text) == [f"variable {name}" for name in "aefghjk"]


# Uses


@pytest.mark.parametrize(
    ("body", "names"),
    [
        ("Page x = y; x();", {"Page", "y"}),
        ("int x = 1, *z, w[2]; x(z, w);", set()),
        ("const Page *x = y; x();", {"Page", "y"}),
        ("Page &x = y; x();", {"Page", "y"}),
        ("std::vector<Page> x; x();", {"std", "std.vector", "Page"}),
        ("auto x = y; x();", {"y"}),
        ("auto& [x, z] = y; x(z);", {"y"}),
        ("decltype(y) x; x();", {"y"}),
        ("struct page x; x();", {"page"}),
        ("struct page page; page();", {"page"}),
        ("struct page { int a; } x; struct page y;", set()),
        ("enum kind { NEAR, FAR = LIMIT } x; NEAR; FAR;", {"LIMIT"}),
        ("using Row = Page; Row a;", {"Page"}),
        ("for (Page *x = y; x; x++) { }", {"Page", "y"}),
        ("for (const auto& x : y) { x(); }", {"y"}),
        ("if (x & LAST) { }", {"x", "LAST"}),
        ("a(x * SIZE); b = x * SIZE;", {"a", "b", "x", "SIZE"}),
        ("if (a < b && c > d) e();", {"a", "b", "c", "d", "e"}),
        ("run([](Page x, int z) { return x(z); });", {"run", "Page"}),
        ("try { } catch (const Error& e) { e(); }", {"Error"}),
        ("Page x(1); Page z{2}; x(z);", {"Page"}),
        ("return x;", {"x"}),
        ("again: x(); goto again;", {"x"}),
        ("switch (a) { case NEAR: x(); default: y(); }", {"a", "NEAR", "x", "y"}),
        ("x.y->z();", {"x"}),
        ("Page::of<Row>::make();", {"Page", "Page.of", "Row", "of.make"}),
        ("::post();", {"post"}),
        ("a ? b : c;", {"a", "b", "c"}),
        ("Page{.rows = LIMIT};", {"Page", "LIMIT"}),
        ("{ int x; } x();", {"x"}),
    ],
)
def test_a_use_is_a_name_that_is_not_the_function_s_own(body, names):
    assert used(body) == names


def test_a_sign_of_c_plus_plus_declares_nothing_in_c():
    assert used("row & last; last();", "a.c") == {"row", "last"}
    assert used("Row & last; last();") == {"Row"}


def test_what_a_declaration_takes_is_its_own():
    text = """\
template <typename Row, int N> struct Ledger : Builder<Row> {
  Row row;
  int post(Page page, const Kept&, void (*call)(int cell), int cells[N]) {
    page(call, cells); row = again; return N;
  }
  int again;
};
Row made;
int run(void *held UNUSED, int LIMIT, struct tm *tm, Page) { held(LIMIT, tm); }
Till::Till(int first) : first_(first) { first(); reset(); }
"""
    uses = {name for name in entry(text)["uses"] if name[0] != "."}
    assert uses == {"Builder", "Kept", "Page", "Row", "Till", "UNUSED", "first_", "reset", "tm"}


def test_the_fields_of_a_struct_of_c_hide_nothing():
    assert entry("struct a { remote remote; };\n", "a.c")["uses"] == ["remote"]


@pytest.mark.parametrize(
    ("path", "text", "count"),
    [
        ("test/a.cc", "TEST(A, B) { }\nTEST_F(A, C) { }\nTYPED_TEST(A, D) { }\n", 3),
        ("test/a.cc", 'TEST_CASE("a") { }\nSCENARIO("b", "[c]") { }\n', 2),
        ("src/a.cc", "TEST(A, B) { }\n", 0),
        ("test/a.cc", "BENCHMARK(A) { }\nTEST(A, B);\n", 0),
        (
            "test/a.c",
            "static void test_adds(void) { }\nint test_later(void);\nint help(void) { }",
            1,
        ),
        ("test/a.c", "void adds_test(void) { }\n", 1),
    ],
)
def test_tests_are_counted_by_the_macro_or_the_name(path, text, count):
    assert c.test_count(entry(text, path)) == count


@pytest.mark.parametrize(
    ("path", "yes"),
    [
        ("test/a.c", True),
        ("src/tests/a.h", True),
        ("t/helper/a.c", True),
        ("unittest/a.cc", True),
        ("src/ledger_test.cc", True),
        ("src/ledger_unittest.cc", True),
        ("src/ledger-test.cc", True),
        ("src/LedgerTest.cpp", True),
        ("src/test_ledger.c", True),
        ("src/test-ledger.c", True),
        ("src/latest.c", False),
        ("src/testing.c", False),
        ("src/ledger_test.h", False),
    ],
)
def test_a_test_is_known_by_its_folder_or_its_name(path, yes):
    assert c.is_test(path) is yes


def test_code_that_nobody_wrote_here_is_left_out():
    text = "// Generated by the protocol buffer compiler.  DO NOT EDIT!\n#include <a.h>\nint a;\n"
    assert entry(text) == {"left out": "generated"}
    assert c.definitions("a.cc", text.encode()) == {}
    assert entry("#import <A/A.h>\n@interface Page : NSObject\n@end\n", "a.h") == {
        "left out": "Objective-C"
    }


def test_an_old_file_may_hold_what_is_not_utf_8_in_its_comments():
    source = "/* par Andr\u00e9 */ int first;\n".encode("latin-1")
    assert c.entry("a.c", source)["defines"] == [["first", "variable", 1]]


@pytest.mark.parametrize(
    "text",
    [
        "int a() {",
        "int a() }",
        "struct a { int b; }",
        "int",
        "int a",
        "int = 3;",
        "enum a { 3 };",
        "do { } while (0);",
        "namespace a",
        "namespace a b { }",
        "template <class T class A { };",
        "int operator;",
        "A::A() : b { }",
        "/* int a;",
        'const char* a = R"x(b)";',
        "#endif\n",
        "#else\n",
        'int a = "b;',
        "int a, ; 3",
        "#if A\nint a() {\n#endif\n}\n}\n",
    ],
)
def test_what_is_not_read_is_refused_with_its_line(text):
    assert entry(text)["error"].startswith("line ")
    assert c.definitions("a.cc", text.encode()) is None
    assert c.bindings("a.cc", text.encode()) is None


@pytest.mark.parametrize(
    ("macro", "found"),
    [
        ("#define ROW(name, at) name = (at)", True),
        ("#define ROW( name, at ) name OLD(at) \\\n  = (at)", True),
        ("#define ROW(name) name", True),
        # What such a macro makes has another name.
        ("#define ROW(name, at) ROW_##name = (at)", False),
        ("#define ROW(name, at) name##_ROW = (at)", False),
        ("#define ROW(name, at) name ## _ROW = (at)", False),
        ("#define ROW(name, at) names = (at)", False),
        ("#define ROW(at, name) name = (at)", False),
        ("#define ROW NOTHING", False),
        ("", False),
    ],
)
def test_a_constant_that_a_macro_writes_as_it_is_given(macro, found):
    text = f"{macro}\nenum kind {{ PLAIN, ROW(PAID, 2), LAST }};\n"
    names = [name for name, kind, _ in c.read("a.h", text.encode()).defines if kind == "constant"]
    assert names == (["PLAIN", "PAID", "LAST"] if found else ["PLAIN", "LAST"])


def test_a_macro_in_an_enum_that_is_given_no_name():
    text = "#define ROW(name) name\nenum kind { ROW(), ROW(1), LAST };\n"
    assert [name for name, *_ in c.read("a.h", text.encode()).defines] == ["kind", "LAST", "ROW"]
