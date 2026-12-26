# Settings and output

## Options

| Option | What it does |
|---|---|
| `--root PATH` | The repository to check. Default: the current folder. |
| `--exclude GLOB` | Skip the Markdown files that match, at the top of the repository or in any folder. Give it more than once for more. |
| `--links-only` | Check links only, not paths written as code. |
| `--since REV` | Also report the functions, classes and settings that the Python, JavaScript or TypeScript code defined at `REV` and no longer defines, where a doc still names them in code: see [names](../00_overview/01_how_it_works.md#names-with---since). Needs a git repository. |
| `--names-exclude GLOB` | With `--since`, check no names in the Markdown files that match; their paths are still checked. Give it more than once for more. |
| `--json` | Print the findings as JSON. |
| `--format FORMAT` | `text`, the default, or `github`: see [the formats](#the-formats). Not with `--json`. |

`atlasx --version` prints the version, and `atlasx check --help` the options.

## Settings in pyproject.toml

To use the same settings in local runs and in CI, add a `[tool.atlasx]` table to the
`pyproject.toml` at the top of the repository being checked:

```toml
[tool.atlasx]
exclude = ["drafts/*", "notes/*"]
links-only = true
names-exclude = ["docs/decisions/*"]
```

All three are optional. Each `--exclude` adds a glob to these and to the built-in ones, and either
`--links-only` or `links-only = true` checks links only. A repository with no `pyproject.toml`, or
no `[tool.atlasx]` table in it, uses the built-in settings alone.

`--since` has no setting, as the revision changes from run to run. It reads the docs the excludes
leave, and checks names even with `links-only`, which is about paths. `names-exclude` leaves a doc
out of the names check only: its paths are still checked. Each `--names-exclude` adds a glob to it.
Changelogs, release notes, and migration and upgrade guides are always left out of the names check,
as [How it works](../00_overview/01_how_it_works.md#records-of-the-past) says.

A glob matches from the top of the repository, and also from any folder: `drafts/*` skips the files
in a `drafts` folder wherever it is. Letter case counts.

`records`, `tests`, `python-roots` and `index` are the atlas's settings: see
[the atlas](03_the_atlas.md#settings).

## The formats

**Text**, the default: one line for each reference to a missing file, then a line that counts them.

```text
README.md:5: src/refunds.py does not exist
1 reference to a missing file in 1 of 3 Markdown files
```

With `--since`, a name that went has its own line, after any path on the same line, and the count
names both:

```text
README.md:5: src/refunds.py does not exist
docs/guide.md:12: refund is no longer defined (it was in shop/app.py)
1 reference to a missing file and 1 reference to a removed name in 2 of 3 Markdown files
```

After more than 20 findings in more than one file, the files that hold the most come last, with a
way to leave them out. A first run often finds most of its reports in a file or two, such as one
that a build writes:

```text
64 references to missing files in 8 of 210 Markdown files

The files with the most:
  48  docs/built/options.md
   6  docs/guide.md
   4  CONTRIBUTING.md
   2  docs/install.md
   1  docs/faq.md
   3  in 3 other files
To leave a file out of the check: --exclude FILE, or exclude in pyproject.toml
```

In a terminal, the missing paths are drawn in colour; anywhere else the output is plain. Set
`NO_COLOR` or `FORCE_COLOR=0` to keep it plain, or `FORCE_COLOR` to ask for colour anywhere.
`TERM=dumb` keeps it plain too, unless `FORCE_COLOR` is set.

**JSON**, with `--json`: a list with one object for each finding, and nothing else.

```json
[
  {"doc": "README.md", "line": 5, "target": "src/refunds.py", "kind": "code"}
]
```

`kind` is `link` for a Markdown link, and `code` for a path written as code. With `--since`, a
name that went is an object of its own, with `kind` `name`, the name as the doc writes it, and
`was_in`, the file that defined it:

```json
[
  {"doc": "docs/guide.md", "line": 12, "target": "refund", "kind": "name", "was_in": "shop/app.py"}
]
```

**GitHub**, with `--format github`: one `::error` line for each finding, which GitHub Actions shows
on the pull request's line, then the line that counts them.

```text
::error file=README.md,line=5::src/refunds.py does not exist
1 reference to a missing file in 1 of 3 Markdown files
```

With `--since`, a name that went is an annotation too:
`::error file=docs/guide.md,line=12::refund is no longer defined (it was in shop/app.py)`.

## The exit status

| Status | When |
|---|---|
| 0 | No reference to a missing file |
| 1 | At least one, or, with `--since`, at least one name that went |
| 2 | Nothing was checked: an option is wrong, or `--json` was given with `--format github`; `--root` is not a folder; the settings in `pyproject.toml` are not valid, because it is not TOML, `[tool.atlasx]` holds an unknown setting, or a value is of the wrong type; or `--since` was given outside a git repository, with a revision git does not know, or with one that shares no history with `HEAD` in this clone |
