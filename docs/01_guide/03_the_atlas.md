# The atlas

<!-- atlasx: describes
  src/atlasx/atlas.py src/atlasx/workers.py src/atlasx/questions.py src/atlasx/mcp.py
  src/atlasx/python.py src/atlasx/javascript.py
-->

The atlas is a map of your repository's code and its Markdown docs, for you and for your
coding agent. It reads Python, JavaScript, TypeScript and [other languages](04_languages.md), and
answers five questions before you change, delete or add code:

| Command | Answers |
|---|---|
| `atlasx find NAME` | Is it defined, and where? |
| `atlasx dependents NAME` | Which files import it, or import its module and use it? |
| `atlasx docs NAME` | Which docs mention it? |
| `atlasx tests NAME` | Which test files cover it, and how many tests each holds? |
| `atlasx duplicates [NAME]` | Which functions and classes are defined in more than one file? |

`NAME` can be a function, class, type, method or setting, such as `Ledger.balance` or `balance`; a
module, such as `ledger.report` in Python or `shop/cart` in JavaScript; or a file's path, whole
or its end, such as `ledger/export.py`.
Every command takes `--root`, the repository (default: the current folder), and `--json`.

The atlas is a map, not a check: it never fails a build. `atlasx check` is unchanged.

## An example

In a repository holding a package `ledger`:

```text
$ atlasx dependents Ledger
Ledger: 6 files depend on it
  scripts/monthly.py:3  imports ledger and uses Ledger (which has it from ledger.core)
  src/ledger/__init__.py:3  imports Ledger from ledger.core
  src/ledger/export.py:3  imports ledger.core and uses Ledger
  src/ledger/report.py:3  imports Ledger from ledger.core
  tests/test_core.py:1  imports Ledger from ledger.core
  tests/test_report.py:1  imports ledger.report and uses Ledger (which has it from ledger.core)
Only direct dependents: ask again about each for what depends on them. An import made at run time, by importlib or __import__, is not seen.

$ atlasx docs Ledger.balance
Ledger.balance: 1 live doc mentions it, and 1 record of the past
  README.md:5
  CHANGELOG.md:5  record of the past, not to edit
Only paths, and names written as code, are read: a name in plain prose is not seen.
```

`find`, `dependents`, `docs` and `tests` exit with 1, and offer names spelt like it, when `NAME`
is not a file, module or name in the code or the docs. So an empty answer always means "none",
never "not found".

`docs` counts a name between single backticks. What stands between two or more is an example of how
something is written, and does not count.

## With a coding agent, over MCP

`atlasx mcp` answers the same questions as an MCP server on standard input and output. It needs
nothing installed besides atlasx. With Claude Code, in your repository:

```sh
claude mcp add atlasx -- atlasx mcp
```

Any other MCP client starts it the same way: the command `atlasx`, with the argument `mcp`, run
in the repository, or with `--root` pointing at it. Its tools are `does_this_exist`,
`what_depends_on_this`, `what_docs_mention_this`, `what_tests_cover_this` and
`what_is_defined_twice`, each taking `name`. Their answers are the commands' answers, word for
word. One more, `what_page_describes_this`, answers as `atlasx pages FILE` does: see
[pages and code](05_pages_and_code.md).

## The index, and keeping it fresh

The atlas lives in `.atlasx/index.json`, with a `.gitignore` beside it that keeps the folder out
of git. Every question brings it up to date first: it reads again only the files whose contents
changed, and drops those that went. So you never need to rebuild it, and an answer is always about
the files as they are. `atlasx index` does the same and says what it read; `atlasx index --check`
writes nothing and exits with 1 when the index on disk is out of date, if you commit it.

When there is much to read, as the first time in a large repository, several processes share it:
one for each core of your computer, and sixteen at most. A small repository, with less than two
million bytes to read, is read by one.

The same files always give the same index, byte for byte, on any computer and with any number of
processes.

## How it reads the code

### Python

- **Definitions**: functions, classes, methods, class fields and names set at the top of a module,
  inside `if`, `try` and `with` blocks too, each with its line. Names such as `__init__` are left
  out, and so is what runs only under `if __name__ == "__main__":`.
- **Imports**: every one, inside functions too. A module's name is its path from the first folder
  above it that is not a package (one without `__init__.py`), or from a folder in `python-roots`.
  An import is matched to a file from the importing file's own folder, then from any other, but
  only when one file alone fits: an import two files could satisfy is left out, as a wrong answer
  is worse than none.
- **Dependents of a name**: a file that imports it, or imports its module and uses it through the
  module (`core.Ledger`), or imports it from a module that imported it first, such as a package's
  `__init__.py`. `from module import *` takes what the module's `__all__` lists, or every name
  not starting with `_`. For a method, the file must also use the method's name.
- **Tests**: files under a `test` or `tests` folder, and files named `test_*.py`, `*_test.py` or
  `conftest.py`. The count is of functions and methods whose name starts with `test`.

### JavaScript and TypeScript

- **Files**: those ending in `.js`, `.mjs`, `.cjs`, `.jsx`, `.ts`, `.mts`, `.cts` and `.tsx`, read
  with a scanner that is part of atlasx. Left out are `node_modules` and `dist` folders, minified
  files, and files whose first comment says that a tool generated them. A `build` folder is read
  when git tracks it, as some hold the scripts of a build and not what it makes.
- **Definitions**: functions, declared or given to a name; classes with their methods and fields;
  constants the file exports; and interfaces, types, enums and namespaces with their members. A
  script wrapped whole in a function called at once is read inside it.
- **Imports**: `import`, `export ... from`, `require`, and `import()` of a path in plain text. A
  module's name is its file's path without its ending, such as `shop/cart`, and for an `index`
  file its folder's. A path that starts with a dot is read from the importing file's folder, and
  finds a file whose ending is left out, a folder's `index` file, or the `.ts` file that a `.js`
  name stands for. Any other path is a package, unless `paths` or `baseUrl` in the nearest
  `tsconfig.json` or `jsconfig.json` leads to a file. A package may be a folder of the same
  repository: when a `package.json` above the importing file says so, as `workspace:*` and
  `file:../money` do; when both are in the workspace that `workspaces` in a `package.json` lists,
  and the version asked for does not start with another number; or when the file is the package's
  own, and it has `"exports"`. What it gives is found by its `"exports"`, `"main"` and the like. When two
  folders fit, it is left out, and so is one named as a module of Node's own. A path to a built file
  reaches its source, where `outDir` in a `tsconfig.json` says which folder is built to, or where
  the package has a file of that name in its folder or in `src`.
- **Dependents of a name**: a file that imports it, under any name, or that uses it through its
  module (`cart.total`), also when another file exports it in turn, as an `index` file often does.
- **Tests**: files under a `__tests__`, `test` or `tests` folder, and files whose name ends with
  `.test`, `.spec`, `-test` or `_test` before its ending. The count is of calls such as
  `test("...")` and `it("...")`.

### Other languages

[Other languages](04_languages.md) has what is read of each, and how.

### In every language

- **Docs**: the paths in links and in code, and the dotted names in code, such as `Ledger.balance`
  or `` `summary()` ``. A method is mentioned only with its class; a class is mentioned by what
  belongs to it too. A file is mentioned by its path, or by its file name alone when no other file
  has that name. Fenced code and lines holding `atlasx: ignore` are skipped. Changelogs, release
  notes, migration and upgrade guides, logs and archives are records of the past: they are listed
  apart, as docs you are not meant to edit.
- **Duplicates**: functions and classes at the top of a module, in files that are not tests. One
  name defined twice in the same file, such as overloads, counts once. Each language is compared
  with itself, and a `.d.ts` file, which only declares what other code defines, does not count.

## What it cannot see

- Code in languages that atlasx does not read, and text outside Markdown.
- The code in a page or a component file, such as `.html`, `.vue`, `.svelte` or `.astro`: what is
  used only there has no dependents here.
- An import made at run time, with `importlib` or `__import__`, or with `import()` of a path worked
  out by the code, and a name reached through `getattr` with a name that is not written in the
  code.
- In JavaScript and TypeScript, a function that is a key of an object, such as `api.refund`,
  unless the object is what `module.exports` is set to; and a type taken from another file in a
  comment, as `@typedef {import('./cart').Cart} Cart` does.
- In JavaScript and TypeScript, an import of a package of a workspace that only
  `pnpm-workspace.yaml` lists, unless a `package.json` says `workspace:`.
- Whether `ledger.post()` calls the `post` of `Ledger`, in a file that does not name `Ledger`. When
  nothing else in your code is called `post`, `dependents Ledger.post` and `tests Ledger.post` name
  such files below the answer, as files that may mean it.
- What depends on something through other code: ask again about each dependent.
- A test that reaches code through a fixture or a helper, rather than by importing it.
- A name in a doc's plain prose, or in a fenced code block.
- A file that cannot be read, such as one that does not parse: each answer names such files.

## Settings

In [the settings file](01_settings_and_output.md#settings-in-a-file), all optional:

```toml
records = ["notes/*"]          # more docs that are records of the past
tests = ["checks/*"]           # more files that are tests, for `check --since` too
python-roots = ["lib"]         # folders imports start from, when __init__.py files do not say
index = ".atlasx/index.json"   # where the index is written
```

`exclude` leaves docs out of the atlas as it does out of `atlasx check`. `--index FILE` on any
command overrides `index`.
