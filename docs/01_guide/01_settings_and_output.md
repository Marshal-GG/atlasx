# Settings and output

<!-- atlasx: describes src/atlasx/cli.py src/atlasx/colour.py -->

## Options

| Option | What it does |
|---|---|
| `--root PATH` | The repository to check. Default: the current folder. |
| `--exclude GLOB` | Skip the Markdown files that match, at the top of the repository or in any folder. Give it more than once for more. |
| `--links-only` | Check links only, not paths written as code. |
| `--since REV` | Also report the functions, classes and settings that the code defined at `REV` and no longer defines, where a doc still names them in code (see [names](../00_overview/01_how_it_works.md#names-with---since)), and code that changed since `REV` without the page that describes it (see [pages](05_pages_and_code.md)). Needs a git repository. |
| `--staged` | The same for the commit being made: [what is staged](../00_overview/01_how_it_works.md#the-commit-being-made-with---staged), compared with the last commit. Not with `--since`. |
| `--message FILE` | With `--staged`, the file that holds the commit's message, which can say [why no page needs a change](05_pages_and_code.md#when-a-page-needs-no-change). |
| `--pages` | Also report code that no page describes. |
| `--new-only` | With `--since` or `--staged`, leave out [what was wrong before the change](05_pages_and_code.md#in-a-repository-with-old-faults). |
| `--names-exclude GLOB` | With `--since` or `--staged`, check no names in the Markdown files that match; their paths are still checked. Give it more than once for more. |
| `--json` | Print the findings as JSON. |
| `--format FORMAT` | `text`, the default, `github` or `gitlab`: see [the formats](#the-formats). Not with `--json`. |

`atlasx --version` prints the version, and `atlasx check --help` the options.

## Settings in a file

To use the same settings in local runs and in CI, put them in a file named `atlasx.toml` at the top
of the repository being checked:

```toml
exclude = ["drafts/*", "notes/*"]
links-only = true
names-exclude = ["docs/decisions/*"]
pages = true
```

A repository with a `pyproject.toml` can keep them there instead, in a `[tool.atlasx]` table. With
settings in both, atlasx stops and says so. The file is UTF-8 text; one written by PowerShell's `>`,
which puts a mark at its start or writes UTF-16, is read as well.

All of them are optional. Each `--exclude` adds a glob to these and to the built-in ones, and either
`--links-only` or `links-only = true` checks links only. A repository with neither file uses the
built-in settings alone.

`--since` has no setting, as the revision changes from run to run. It reads the docs the excludes
leave, and checks names even with `links-only`, which is about paths. `names-exclude` leaves a doc
out of the names check only: its paths are still checked. Each `--names-exclude` adds a glob to it.
Changelogs, release notes, and migration and upgrade guides are always left out of the names check,
as [How it works](../00_overview/01_how_it_works.md#records-of-the-past) says.

`records` names docs that are records of the past, such as minutes or reports: only their links are
checked, as they name files and code that have gone since, on purpose.

A glob matches from the top of the repository, and also from any folder: `drafts/*` skips the files
in a `drafts` folder wherever it is. Letter case counts.

`path-roots` and `other-repositories` say where else a path may be: see
[below](#paths-that-are-somewhere-else).

`new-only = true` is `--new-only` for each `--since` and `--staged`; a plain `atlasx check` still
lists everything.

`pages`, `pages-exclude`, `code` and `tests` say which code needs a page: see
[pages and code](05_pages_and_code.md#settings). `records`, `tests`, `python-roots` and `index` are the
atlas's: see [the atlas](03_the_atlas.md#settings). `tests` counts for `--since` too, which reports what
only a test defined in the docs beside that test alone.

### Paths that are somewhere else

A path written as code is looked for from the top of the repository and from the doc's own folder.
Two settings name other places. Both are for paths written as code: a link has to work where people
click it.

`path-roots` names folders of the repository that a path may start from. It is for docs that give
the commands of an app as they are run in its folder, such as `node scripts/stage.js` for
`desktop/scripts/stage.js`:

```toml
path-roots = ["desktop"]
```

`other-repositories` names the repositories your docs speak of, each with its folder from the top of
this one:

```toml
[other-repositories]
Till = "../till"
```

A path is then looked for in that folder too when its paragraph, list item or table row names the
repository, in capitals or not, as in "Till has the same in `apps/desk/main.py`". One that is in
neither is reported, with the name, unless the name is there in small letters alone: "wait till" says
nothing of Till. Where that folder is not there, as on a CI machine that has only this repository, its
paths are not looked for, and a line says how many there were.

## The formats

**Text**, the default: one line for each reference to a missing file, then a line that counts them.

```text
README.md:5: src/refunds.py does not exist
1 reference to a missing file in 1 of 3 Markdown files
```

When git saw the file move, the line says [where it is
now](../00_overview/01_how_it_works.md#where-a-missing-file-went):

```text
README.md:5: src/refunds.py does not exist (now src/payments.py)
```

With `--since`, a name that went has its own line, after any path on the same line, and the count
names both:

```text
README.md:5: src/refunds.py does not exist
docs/guide.md:12: refund is no longer defined (it was in shop/app.py)
1 reference to a missing file and 1 reference to a removed name in 2 of 3 Markdown files
```

With `--staged`, a file that is on your disk and was not added is named so:

```text
docs/guide.md:9: src/shop/export.py is not in this commit: it was not added
```

With `--new-only`, a line counts what was there before and is not listed:

```text
No references to missing files or removed names in 2 Markdown files
3 more were there before this change: atlasx check lists them
```

Only the docs that the change can have broken are read, and when there is none, the line is
`No Markdown file changed`.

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
To leave a file out of the check: --exclude FILE, or exclude in the settings
```

What is found about [pages](05_pages_and_code.md) has lines of its own, and a count of its own:

```text
docs/refunds.md:3: src/shop/refunds.py changed, and this page did not
src/shop/tax.py:1: no page describes this file
No references to missing files or removed names in 3 Markdown files
1 file changed and its page did not
1 of 4 code files has no page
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

`kind` is `link` for a Markdown link, and `code` for a path written as code. When git saw the file
move, `moved_to` is the path it has now. With `--since`, a name that went is an object of its own,
with `kind` `name`, the name as the doc writes it, and `was_in`, the file that defined it:

```json
[
  {"doc": "docs/guide.md", "line": 12, "target": "refund", "kind": "name", "was_in": "shop/app.py"}
]
```

Code without its page is an object for each file, with `kind` `unchanged` when the page `doc` did not
change with it, and `also`, the other pages that describe it; or with `kind` `undescribed` when no
page describes it, and the file itself as `doc`. A path that a page says it describes, and that is
not there, has `kind` `describes`.

```json
[
  {"doc": "docs/refunds.md", "line": 3, "target": "src/shop/refunds.py", "kind": "unchanged", "also": []}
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

**GitLab**, with `--format gitlab`: a
[Code Quality report](https://docs.gitlab.com/ci/testing/code_quality/), a JSON list with one object
for each line of the text output, or `[]` when there is none. GitLab shows them on the merge request
when [the job keeps the report](02_continuous_integration.md#gitlab-ci). The lines that count go to
standard error, so that the report can be written to a file.

```json
[
  {
    "description": "src/refunds.py does not exist",
    "check_name": "atlasx-code",
    "fingerprint": "01dd216e85ea66fac0da220c39f786f459ad8cef68acd442a32a054334ed952c",
    "severity": "major",
    "location": {"path": "README.md", "lines": {"begin": 5}}
  }
]
```

`check_name` is `atlasx-` and the `kind` above. The fingerprint stays the same when only the line or the
words change, so GitLab knows an old finding from a new one.

With `--root` in a folder of the repository, the files in both formats are named from the top of the
repository, as GitHub and GitLab know them.

## The exit status

| Status | When |
|---|---|
| 0 | Nothing was found |
| 1 | At least one reference to a missing file; with `--since` or `--staged`, a name that went, or code that changed without its page; with `--pages`, code that no page describes |
| 2 | Nothing was checked: an option is wrong, or `--json` was given with `--format github` or `gitlab`; `--root` is not a folder; the settings are not valid, because the file is not TOML, it holds an unknown setting, a value is of the wrong type, or both files have settings; or `--since` or `--staged` was given outside a git repository, with a revision git does not know, or with one that shares no history with `HEAD` in this clone |
