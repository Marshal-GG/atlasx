# Working with this repository

atlasx finds references in Markdown docs to files that no longer exist. It uses only Python's
standard library, and it must never report a file that exists: a reference it cannot be sure of is
left alone.

| To change | Read first |
|---|---|
| What it reads or reports, in `src/atlasx/check.py` and `names.py`; what it asks git, in `git.py` | [How it works](docs/00_overview/01_how_it_works.md) |
| The command, its options and settings, in `src/atlasx/cli.py` | [Settings and output](docs/01_guide/01_settings_and_output.md) |
| The GitHub Action, `action.yml` | [Continuous integration](docs/01_guide/02_continuous_integration.md) |
| Pages and the code they describe, in `src/atlasx/pages.py`; what was wrong before a change, in `before.py` | [Pages and code](docs/01_guide/05_pages_and_code.md) |
| The commit hook, in `src/atlasx/hook.py`; the page that code could have, in `suggest.py` | [Set it up in a repository](docs/01_guide/06_setting_it_up.md) |
| The atlas, in `src/atlasx/atlas.py`, `questions.py` and `mcp.py` | [The atlas](docs/01_guide/03_the_atlas.md) and [its design](docs/10_planning/02_atlas_design.md) |
| How a language is read, in `src/atlasx/python.py`, `javascript.py` and the modules built on `scanner.py` | [Adding a language](docs/12_guidelines/01_development.md#adding-a-language) |

[The development guide](docs/12_guidelines/01_development.md) has the setup, the checks and the
rules for the code. Before you finish:

1. Add a test in `tests/` for each change, and for a new guard, a mutation in `seeitfail/` that the
   test catches.
2. Run `pytest`, `ruff check`, `ruff format --check` and `atlasx check`. With seeitfail installed
   in the same environment, run `seeitfail check` and `seeitfail run`.
3. Update the page in `docs/` that describes what you changed: `atlasx pages <file>` names it, and CI
   fails without it.

Never make a check pass by weakening a test or deleting a mutation, and never add a dependency.
