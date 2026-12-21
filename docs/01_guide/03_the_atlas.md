# The atlas

A draft. The atlas is a map of your repository's Python code and Markdown docs, for you and for
your coding agent. It answers five questions before you change, delete or add code:

| Command | Answers |
|---|---|
| `atlasx find NAME` | Is it defined, and where? |
| `atlasx dependents NAME` | Which files import it, or import its module and use it? |
| `atlasx docs NAME` | Which docs mention it? |
| `atlasx tests NAME` | Which test files cover it, and how many tests each holds? |
| `atlasx duplicates [NAME]` | Which functions and classes are defined in more than one file? |

`NAME` can be a function, class, method or setting, such as `Ledger.balance` or `balance`; a
module, such as `ledger.report`; or a file's path, whole or its end, such as `ledger/export.py`.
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
word.

## The index, and keeping it fresh

The atlas lives in `.atlasx/index.json`, with a `.gitignore` beside it that keeps the folder out
of git. Every question brings it up to date first: it reads again only the files whose contents
changed, and drops those that went. So you never need to rebuild it, and an answer is always about
the files as they are. `atlasx index` does the same and says what it read; `atlasx index --check`
writes nothing and exits with 1 when the index on disk is out of date, if you commit it.

The same files always give the same index, byte for byte, on any computer.

## How it reads the code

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
- **Docs**: the paths in links and in code, and the dotted names in code, such as `Ledger.balance`
  or `` `summary()` ``. A method is mentioned only with its class; a class is mentioned by what
  belongs to it too. A file is mentioned by its path, or by its file name alone when no other file
  has that name. Fenced code and lines holding `atlasx: ignore` are skipped. Changelogs, release
  notes, migration and upgrade guides, logs and archives are records of the past: they are listed
  apart, as docs you are not meant to edit.
- **Duplicates**: functions and classes at the top of a module, in files that are not tests. One
  name defined twice in the same file, such as overloads, counts once.

## What it cannot see

- Code outside Python, and text outside Markdown.
- An import made at run time, with `importlib` or `__import__`, and a name reached through
  `getattr` with a name that is not written in the code.
- What depends on something through other code: ask again about each dependent.
- A test that reaches code through a fixture or a helper, rather than by importing it.
- A name in a doc's plain prose, or in a fenced code block.
- A file that cannot be read as Python: each answer names such files.

## Settings

In `[tool.atlasx]` of the repository's `pyproject.toml`, all optional:

```toml
[tool.atlasx]
records = ["notes/*"]          # more docs that are records of the past
tests = ["checks/*"]           # more files that are tests
python-roots = ["lib"]         # folders imports start from, when __init__.py files do not say
index = ".atlasx/index.json"   # where the index is written
```

`exclude` leaves docs out of the atlas as it does out of `atlasx check`. `--index FILE` on any
command overrides `index`.
