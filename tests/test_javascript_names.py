"""Names with --since, in JavaScript and TypeScript: what is reported as gone, and what is not."""

import shutil
import subprocess
from pathlib import Path

import pytest

from atlasx import javascript
from atlasx.check import DEFAULT_EXCLUDES
from atlasx.cli import main
from atlasx.names import check_names

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def write(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def repository(root: Path, files: dict[str, str]) -> Path:
    """A git repository at [root] holding [files], committed."""
    write(root, files)
    options = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    for command in (["init", "-q"], ["add", "-A"], [*options, "commit", "-q", "-m", "x"]):
        subprocess.run(["git", "-C", str(root), *command], check=True, capture_output=True)
    return root


def named(root: Path) -> list[tuple[int, str, str]]:
    """``(line, name, file it was in)`` for each name of README.md that went since the commit."""
    found = check_names(root, "HEAD", DEFAULT_EXCLUDES)
    return [(f.line, f.target, f.was_in) for f in found if f.doc == "README.md"]


SHOP = """\
import { rows } from './rows';
export const LIMIT = 30;
const inner = 1;
export function refund(order) { return order; }
export class Ledger {
  post(entry) { return rows; }
}
"""
TYPES = """\
export interface Order { id: string }
export type Row = { id: string }
export enum Colour { Red }
"""


def test_what_the_code_no_longer_defines_is_reported(tmp_path):
    readme = (
        "`refund` `refund(order)` `shop.refund`\n"
        "`LIMIT` `Ledger` `Ledger.post()`\n"
        "`Order` `Order.id` `Row` `Colour.Red`\n"
        "`inner` `express` `np.refund` `post`\n"
    )
    repository(tmp_path, {"src/shop.js": SHOP, "src/types.ts": TYPES, "README.md": readme})
    write(tmp_path, {"src/shop.js": "export function give() {}\n", "src/types.ts": ""})
    assert named(tmp_path) == [
        (1, "refund", "src/shop.js"),
        (1, "shop.refund", "src/shop.js"),
        (2, "LIMIT", "src/shop.js"),
        (2, "Ledger", "src/shop.js"),
        (2, "Ledger.post", "src/shop.js"),
        (3, "Order", "src/types.ts"),
        (3, "Order.id", "src/types.ts"),
        (3, "Row", "src/types.ts"),
        (3, "Colour.Red", "src/types.ts"),
    ]


@pytest.mark.parametrize(
    ("where", "text"),
    [
        ("src/other.ts", "export function refund() {}"),
        ("src/other.js", "export const api = { refund: give };"),
        ("src/other.js", "function make() { function refund() {} }"),
        ("src/other.js", "shop.refund();"),
        ("src/other.js", "send('refund');"),
        ("src/other.js", 'page.innerHTML = `<a onclick="refund()">${text}</a>`;'),
        ("src/page.jsx", "export const Page = () => <button onClick={go}>refund</button>;"),
        ("src/page.vue", "<script>function refund() {}</script>"),
        ("server/shop.py", "def refund():\n    pass"),
        ("core/shop.rs", "fn refund() {}"),
        ("package.json", '{"scripts": {"refund": "node x.js"}}'),
        ("src/refund.css", ""),
        ("src/broken.js", "function refund( {"),
        ("dist/app.js", "function refund() {}"),
        ("src/shop.min.js", "function refund(){}"),
    ],
)
def test_a_name_whose_word_is_anywhere_but_the_docs_is_not_reported(tmp_path, where, text):
    repository(tmp_path, {"src/shop.js": SHOP, "README.md": "`refund`\n"})
    write(tmp_path, {"src/shop.js": "", where: text + "\n"})
    assert named(tmp_path) == []


@pytest.mark.parametrize("file", ["src/shop.js", "src/shop.ts"])
def test_a_member_went_with_its_class_though_another_class_has_one_called_so(tmp_path, file):
    shop = "export class Ledger {\n  post() {}\n}\n"
    repository(tmp_path, {file: shop, "README.md": "`Ledger.post`\n"})
    write(tmp_path, {file: shop.replace("Ledger", "Book")})
    assert named(tmp_path) == [(1, "Ledger.post", file)]
    write(tmp_path, {"src/main.js": "make('Ledger');\n"})
    assert named(tmp_path) == []


def test_a_word_in_a_comment_or_another_doc_does_not_keep_a_name(tmp_path):
    repository(tmp_path, {"src/shop.js": SHOP, "README.md": "`refund`\n"})
    write(
        tmp_path,
        {
            "src/shop.js": "// give() was refund() before\nexport function give() {}\n",
            "docs/money.md": "`refund` and refund\n",
            "docs/refund.mdx": "import { Tabs } from '@site/tabs'\n\n<Tabs>`refund`</Tabs>\n",
        },
    )
    assert named(tmp_path) == [(1, "refund", "src/shop.js")]


def test_a_file_that_gives_on_all_of_a_package_may_still_give_the_name(tmp_path):
    # What a file defined may have been its own word for what the package gives, before and after.
    given = "export * from '@shop/money';\n"
    repository(tmp_path, {"src/shop.js": given + SHOP, "README.md": "`refund`\n"})
    write(tmp_path, {"src/shop.js": given})
    assert named(tmp_path) == []
    write(tmp_path, {"src/shop.js": "export * from './money';\n"})
    assert named(tmp_path) == [(1, "refund", "src/shop.js")]


def test_what_moved_to_a_package_that_a_file_gives_on_whole_may_still_be_there(tmp_path):
    files = {"src/shop.js": SHOP, "src/index.js": "export * from '@shop/base';\n"}
    repository(tmp_path, {**files, "README.md": "`refund`\n"})
    (tmp_path / "src/shop.js").unlink()
    # Whatever it held, @shop/base was given on before the name went.
    assert named(tmp_path) == [(1, "refund", "src/shop.js")]
    for line in ("export * from '@shop/money';", "module.exports = require('@shop/money');"):
        write(tmp_path, {"src/index.js": f"export * from '@shop/base';\n{line}\n"})
        assert named(tmp_path) == []


def test_a_type_defined_in_a_comment_is_there(tmp_path):
    repository(tmp_path, {"src/types.ts": TYPES, "README.md": "`Order` `Row`\n"})
    (tmp_path / "src/types.ts").unlink()
    text = "/**\n * @typedef {Object} Order\n * @property {string} id\n */\nexport {};\n"
    write(tmp_path, {"src/types.js": text})
    assert named(tmp_path) == [(1, "Row", "src/types.ts")]


@pytest.mark.parametrize("length", [10, 540, 560, 580, 600, 5000])
def test_a_name_behind_a_long_description_in_a_comment_is_there(length):
    said = "x" * (length - 1) + " "
    text = f"/** @typedef {{Object}} Order {said}\n * @property {{string}} refundOrder */\nlet a;\n"
    text += f"/** @callback Pay\n * @param {{string}} {said} total */"
    found = javascript.bindings("src/types.js", text.encode())
    assert {("Order",), ("refundOrder",), ("Pay",), ("total",)} <= found


def test_a_person_s_own_git_settings_do_not_hide_a_word(tmp_path):
    repository(tmp_path, {"src/shop.js": SHOP, "README.md": "`refund` `Ledger`\n"})
    write(tmp_path, {"src/shop.js": "", "src/page.vue": "refund()\n"})
    for setting in ("grep.lineNumber", "grep.column", "submodule.recurse"):
        subprocess.run(["git", "-C", str(tmp_path), "config", setting, "true"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "color.grep", "always"], check=True)
    assert named(tmp_path) == [(1, "Ledger", "src/shop.js")]


def test_a_changed_file_that_cannot_be_read_is_left_alone(tmp_path):
    repository(tmp_path, {"src/shop.js": SHOP, "README.md": "`refund`\n"})
    write(tmp_path, {"src/shop.js": "export function give( {\n"})
    assert named(tmp_path) == []


@pytest.mark.parametrize(
    ("path", "head"),
    [("src/made.js", "// @generated by a tool\n"), ("dist/app.js", ""), ("src/app.min.js", "")],
)
def test_the_names_of_a_file_nobody_wrote_never_counted(tmp_path, path, head):
    made = head + "export function refund() {}\n"
    repository(tmp_path, {path: made, "README.md": "`refund`\n"})
    write(tmp_path, {path: ""})
    assert named(tmp_path) == []


def test_a_file_called_after_what_it_defines_is_not_a_member_of_it(tmp_path):
    text = "export class Ledger {}\n"
    repository(tmp_path, {"src/Ledger.tsx": text, "README.md": "`Ledger.tsx` `Ledger.post`\n"})
    (tmp_path / "src" / "Ledger.tsx").unlink()
    assert named(tmp_path) == [(1, "Ledger.post", "src/Ledger.tsx")]


def test_a_name_of_python_is_there_when_javascript_defines_it_and_not_when_it_uses_it(tmp_path):
    repository(tmp_path, {"shop.py": "def refund():\n    pass\n", "README.md": "`refund`\n"})
    write(tmp_path, {"shop.py": "", "web/shop.js": "shop.refund();\n"})
    assert named(tmp_path) == [(1, "refund", "shop.py")]
    write(tmp_path, {"web/shop.js": "export function refund() {}\n"})
    assert named(tmp_path) == []


def test_the_command_reports_a_name_of_javascript_as_it_does_any_other(tmp_path, capsys):
    repository(tmp_path, {"src/shop.js": SHOP, "README.md": "Call `refund()`.\n"})
    write(tmp_path, {"src/shop.js": ""})
    assert main(["check", "--root", str(tmp_path), "--since", "HEAD"]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "README.md:1: refund is no longer defined (it was in src/shop.js)",
        "1 reference to a removed name in 1 of 1 Markdown file",
    ]


def test_the_atlas_s_own_index_does_not_keep_the_names_the_docs_cite(tmp_path, capsys):
    settings = '[tool.atlasx]\nindex = "atlas.json"\n'
    files = {"src/shop.js": SHOP, "README.md": "Call `refund()`.\n", "pyproject.toml": settings}
    write(tmp_path, files)
    assert main(["index", "--root", str(tmp_path)]) == 0
    repository(tmp_path, files)
    write(tmp_path, {"src/shop.js": ""})
    assert main(["index", "--root", str(tmp_path)]) == 0
    assert "refund" in (tmp_path / "atlas.json").read_text(encoding="utf-8")
    capsys.readouterr()
    assert main(["check", "--root", str(tmp_path), "--since", "HEAD"]) == 1
    assert "refund is no longer defined" in capsys.readouterr().out


def test_what_can_come_before_a_name():
    assert javascript.prefixes("src/shop/money.ts") == {
        *("src.shop.money", "shop.money", "money", "src.shop", "shop"),
    }
    assert "shop" in javascript.prefixes("src/shop/index.ts")
    assert "index" not in javascript.prefixes("src/shop/index.ts")
