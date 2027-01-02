<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Marshal-GG/atlasx/main/docs/assets/banner-dark.png">
    <img alt="atlasx" src="https://raw.githubusercontent.com/Marshal-GG/atlasx/main/docs/assets/banner-light.png" width="520">
  </picture>
</h1>

<p align="center">Find references in your docs to files that no longer exist.</p>

<h3 align="center">Rename a file. The build stays green.<br>The docs still point at the old one.</h3>

<p align="center">
  <img alt="atlasx finds nothing missing. Then src/refunds.py is renamed, and it lists the two docs that still name it." src="https://raw.githubusercontent.com/Marshal-GG/atlasx/main/docs/assets/demo.gif">
</p>

<p align="center">
  A moved file breaks no build and fails no test, so nobody notices that the README<br>
  still names it. atlasx reads your Markdown and lists every path that is gone.
</p>

<p align="center">
  <a href="https://pypi.org/project/atlasx/"><img alt="PyPI" src="https://img.shields.io/pypi/v/atlasx?cacheSeconds=3600"></a>
  <a href="https://pypi.org/project/atlasx/"><img alt="Python" src="https://img.shields.io/pypi/pyversions/atlasx?cacheSeconds=3600"></a>
  <a href="https://github.com/Marshal-GG/atlasx/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/Marshal-GG/atlasx/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/Marshal-GG/atlasx/blob/main/LICENSE"><img alt="Licence" src="https://img.shields.io/pypi/l/atlasx?cacheSeconds=3600"></a>
</p>

```sh
pipx install atlasx
```

Python 3.11 or newer, and nothing else to install. `uv tool install atlasx` and
`pip install atlasx` work too.

## Why you'll want it

- **Docs go stale without a sound.** A renamed file breaks no build, so the guide that names it
  stays wrong until someone follows it.
- **Links and paths written as code.** It checks `[the guide](docs/guide.md)` and `app/main.py:42`
  alike.
- **Quiet about examples.** Web links, code blocks, build output, changelogs and archives are left
  alone, and one marker keeps an example line out.
- **Keeps a page with its code.** A page says which code it describes, and atlasx reports code that
  changed without it.
- **Made for CI.** It exits with status 1 when it finds something.
- **Made for docs written with AI.** An agent writes paths into docs from memory. atlasx checks
  that each one exists.
- **Nothing to set up.** No config file needed and no dependencies: run it at the top of a
  repository.

## Try it in a minute

At the top of a repository whose docs name its files:

```sh
atlasx check
```

```text
README.md:5: src/refunds.py does not exist
docs/guide.md:3: src/refunds.py does not exist
2 references to missing files in 2 of 3 Markdown files
```

Each line names the Markdown file and the line, then the missing path, both relative to the top of
the repository. When git saw the file move, the line also says where it is now:
`(now src/payments.py)`. Fix the doc or bring the file back, and run it again until it reads:

```text
No references to missing files in 3 Markdown files
```

## What it checks

It reads every Markdown file in the repository. In a git repository, those are the files git
tracks, and new files that `.gitignore` does not exclude. Outside one, they are every Markdown file
except those in hidden folders and folders such as `node_modules`, `dist` and `build`.

It checks two kinds of reference:

- **links** to files in the repository, such as `[the guide](docs/guide.md)`;
- **file paths written as code**, such as `app/main.py` or `app/main.py:42`, when the path starts
  with a top-level folder of the repository. Paths starting with `./` or `../` are checked from
  the document's folder, just like links. Paths that leave the repository are skipped.

It skips web links, anchors, code blocks, paths ignored by git (such as build output), changelogs,
logs and files in an `archive` folder.

In a git repository, letter case counts, as it does on Linux and on GitHub: a link to
`guide/setup.md` does not find `guide/Setup.md`.

To leave a line out of the check, such as one with an example path, add
`<!-- atlasx: ignore -->` to that line.

## Keep a page with its code

A page can say which code it describes, in a comment that does not show on it:

```md
<!-- atlasx: describes src/refunds.py src/ledger/ -->
```

Then atlasx reports code that changed without its page:

```sh
atlasx check --since main   # on this branch
atlasx check --staged       # in the commit you are making
atlasx hook                 # do that on each commit
atlasx pages                # which code has a page, and which has none
atlasx pages --suggest      # which page could describe the code that has none
atlasx stale                # the pages whose code changed after they did
```

```text
docs/refunds.md:3: src/refunds.py changed, and this page did not
```

When there is nothing to say, the commit says why in its message:
`Docs: none, only the formatting changed`.

[Set it up in a repository](https://github.com/Marshal-GG/atlasx/blob/main/docs/01_guide/06_setting_it_up.md)
goes through it step by step, in a new repository or an old one, with husky, lefthook, pre-commit or a
hook of your own. `atlasx hook --check ~/code/*` says which of your repositories check their commits.

## In CI

```yaml
- uses: Marshal-GG/atlasx@v2026.12.10
```

Each reference to a missing file shows as an annotation on its line of the pull request. The
inputs are `root`, `exclude` (globs separated by spaces), `links-only`, `version`, `names`
(`true` to report the names a change removed while a doc still names them), `pages` (`true` to report
code that changed without its page, or has none) and `new-only` (`true` to leave out what was wrong
before the change), and the repository's settings apply too. In
any other CI, run `pipx install atlasx`, then `atlasx check`; `--format github` prints the same
annotations for GitHub Actions, and `--format gitlab` a report that
[GitLab shows on the merge request](https://github.com/Marshal-GG/atlasx/blob/main/docs/01_guide/02_continuous_integration.md#gitlab-ci).

## As a pre-commit hook

With [pre-commit](https://pre-commit.com), add atlasx to `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/Marshal-GG/atlasx
    rev: v2026.12.10
    hooks:
      - id: atlasx
```

The hook checks the whole repository on every commit, also when no Markdown file changed, since
renaming a code file can break the docs that name it. A second hook, `id: atlasx-commit`, reads the
commit's message too, refuses code that changed without its page, and reports only what the commit
brings; install it with `pre-commit install --hook-type commit-msg`.

## With an AI model

Give your coding agent [the atlasx skill](https://github.com/Marshal-GG/atlasx/tree/main/skills/atlasx).
It follows the Agent Skills format, so you can copy its folder into your tool's folder of skills.
The agent then runs atlasx after it renames files or writes docs, finds where each missing file
went, and fixes the doc. It also asks which page describes the code it changes, and changes that
page with it.

## The atlas

atlasx also keeps a map of your code and docs, to ask before you change something. It reads Python,
JavaScript, TypeScript, Dart, Rust, Kotlin, Go, Swift, Java, C and C++:

```sh
atlasx find Ledger.balance        # where is it defined?
atlasx dependents ledger.report   # which files import it?
atlasx docs Ledger                # which docs mention it?
atlasx tests Ledger.balance       # which tests cover it?
atlasx duplicates                 # what is defined twice?
```

`atlasx mcp` answers the same questions for a coding agent, over MCP. See
[the atlas](https://github.com/Marshal-GG/atlasx/blob/main/docs/01_guide/03_the_atlas.md).

## Options

| Option | What it does |
|---|---|
| `--root PATH` | The repository to check. Default: the current folder. |
| `--exclude GLOB` | Skip matching Markdown files, at the top of the repository or in any folder. You can give it more than once. |
| `--links-only` | Check links only, not paths written as code. |
| `--since REV` | Also report the functions, classes and settings that the code defined at `REV` and no longer defines, where a doc still names them in code, such as `` `refund()` ``, and code that changed since `REV` without the page that describes it. |
| `--staged` | The same as `--since`, for what is staged. `--message FILE` gives it the commit's message. |
| `--new-only` | With `--since` or `--staged`, leave out what was wrong before the change. |
| `--pages` | Also report code that no page describes. |
| `--names-exclude GLOB` | With `--since` or `--staged`, check no names in matching Markdown files; their paths are still checked. Changelogs, release notes, and migration and upgrade guides are always left out of the names check. |
| `--json` | Print the findings as JSON instead. |
| `--format FORMAT` | `text` (the default); `github` for one `::error` annotation per finding, which GitHub Actions shows on the pull request; or `gitlab` for a Code Quality report, which GitLab shows on the merge request. Cannot be combined with `--json`. |

For example: `atlasx check --root ../website --exclude "drafts/*"`.

To share settings between local runs and CI, put them in `atlasx.toml` at the root of the repository
being checked (the folder selected by `--root`), or in a `[tool.atlasx]` table of its
`pyproject.toml`.

```toml
exclude = ["drafts/*", "notes/*"]
links-only = true
```

All settings are optional. Each `--exclude` adds a glob to the configured and built-in
exclusions. Either `--links-only` or `links-only = true` turns on link-only checks.
Invalid TOML, unknown settings and values of the wrong type cause
`atlasx check` to print an error and exit with status 2.

With `--json`, each finding is an object:

```json
[
  {"doc": "README.md", "line": 5, "target": "src/refunds.py", "kind": "code"}
]
```

`kind` is `link` for a Markdown link and `code` for a path written as code.

## Documentation

The [docs](https://github.com/Marshal-GG/atlasx/blob/main/docs/README.md) cover how it works,
every setting and output format, and running it in CI.

## Contributing

Found a problem, or a reference it should catch?
[Open an issue](https://github.com/Marshal-GG/atlasx/issues). The issues labelled
[good first issue](https://github.com/Marshal-GG/atlasx/labels/good%20first%20issue) are a
good place to start, and
[CONTRIBUTING.md](https://github.com/Marshal-GG/atlasx/blob/main/CONTRIBUTING.md) says how.

## Licence

Copyright 2026 MarshalX.
[Apache-2.0](https://github.com/Marshal-GG/atlasx/blob/main/LICENSE). Copies must keep the
[NOTICE](https://github.com/Marshal-GG/atlasx/blob/main/NOTICE) file, and the licence gives no
right to the name atlasx.
