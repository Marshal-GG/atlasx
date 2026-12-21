# Development

## Setting up

You need Python 3.11 or newer, git, and [uv](https://docs.astral.sh/uv/) or pip.

```sh
uv venv
uv pip install -e . --group dev
```

With pip, `python -m pip install -e . --group dev` (pip 25.1 or newer).

A coding agent working here reads [AGENTS.md](../../AGENTS.md): what to read first, and what to run
before it finishes. `CLAUDE.md` points Claude Code at it.

## Checks

```sh
pytest                  # the tests
ruff check              # lint
ruff format --check     # formatting; `ruff format` fixes it
atlasx check            # atlasx's own docs
seeitfail check         # atlasx's mutations still match the code
seeitfail run           # and each is caught (a minute or two)
```

seeitfail is not one of atlasx's dependencies: install it into the same environment
(`uv pip install seeitfail`), so that the tests it runs use the Python that has atlasx. CI runs all
of these, and the tests on Linux, Windows and macOS.

## atlasx checks itself

`seeitfail/checks.txt` holds a mutation for each of atlasx's guards: each breaks one, and names the
test that must fail. When you add a guard, add its test, and a mutation that proves the test
catches it.

## The wiki

The [wiki](https://github.com/Marshal-GG/atlasx/wiki) is made from `docs/` by `scripts/wiki.py`,
and the Wiki workflow publishes it each time `docs/` changes on `main`. Change a page by changing
its file here: anything written in the wiki itself is replaced at the next publish.
`tests/test_wiki.py` builds it on every run, so a broken link, or a doc the index leaves out, fails
CI before it reaches the wiki.

## Rules for the code

- **No dependencies.** atlasx uses only the Python standard library, so it installs anywhere and
  never conflicts with the project it checks.
- **Never report a file that exists.** A wrong report teaches people to ignore the check. When
  atlasx cannot be sure what a reference means, it leaves it alone.
- **Read a link the way GitHub does** when someone clicks it.
- **Messages are for the person running the command.** Say what happened in plain words, in one
  line where you can.
- **Comments say why.** The code says what.

## Adding a kind of reference

Everything atlasx reads is in `src/atlasx/check.py`:

1. Find the references in `check_file`, which reads a file line by line after code blocks and the
   ignore marker are skipped.
2. Turn each into a path from the top of the repository with `_resolve`, which gives nothing for a
   path that leads out of the repository.
3. Report it with `add` when `tree.exists` says it is not there.
4. Add tests to `tests/test_check.py`, the examples it must leave alone included, and a mutation to
   `seeitfail/checks.txt`.
