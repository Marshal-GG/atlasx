# The atlas design

A draft. It says what `atlasx index` and the questions answer, and why they are built this way.

## What the atlas is for

Before you change or delete something, or write something that may already exist, you want five
answers that reading one file cannot give:

1. Is this name defined anywhere, and where?
2. What depends on it?
3. Which docs mention it?
4. Which tests cover it?
5. What is defined more than once?

The atlas answers them from one file, on the command line and over MCP, for the Python code and the
Markdown docs of a repository. It is a map, not a check: it never fails a build.

## What the index holds

One entry for each Python file and each Markdown file, keyed by its path from the root, and nothing
that comes from anywhere but the file's own bytes:

- **A Python file**: the functions, classes, methods and settings it defines, each with its line;
  every import, including those inside functions, with its line, its level (for `from . import x`),
  the names it imports and what the code calls each; the names its code uses, dotted ones such as
  `core.Ledger` included; and what its `__all__` lists. Read with `ast` from the standard library.
  A file that cannot be read as Python is kept, with the reason, so that a question can say it was
  not read.
- **A Markdown file**: the paths it cites in links and in code, with their lines, and the names it
  cites in code, such as `Tree.exists` or `check()`. Fenced code and lines holding
  `atlasx: ignore` are skipped, as `atlasx check` skips them.
- **Each file's SHA-1**, so that a file whose bytes are the same is never read twice.

What depends on the other files is worked out when a question is asked, not stored: which folder a
module is imported from, whether a file is a test, and whether a doc is a record of the past. So a
change of settings never leaves the index wrong.

## Its format, and where it is written

JSON, in `.atlasx/index.json` under the root, with a `.gitignore` beside it that keeps the folder out
of git. Keys are sorted and nothing in it depends on the time or the machine, so the same files give
the same bytes on every computer. `index` in `[tool.atlasx]`, or `--index`, writes it elsewhere.

## How it is kept fresh

Every question refreshes the index before it answers: it lists the files, hashes each one, reads
again only those whose hash changed, drops those that went, and writes the index back if anything
moved. So an answer never comes from an index older than the files, and you never have to remember
to rebuild it. `atlasx index` does the same and prints what it found; `atlasx index --check` exits 1
when the index on disk is out of date, for anyone who commits it.

## How a question is answered

- **Modules.** A file's module is its path from the first folder above it that is not a package
  (a folder without `__init__.py`): the file `core.py` in a folder `pkg` that has one, inside `src`
  that has none, is `pkg.core`. An import is matched to a file from the importing file's own import
  folder, then from every other import folder, but only when one of them alone has it: an import
  two files could satisfy is left unmatched, because a wrong edge is worse than a missing one. A
  module of the standard library is looked for only in the importer's own folder. `from pkg import
  core` is an import of `pkg.core` when `core` is a module.
- **Names.** `find` matches a definition by its last part, or by a longer dotted name such as
  `Tree.exists` or `pkg.core.Tree`, a module by its name, and a file by its path or the end of it,
  and offers close names when nothing matches.
- **Dependents.** For a module or file: every file that imports it. For a name: every file that
  imports the name, or imports its module and uses the name through it (`core.Tree`), from its own
  module or from one that imported it first, such as a package's `__init__.py`; `import *` takes
  what `__all__` lists. For a method, the file must use the method's name too.
- **Docs.** A doc mentions a file when it cites its path, or its file name in code when no other
  file has that name; it mentions a name when it cites it in code, alone or as part of a dotted
  name. Live docs and records of the past are listed apart.
- **Tests.** The test files that import the module, and for a name, use it, with how many tests
  each holds.
- **Defined twice.** Functions and classes whose name is defined in more than one file that is not
  a test. It is a question to look at, not a fault.

## What replaces a hard-coded list

| What could be fixed in code | Here it is |
|---|---|
| Where the Python packages are | Found from `__init__.py`, or `python-roots` in `[tool.atlasx]` |
| Which docs are read | Every Markdown file git tracks or would add, less `exclude` |
| Which docs are records, never to edit | Changelogs, release notes, migration and upgrade guides, logs and archives, as the names check has them, and `records` |
| Which files are tests | Files under a `test` or `tests` folder, `test_*.py`, `*_test.py` and `conftest.py`, or `tests` |
| Where the index is written | `.atlasx/index.json`, or `index` |

## What it leaves out

Languages other than Python, routes, database migrations, design tokens and anything else that is
one project's own; a count of how big the index must be before it is trusted, which can only be
set for one repository; and any value a constant holds, so the index can never carry a secret.
