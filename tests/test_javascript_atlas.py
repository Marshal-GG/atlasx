"""The atlas of JavaScript and TypeScript files together: which file an import reaches, who depends
on a name, and which tests cover it."""

from pathlib import Path

import pytest

from atlasx import atlas, questions
from atlasx.cli import main


def write(root: Path, files: dict[str, str]) -> Path:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def known(root: Path, **settings) -> questions.Atlas:
    chosen = atlas.Settings(**settings)
    return questions.Atlas(atlas.refresh(root, chosen).index, chosen)


def reached(root: Path) -> list[str]:
    """The file each import reaches, in the order of the files and their lines."""
    return [edge.target for edge in known(root).edges]


def rows(answer: questions.Answer) -> list[str]:
    return [f"{row['file']}: {row['what']}" for row in answer.rows]


MONEY = "export function refund() {}\nexport class Ledger { balance() {} total() {} }\n"


# Which file an import reaches


@pytest.mark.parametrize(
    ("written", "held"),
    [
        ("./money", "src/money.js"),
        ("./money.js", "src/money.js"),
        ("./money", "src/money.ts"),
        ("./money", "src/money/index.tsx"),
        ("./money.js", "src/money.ts"),
        ("./money.mjs", "src/money.mts"),
        ("./money.js", "src/money.d.ts"),
        ("./money.js?worker", "src/money.js"),
        ("../money", "money.cjs"),
        (".", "src/index.js"),
        ("..", "index.ts"),
    ],
)
def test_a_relative_import_reaches_its_file_as_a_bundler_would(tmp_path, written, held):
    write(tmp_path, {held: MONEY, "src/app.js": f"import {{ refund }} from '{written}';\n"})
    assert reached(tmp_path) == [held]


def test_the_source_comes_before_what_was_built_from_it(tmp_path):
    write(
        tmp_path,
        {
            "money.ts": MONEY,
            "money.js": MONEY,
            "money.d.ts": MONEY,
            "money/index.ts": MONEY,
            "app.ts": "import './money';\nimport './money.js';\n",
        },
    )
    assert reached(tmp_path) == ["money.ts", "money.js"]


def test_a_package_and_a_file_the_repository_does_not_have_say_nothing(tmp_path):
    write(
        tmp_path,
        {
            "money.js": MONEY,
            "app.js": (
                "import 'money';\nimport 'node:fs';\nimport './gone';\nimport '../money';\n"
                "import './style.css';\nimport '/money.js';\n"
            ),
        },
    )
    assert reached(tmp_path) == []


def test_paths_in_tsconfig_say_where_an_import_leads(tmp_path):
    write(
        tmp_path,
        {
            "web/tsconfig.json": (
                '{\n  // the aliases\n  "compilerOptions": {\n'
                '    "paths": { "@/*": ["./src/*"], "@/ui/*": ["./design/*"],\n'
                '               "money": ["./src/money"], },\n'
                "  },\n}\n"
            ),
            "web/src/money.ts": MONEY,
            "web/design/button.tsx": "export const Button = () => null;\n",
            "web/src/app.ts": (
                "import '@/money';\nimport '@/ui/button';\nimport 'money';\nimport '@/gone';\n"
            ),
            # Not under that tsconfig.json.
            "tools/app.ts": "import '@/money';\n",
        },
    )
    assert reached(tmp_path) == ["web/src/money.ts", "web/design/button.tsx", "web/src/money.ts"]


def test_a_package_that_is_a_folder_of_the_repository_is_reached_by_its_name(tmp_path):
    built = (
        '{"name": "@shop/money", "main": "./dist/index.js", "exports": {\n'
        '  ".": {"types": "./dist/index.d.ts", "default": "./dist/index.js"},\n'
        '  "./rates/*": {"source": "./src/tables/*.js", "default": "./dist/tables/*.js"}}}'
    )
    write(
        tmp_path,
        {
            "package.json": '{"workspaces": ["packages/*"]}',
            "packages/money/package.json": built,
            "packages/money/src/index.ts": MONEY,
            "packages/money/src/tax.ts": MONEY,
            "packages/money/src/tables/eu.ts": MONEY,
            "packages/log/package.json": (
                '{"name": "log", "exports": {"types": "./log.d.ts", "default": "./log.js"}}'
            ),
            "packages/log/log.js": MONEY,
            "packages/log/log.d.ts": MONEY,
            "app.ts": (
                "import '@shop/money';\nimport '@shop/money/tax';\n"
                "import '@shop/money/rates/eu';\nimport 'log';\n"
                "import '@shop/gone';\nimport 'logs';\nimport '@shop';\n"
            ),
        },
    )
    assert reached(tmp_path) == [
        "packages/money/src/index.ts",
        "packages/money/src/tax.ts",
        "packages/money/src/tables/eu.ts",
        "packages/log/log.js",
    ]


def test_a_package_two_folders_are_called_or_none_can_be_read_says_nothing(tmp_path):
    write(
        tmp_path,
        {
            "package.json": '{"workspaces": ["*"]}',
            "a/package.json": '{"name": "money"}',
            "a/index.js": MONEY,
            "b/package.json": '{"name": "money"}',
            "b/index.js": MONEY,
            "c/package.json": '{"name": "broken",',
            "c/index.js": MONEY,
            "d/package.json": '["list"]',
            "app.js": "import 'money';\nimport 'broken';\n",
        },
    )
    assert reached(tmp_path) == []


def test_a_package_in_test_data_is_not_the_one_the_code_imports(tmp_path):
    write(
        tmp_path,
        {
            "package.json": (
                '{"workspaces": ["packages/*"], "dependencies": {"react": "^19.0.0"},'
                ' "peerDependencies": {"vue": "*"}}'
            ),
            "tests/fixtures/react/package.json": '{"name": "react", "version": "19.1.0"}',
            "tests/fixtures/react/index.js": MONEY,
            "tests/fixtures/vue/package.json": '{"name": "vue"}',
            "tests/fixtures/vue/index.js": MONEY,
            "packages/fs/package.json": '{"name": "fs"}',
            "packages/fs/index.js": MONEY,
            "src/app.js": "import 'react';\nimport 'vue';\nimport 'fs';\nimport 'fs/promises';\n",
        },
    )
    assert reached(tmp_path) == []


@pytest.mark.parametrize(
    ("where", "found"),
    [
        ("workspace:*", True),
        ("file:../libs/money", True),
        ("link:../libs/money/", True),
        ("file:../elsewhere/money", False),
        ("*", False),
        ("^2.1.0", False),
    ],
)
def test_a_package_is_reached_where_the_importer_s_own_says_it_is(tmp_path, where, found):
    write(
        tmp_path,
        {
            "libs/money/package.json": '{"name": "money", "version": "2.4.0"}',
            "libs/money/index.js": MONEY,
            "app/package.json": f'{{"dependencies": {{"money": "{where}"}}}}',
            "app/src/main.js": "import 'money';\n",
            # What another package needs says nothing of this one.
            "other/main.js": "import 'money';\n",
        },
    )
    assert reached(tmp_path) == ["libs/money/index.js"] * found


@pytest.mark.parametrize(
    ("where", "found"),
    [("*", True), ("^2.1.0", True), ("2.0.0", True), ("^1.9.0", False), ("npm:cash@^2.0.0", False)],
)
def test_a_package_of_the_workspace_is_the_one_its_version_is_asked_for(tmp_path, where, found):
    write(
        tmp_path,
        {
            "package.json": '{"workspaces": {"packages": ["./packages/**", "!packages/old/*"]}}',
            "packages/libs/money/package.json": '{"name": "money", "version": "2.4.0"}',
            "packages/libs/money/index.js": MONEY,
            "packages/old/money/package.json": '{"name": "money", "version": "2.0.0"}',
            "packages/old/money/index.js": MONEY,
            "packages/app/package.json": f'{{"devDependencies": {{"money": "{where}"}}}}',
            "packages/app/main.js": "import 'money';\n",
        },
    )
    assert reached(tmp_path) == ["packages/libs/money/index.js"] * found


def test_a_workspace_holds_what_is_below_it_and_not_itself(tmp_path):
    write(
        tmp_path,
        {
            "package.json": '{"name": "shop", "main": "app.js"}',
            "app.js": MONEY,
            "web/package.json": '{"name": "web", "workspaces": ["**"]}',
            "web/index.js": MONEY,
            "money/package.json": '{"name": "money"}',
            "money/index.js": MONEY,
            "web/libs/log/package.json": '{"name": "log"}',
            "web/libs/log/index.js": MONEY,
            "web/src/main.js": "import 'shop';\nimport 'web';\nimport 'money';\nimport 'log';\n",
            "main.js": "import 'log';\n",
        },
    )
    assert reached(tmp_path) == ["web/libs/log/index.js"]


def test_the_package_at_the_top_is_not_one_of_its_workspace(tmp_path):
    write(
        tmp_path,
        {
            "package.json": '{"name": "shop", "workspaces": ["*"]}',
            "index.js": MONEY,
            "money/package.json": '{"name": "money"}',
            "money/index.js": "import 'shop';\nimport 'money';\n",
            "money/test.js": "import 'money';\n",
        },
    )
    assert reached(tmp_path) == ["money/index.js"]


def test_a_package_reaches_itself_by_its_name_when_it_exports(tmp_path):
    files = {
        "money/package.json": '{"name": "money", "exports": "./index.js"}',
        "money/index.js": MONEY,
        "money/test/refund.js": "import 'money';\n",
        # A page called after what it tries: "react" here is the one that was installed.
        "react/package.json": '{"name": "react", "dependencies": {"react": "^19.0.0"}}',
        "react/index.js": "import 'react';\n",
        "vue/package.json": '{"name": "vue"}',
        "vue/index.js": MONEY,
        "vue/main.js": "import 'vue';\n",
    }
    write(tmp_path, files)
    assert reached(tmp_path) == ["money/index.js"]
    exporting = '{"name": "react", "exports": "./main.js", "dependencies": {"react": "^19.0.0"}}'
    write(tmp_path, {"react/package.json": exporting, "react/main.js": "import 'react';\n"})
    assert reached(tmp_path) == ["money/index.js"]


def test_a_name_that_cannot_be_written_is_left_out_of_the_index(tmp_path):
    write(
        tmp_path,
        {
            "package.json": '{"workspaces": ["packages/*"]}',
            "packages/half/package.json": '{"name": "\\ud800", "exports": {".": "./index.js"}}',
            "packages/half/index.js": MONEY,
            "packages/money/package.json": (
                '{"name": "money", "exports": {"./\\ud800": "./rates.js", ".": "./main.js"}}'
            ),
            "packages/money/main.js": MONEY,
            "shop.py": '__all__ = ["pay", "\\ud800"]\ndef pay(): ...\n',
            "app.js": "import 'money';\n",
        },
    )
    assert reached(tmp_path) == ["packages/money/main.js"]
    index = atlas.load(tmp_path / ".atlasx/index.json")
    assert "name" not in index["javascript"]["packages/half/package.json"]
    assert index["python"]["shop.py"]["all"] == ["pay"]


def test_base_url_and_an_extended_config_are_read(tmp_path):
    write(
        tmp_path,
        {
            "tsconfig.base.json": '{"compilerOptions": {"paths": {"~/*": ["shared/*"]}}}',
            "web/tsconfig.json": (
                '{"extends": "../tsconfig.base", "compilerOptions": {"jsx": "react-jsx"}}'
            ),
            "web/app.ts": "import '~/money';\n",
            "shared/money.ts": MONEY,
            "api/jsconfig.json": '{"compilerOptions": {"baseUrl": "./src"}}',
            "api/src/money.js": MONEY,
            "api/src/deep/app.js": "import 'money';\nimport 'react';\n",
        },
    )
    assert reached(tmp_path) == ["api/src/money.js", "shared/money.ts"]


def test_a_config_that_only_names_the_ones_beside_it_is_followed(tmp_path):
    write(
        tmp_path,
        {
            "tsconfig.json": (
                '{"files": [], "references": [{"path": "./tsconfig.app.json"}, {"path": "./core"}]}'
            ),
            "tsconfig.app.json": '{"compilerOptions": {"paths": {"@/*": ["./src/*"]}}}',
            "core/tsconfig.json": '{"compilerOptions": {"paths": {"@/*": ["./other/*"]}}}',
            "src/money.ts": MONEY,
            "core/other/money.ts": MONEY,
            "src/app.ts": "import '@/money';\n",
        },
    )
    assert reached(tmp_path) == ["src/money.ts"]


def test_an_import_of_a_built_file_reaches_its_source(tmp_path):
    write(
        tmp_path,
        {
            "tsconfig.json": '{"compilerOptions": {"outDir": "lib", "rootDir": "src"}}',
            "src/money.ts": MONEY,
            "test/money.test.js": "require('../lib/money');\ntest('a', () => {});\n",
            "web/tsconfig.json": '{"compilerOptions": {"outDir": "./out"}}',
            "web/src/page.ts": MONEY,
            "web/test/page.test.js": "import '../out/page.js';\n",
        },
    )
    assert reached(tmp_path) == ["src/money.ts", "web/src/page.ts"]
    assert rows(questions.tests(known(tmp_path), "src/money.ts")) == [
        "test/money.test.js: 1 test; imports src/money"
    ]


def test_a_tsconfig_that_cannot_be_read_or_extends_itself_says_nothing(tmp_path, capsys):
    write(
        tmp_path,
        {
            "tsconfig.json": '{"extends": "./tsconfig.json", "compilerOptions": {"paths": 3}}',
            "web/tsconfig.json": '{"compilerOptions": {"paths": {',
            "app.ts": "import '@/money';\n",
            "web/app.ts": "import '@/money';\n",
        },
    )
    assert reached(tmp_path) == []
    assert main(["index", "--root", str(tmp_path)]) == 0
    assert (
        "not read as JSON: web/tsconfig.json: line 1: { is never closed" in capsys.readouterr().out
    )


# Who depends on a name


def test_dependents_import_a_name_or_reach_it_through_its_module(tmp_path):
    write(
        tmp_path,
        {
            "money.js": MONEY,
            "named.js": "import { refund } from './money';\n",
            "whole.js": "import * as money from './money';\nmoney.refund();\n",
            "required.js": "const money = require('./money');\nmoney.refund();\n",
            "renamed.js": "import { refund as give } from './money';\n",
            "later.js": "import('./money').then((money) => money.refund());\n",
            "other.js": "import * as money from './money';\nmoney.pay(order.refund);\n",
            "elsewhere.js": "import { refund } from './shop';\n",
        },
    )
    assert rows(questions.dependents(known(tmp_path), "refund")) == [
        "later.js: imports money and uses refund",
        "named.js: imports refund from money",
        "renamed.js: imports refund from money",
        "required.js: imports money and uses refund",
        "whole.js: imports money and uses refund",
    ]


def test_dependents_follow_a_name_through_the_files_that_give_it_on(tmp_path):
    write(
        tmp_path,
        {
            "ui/Button.tsx": "export default function Button() { return null }\n",
            "ui/index.ts": "export { default as Button } from './Button';\n",
            "index.ts": "export * from './ui';\n",
            "shop.ts": "import { Button as B } from './ui';\nexport { B as Pay };\n",
            "page.ts": "import { Pay } from './shop';\n",
            "app.ts": "import { Button } from '.';\n",
            "lazy.ts": "const Page = lazy(() => import('./ui/Button'));\n",
            # It imports the file, and not what the file gives as Button.
            "other.ts": "import { Icon } from './ui';\nimport * as ui from './ui';\nui.Icon;\n",
        },
    )
    assert rows(questions.dependents(known(tmp_path), "Button")) == [
        "app.ts: imports Button from index (which has it from ui/Button)",
        "index.ts: imports * from ui, Button with it (which has it from ui/Button)",
        "lazy.ts: imports Button from ui/Button",
        "page.ts: imports Button from shop (which has it from ui/Button)",
        "shop.ts: imports Button from ui (which has it from ui/Button)",
        "ui/index.ts: imports Button from ui/Button",
    ]


def test_a_star_does_not_give_the_default_on(tmp_path):
    write(
        tmp_path,
        {
            "Button.js": "export default function Button() {}\nexport const SIZE = 1;\n",
            "index.js": "export * from './Button';\n",
            "app.js": "import Button from '.';\n",
        },
    )
    assert rows(questions.dependents(known(tmp_path), "Button")) == []
    assert rows(questions.dependents(known(tmp_path), "SIZE")) == [
        "index.js: imports * from Button, SIZE with it"
    ]


def test_what_common_js_exports_whole_is_what_requiring_it_takes(tmp_path):
    write(
        tmp_path,
        {
            "ledger.js": "class Ledger { balance() {} }\nmodule.exports = Ledger;\n",
            "index.js": "module.exports = require('./ledger');\n",
            "named.js": "exports.refund = function () {};\n",
            "a.js": "const Ledger = require('./ledger');\nnew Ledger().balance();\n",
            "b.js": "import Ledger from './ledger';\n",
            "c.js": "const Ledger = require('.');\n",
            "d.js": "import named from './named';\nnamed.refund();\n",
        },
    )
    asked = known(tmp_path)
    assert rows(questions.dependents(asked, "Ledger")) == [
        "a.js: imports Ledger from ledger",
        "b.js: imports Ledger from ledger",
        "c.js: imports Ledger from index (which has it from ledger)",
        "index.js: imports Ledger from ledger",
    ]
    assert rows(questions.dependents(asked, "Ledger.balance")) == [
        "a.js: imports Ledger from ledger"
    ]
    assert rows(questions.dependents(asked, "refund")) == ["d.js: imports named and uses refund"]


def test_a_name_that_is_not_exported_has_no_dependents_elsewhere(tmp_path):
    write(
        tmp_path,
        {
            "money.js": "function refund() {}\nexport function pay() { refund(); }\n",
            "app.js": "import { refund } from './money';\n",
        },
    )
    assert rows(questions.dependents(known(tmp_path), "refund")) == [
        "money.js: uses it in its own file"
    ]
    assert rows(questions.dependents(known(tmp_path), "pay")) == []


def test_tests_are_counted_by_what_they_import(tmp_path):
    write(
        tmp_path,
        {
            "money.ts": MONEY,
            "money.test.ts": (
                "import { refund, Ledger } from './money';\n"
                "it('a', () => { new Ledger().balance(); });\nit('b', () => {});\n"
            ),
            "__tests__/shop.js": "import '../money';\ntest('c', () => {});\n",
            "app.ts": "import { refund } from './money';\n",
        },
    )
    asked = known(tmp_path)
    assert rows(questions.tests(asked, "money.ts")) == [
        "__tests__/shop.js: 1 test; imports money",
        "money.test.ts: 2 tests; imports money",
    ]
    assert rows(questions.tests(asked, "Ledger.balance")) == [
        "money.test.ts: 2 tests; imports Ledger from money"
    ]
    assert rows(questions.tests(asked, "Ledger.total")) == []


# The other questions


def test_find_takes_a_path_without_its_ending(tmp_path):
    write(tmp_path, {"src/shop/money.ts": MONEY, "src/ui/index.ts": "", "docs/a.md": ""})
    asked = known(tmp_path)
    found = [{"file": "src/shop/money.ts", "line": None, "what": "module src/shop/money"}]
    for text in ("src/shop/money", "shop/money", "money", "money.ts", "./src/shop/money.ts"):
        assert questions.find(asked, text).rows == found, text
    assert rows(questions.find(asked, "ui")) == ["src/ui/index.ts: module src/ui"]
    assert not questions.find(asked, "oney").known


def test_docs_mention_a_file_and_a_name(tmp_path):
    write(
        tmp_path,
        {
            "src/money.mjs": MONEY,
            "src/types.ts": "export interface Order { id: string }\n",
            "README.md": "`src/money.mjs` holds `Ledger.balance()`.\n",
            "docs/a.md": "Edit `money.mjs`, call `money.refund()`, and read `Order.id`.\n",
        },
    )
    asked = known(tmp_path)
    assert [row["file"] for row in questions.docs(asked, "src/money.mjs").rows] == [
        "README.md",
        "docs/a.md",
    ]
    assert [row["file"] for row in questions.docs(asked, "Ledger").rows] == ["README.md"]
    assert [row["file"] for row in questions.docs(asked, "refund").rows] == ["docs/a.md"]
    assert [row["file"] for row in questions.docs(asked, "Order").rows] == ["docs/a.md"]


def test_duplicates_are_of_one_language(tmp_path):
    write(
        tmp_path,
        {
            "a.js": "function size() {}\nfunction $() {}\nfunction only() {}\n",
            "b.ts": "function size() {}\nfunction $() {}\nfunction typed() {}\n",
            "c.py": "def size():\n    pass\n",
            "b.d.ts": "export function typed(): void;\n",
        },
    )
    assert rows(questions.duplicates(known(tmp_path))) == [
        "a.js: function size (2 files)",
        "b.ts: function size (2 files)",
    ]


def test_answers_name_the_languages_the_repository_has(tmp_path):
    write(tmp_path, {"a.py": "", "broken.py": "def (:\n"})
    assert "in the Python code or the docs" in questions.find(known(tmp_path), "gone").summary
    write(tmp_path, {"b.js": "", "broken.js": "(", "c.ts": "", "d.min.js": ""})
    answer = questions.find(known(tmp_path), "gone")
    assert "in the Python, JavaScript or TypeScript code or the docs" in answer.summary
    assert answer.note.splitlines() == [
        "1 Python file(s) could not be read, so nothing in them is seen: broken.py.",
        "1 JavaScript file(s) could not be read, so nothing in them is seen: broken.js.",
        "1 JavaScript file(s) are minified or generated, so nothing in them is seen: d.min.js.",
    ]


def test_dependents_say_what_is_not_seen_in_the_language_asked_about(tmp_path):
    write(tmp_path, {"a.py": "def pay():\n    pass\n", "b.js": "function refund() {}\n"})
    asked = known(tmp_path)
    assert "importlib" in questions.dependents(asked, "pay").note
    assert ".vue" not in questions.dependents(asked, "pay").note
    assert ".vue" in questions.dependents(asked, "refund").note
    assert "importlib" not in questions.dependents(asked, "refund").note


def test_index_counts_each_language_and_names_what_it_left_out(tmp_path, capsys):
    write(
        tmp_path,
        {
            "a.js": "",
            "b.mjs": "(",
            "c.tsx": "",
            "tsconfig.json": "{}",
            "d.min.js": "",
            "node_modules/shop/index.js": "",
            "README.md": "",
        },
    )
    assert main(["index", "--root", str(tmp_path)]) == 0
    first = capsys.readouterr().out.splitlines()[0]
    assert "3 JavaScript files, 1 TypeScript file and 1 Markdown file (6 read" in first
    write(tmp_path, {"e.py": ""})
    assert main(["index", "--root", str(tmp_path)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert "json: 1 Python file, 3 JavaScript files, 1 TypeScript file and 1 Markdown" in out[0]
    assert out[1:] == [
        "  not read as JavaScript: b.mjs: line 1: ( is never closed",
        "  left out: d.min.js: minified",
    ]
