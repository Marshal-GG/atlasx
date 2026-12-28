"""The atlas of C and C++ files together: what an include reaches, who depends on a name, which
tests cover it, and which docs name it."""

from pathlib import Path

import pytest

from atlasx import atlas, questions


def write(root: Path, files: dict[str, str]) -> Path:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def known(root: Path) -> questions.Atlas:
    settings = atlas.Settings()
    return questions.Atlas(atlas.refresh(root, settings).index, settings)


def dependents(root: Path, name: str) -> list[tuple[str, str]]:
    found = questions.dependents(known(root), name)
    return [(row["file"], row["what"]) for row in found.rows]


def files(root: Path, name: str) -> list[str]:
    return [name for name, _ in dependents(root, name)]


HEADER = "include/shop/ledger.h"
CODE = "src/ledger.c"
MONEY = {
    HEADER: (
        "#define LIMIT 3\nstruct ledger { int rows; };\nstruct hidden;\n"
        "int post(struct ledger *held);\nextern int total;\n"
    ),
    CODE: (
        '#include "shop/ledger.h"\nint total;\nstatic int own;\nstruct hidden { int a; };\n'
        "int post(struct ledger *held) { return LIMIT; }\n"
    ),
}


@pytest.mark.parametrize(
    "line",
    [
        '#include "shop/ledger.h"',
        "#include <shop/ledger.h>",
        '#include "../include/shop/ledger.h"',
        '#include "ledger.h"',
        "#include <ledger.h>",
    ],
)
def test_an_include_reaches_the_one_file_with_its_path(tmp_path, line):
    write(tmp_path, {**MONEY, "app/a.c": f"\n{line}\n"})
    assert dependents(tmp_path, HEADER)[0] == ("app/a.c", "imports shop/ledger.h")


@pytest.mark.parametrize(
    ("line", "more"),
    [
        ('#include "other/ledger.h"', {}),
        ('#include "ledger.h"', {"other/ledger.h": ""}),
        ("#include <other/ledger.h>", {"deps/kept/other/ledger.h": ""}),
        ("#include <string.h>", {"compat/string.h": ""}),
        ("#include <sys/stat.h>", {"include/sys/stat.h": ""}),
    ],
)
def test_an_include_that_may_be_another_file_reaches_none(tmp_path, line, more):
    write(tmp_path, {**MONEY, **more, "app/a.c": f"{line}\n"})
    assert [edge.target for edge in known(tmp_path).edges if edge.importer == "app/a.c"] == []


def test_a_copy_of_a_library_has_its_own_files(tmp_path):
    write(
        tmp_path,
        {
            "one/include/a.h": "int a;\n",
            "one/src/a.c": '#include "a.h"\n',
            "two/include/a.h": "int a;\n",
            "two/src/a.c": '#include "a.h"\n',
        },
    )
    assert files(tmp_path, "two/include/a.h") == ["two/src/a.c"]


USER = '#include "shop/ledger.h"\n'


@pytest.mark.parametrize(
    ("name", "text", "how"),
    [
        ("LIMIT", "int a = LIMIT;", "imports LIMIT from shop/ledger.h"),
        ("ledger", "struct ledger *a;", "imports ledger from shop/ledger.h"),
        ("post", "int f(void) { return post(0); }", "uses post through an include"),
        ("total", "int f(void) { return total; }", "uses total through an include"),
        ("hidden", "struct hidden *a;", "uses hidden through an include"),
        ("ledger.rows", "int f(struct ledger *a) { return a->rows; }", None),
    ],
)
def test_a_name_leads_over_what_is_included_to_the_file_that_defines_it(tmp_path, name, text, how):
    write(tmp_path, {**MONEY, "app/a.c": USER + text, "app/b.c": text, "app/c.c": USER})
    found = [row for row in dependents(tmp_path, name) if row[0].startswith("app/")]
    assert [file for file, _ in found] == ["app/a.c"]
    assert how is None or found == [("app/a.c", how)]


def test_a_name_leads_over_an_include_of_an_include(tmp_path):
    write(
        tmp_path,
        {**MONEY, "app/all.h": USER, "app/a.c": '#include "all.h"\nint a = LIMIT + post(0);\n'},
    )
    assert ("app/a.c", "uses LIMIT through an include") in dependents(tmp_path, "LIMIT")
    assert files(tmp_path, "post") == ["app/a.c"]
    assert "app/a.c" in files(tmp_path, HEADER)


def test_files_that_include_each_other_reach_the_same(tmp_path):
    write(
        tmp_path,
        {
            "a.h": '#include "b.h"\nint a_of;\n',
            "b.h": '#include "c.h"\n',
            "c.h": '#include "e.h"\nint b = a_of, c_of;\n',
            "e.h": '#include "a.h"\nint e = c_of;\n',
            "d.c": '#include "c.h"\nint d = a_of;\n',
        },
    )
    assert files(tmp_path, "a_of") == ["c.h", "d.c"]
    assert files(tmp_path, "c_of") == ["e.h"]


@pytest.mark.parametrize(
    "text",
    [
        "int f(int post) { return post; }",
        "static int post(void) { return 0; } int a(void) { return post(); }",
        "int f(struct a *b) { return b->post; }",
        "int f(void) { int post = 1; return post; }",
    ],
)
def test_a_name_that_is_not_that_file_s_makes_no_dependent(tmp_path, text):
    write(tmp_path, {**MONEY, "app/a.c": USER + text})
    assert files(tmp_path, "post" if "static" not in text else CODE) == []


def test_what_is_static_is_seen_in_its_file_alone(tmp_path):
    user = USER + "extern int own;\nint f(void) { return own; }\n"
    write(tmp_path, {**MONEY, "app/a.c": user})
    assert files(tmp_path, "own") == []


def test_where_two_files_define_a_name_nothing_is_said_unless_one_is_a_test(tmp_path):
    write(tmp_path, {**MONEY, "app/a.c": USER + "int a(void) { return post(0); }\n"})
    write(tmp_path, {"tests/post.c": USER + "int post(struct ledger *a) { return 1; }\n"})
    assert files(tmp_path, CODE) == ["app/a.c"]
    write(tmp_path, {"src/other.c": USER + "int post(struct ledger *a) { return 1; }\n"})
    assert files(tmp_path, CODE) == []


def test_of_two_headers_that_define_a_name_the_one_that_is_included_is_meant(tmp_path):
    write(
        tmp_path,
        {
            "a.h": "#define SIZE 1\n",
            "b.h": "#define SIZE 2\n",
            "both.h": '#include "a.h"\n#include "b.h"\n',
            "one.c": '#include "both.h"\n#include "a.h"\nint x = SIZE;\n',
            "two.c": '#include "both.h"\nint x = SIZE;\n',
            "each.c": '#include "a.h"\n#include "b.h"\nint x = SIZE;\n',
        },
    )
    edges = [edge for edge in known(tmp_path).edges if edge.names]
    assert [(edge.importer, edge.target) for edge in edges] == [("one.c", "a.h")]


def test_a_macro_takes_the_place_of_its_name_after_a_dot_too(tmp_path):
    write(
        tmp_path,
        {
            "a.h": "#define first_part parts.first\nint second_part;\n",
            "a.c": '#include "a.h"\nint f(struct b *b) { b->first_part; b->second_part; }\n',
        },
    )
    assert files(tmp_path, "first_part") == ["a.c"]
    assert files(tmp_path, "second_part") == []


# C++

PLUS = {
    "shop/ledger.h": (
        "namespace shop {\n"
        "class Ledger : public Base { public: void Post(); int Count() const; };\n"
        "void Reset();\nenum class Kind { kPaid };\n}\nint Global();\n"
    ),
    "shop/base.h": "class Base { public: void Reset(); };\n",
    "shop/ledger.cc": (
        '#include "shop/base.h"\n#include "shop/ledger.h"\nnamespace shop {\n'
        "void Ledger::Post() { Reset(); }\nvoid Reset() {}\n}\nint Global() { return 1; }\n"
    ),
}
INCLUDES = '#include "shop/ledger.h"\n'


@pytest.mark.parametrize(
    ("text", "yes"),
    [
        ("shop::Ledger a;", True),
        ("namespace shop { Ledger a; }", True),
        ("namespace shop::app { Ledger a; }", True),
        ("using namespace shop; Ledger a;", True),
        ("using shop::Ledger; Ledger a;", True),
        ("int a = other::Ledger::b;", False),
        ("Ledger a;", False),
        ("namespace app { Ledger a; }", False),
    ],
)
def test_a_name_of_a_namespace_is_seen_where_that_is_open(tmp_path, text, yes):
    write(tmp_path, {**PLUS, "app/a.cc": INCLUDES + text})
    assert ("app/a.cc" in files(tmp_path, "Ledger")) is yes


def test_a_file_that_holds_the_functions_of_a_class_has_who_calls_them(tmp_path):
    write(
        tmp_path,
        {
            **PLUS,
            "app/calls.cc": INCLUDES + "void f(shop::Ledger& a) { a.Post(); }\n",
            "app/names.cc": INCLUDES + "void f(shop::Ledger& a) { a.Count(); }\n",
            "app/calls_test.cc": INCLUDES + "TEST(A, B) { shop::Ledger a; a.Post(); }\n",
        },
    )
    assert files(tmp_path, "shop/ledger.cc") == ["app/calls.cc", "app/calls_test.cc"]
    found = questions.tests(known(tmp_path), "shop/ledger.cc")
    assert [(row["file"], row["what"]) for row in found.rows] == [
        ("app/calls_test.cc", "1 test; uses Ledger through an include")
    ]


def test_in_a_function_of_a_class_a_name_is_the_class_s_first(tmp_path):
    more = INCLUDES + "namespace shop {\nvoid f() { Reset(); }\n}\n"
    code = '#include "shop/base.h"\n#include "shop/ledger.h"\nnamespace shop {\n'
    write(
        tmp_path,
        {
            **PLUS,
            "app/free.cc": more,
            "app/count.cc": code + "int Ledger::Count() const { Reset(); }\n}\n",
            "app/more.h": code + "class More : public Ledger { void f() { Reset(); } };\n}\n",
        },
    )
    # The file that defines it calls the one of the class.
    assert files(tmp_path, "Reset") == ["app/free.cc", "shop/ledger.cc"]


def test_a_member_is_taken_with_its_class(tmp_path):
    write(
        tmp_path,
        {
            **PLUS,
            "app/a.cc": INCLUDES + "int a = (int)shop::Kind::kPaid;\n",
            "app/b.cc": INCLUDES + "shop::Kind b;\n",
        },
    )
    assert files(tmp_path, "Kind.kPaid") == ["app/a.cc"]


@pytest.mark.parametrize(
    ("written", "found"),
    [
        ("Ledger::Post", True),
        ("Ledger.Post", True),
        ("Ledger->Post()", False),
        ("Ledger#Post", True),
        ("shop::Ledger::Post(int)", True),
        ("other::Ledger::Post", False),
    ],
)
def test_docs_name_a_member_with_its_class_and_namespace(tmp_path, written, found):
    write(tmp_path, {**PLUS, "README.md": f"See `{written}`.\n"})
    rows = questions.docs(known(tmp_path), "Ledger.Post").rows
    assert {row["file"] for row in rows} == ({"README.md"} if found else set())


def test_what_two_files_define_is_a_question_and_an_answer_says_what_is_not_seen(tmp_path):
    write(tmp_path, {"a/page.h": "struct page { int a; };", "b/page.h": "struct page { int a; };"})
    rows = questions.duplicates(known(tmp_path)).rows
    assert [row["what"] for row in rows] == ["struct page (2 files)"] * 2
    note = questions.dependents(known(tmp_path), "page").note
    assert "In C and C++, a file that uses a member" in note
