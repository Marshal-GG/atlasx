# Continuous integration

<!-- atlasx: describes action.yml .pre-commit-hooks.yaml -->

atlasx exits with status 1 when it finds a reference to a missing file, so a CI job that runs it
fails until the doc is fixed or the file is back.

## GitHub Actions

```yaml
jobs:
  docs:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: Marshal-GG/atlasx@v2026.12.10
```

Each reference to a missing file shows as an annotation on its line of the pull request.

| Input | Default | What it is |
|---|---|---|
| `root` | `.` | The repository to check |
| `exclude` | none | Markdown files to skip, as globs separated by spaces, such as `drafts/* notes/*` |
| `links-only` | `false` | `true` to check links only, not paths written as code |
| `version` | the action's own | The atlasx version to install from PyPI |
| `names` | `false` | `true` to also report the functions, classes and settings that the change removed while a doc still names them |
| `pages` | `false` | `true` to also report code that changed without the page that describes it, code that no page describes, and what `names` reports |
| `new-only` | `false` | With `names` or `pages`, `true` to leave out what was wrong before the change |

The settings in the repository's `atlasx.toml` or `pyproject.toml` apply as well.

### Names

With `names: true`, the action passes `--since` the code before the change: on a pull request,
the pull request's base commit, and on a push, the commit the branch was at before the push. Both
need the history, so check out with `fetch-depth: 0`:

```yaml
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0
      - uses: Marshal-GG/atlasx@<version>
        with:
          names: true
```

On a pull request whose base is not in the clone, the action stops with status 2 and says so. A
push that made a new branch, a push whose starting commit is not in the clone (as after a
force-push), and any other event run the check of paths alone, and say that names were not
compared. Pinned to a version too old for `--since`, the action stops with status 2.

### Pages

`pages: true` compares with the code before the change in the same way, and needs the same history. It
reports code that changed without [the page that describes it](05_pages_and_code.md), and code that no
page describes; `pages-exclude` in the settings names code that needs none. A commit that says why its
docs need no change shows as a notice.

It sees what no hook on a machine can: commits that git
[runs no hook for](06_setting_it_up.md#what-each-way-of-making-a-commit-does), such as those of a
rebase, commits made on GitHub, and those from a clone without the hook.

```yaml
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0
      - uses: Marshal-GG/atlasx@<version>
        with:
          names: true
          pages: true
```

### A repository with old faults

With `new-only: true` beside `names` or `pages`, the action reports only
[what the change brought](05_pages_and_code.md#in-a-repository-with-old-faults), so a pull request is
not red for what others left behind. Where there is no change to compare with, everything is reported.

Pinned to a release, such as `v2026.12.5`, the action installs that release from PyPI. Pinned to a
branch or a commit, it runs the code that came with it. It installs atlasx with pipx, which
GitHub's runners already have.

## GitLab CI

With `--format gitlab`, atlasx prints a Code Quality report. Let the job keep it, and GitLab shows each
finding on the merge request:

```yaml
docs:
  image: python:3.12
  script:
    - pip install atlasx
    - atlasx check --format gitlab > gl-code-quality-report.json
  artifacts:
    reports:
      codequality: gl-code-quality-report.json
```

When something is found the job fails, and GitLab keeps the report all the same. GitLab compares it
with the report of the target branch to tell what is new, so let the job run there too. The line that
counts the findings is in the job's log.

## Any other CI

```sh
pipx run atlasx check
```

Or install it with `pip install atlasx`, then run `atlasx check`. In a GitHub Actions job of your
own, `atlasx check --format github` shows each finding on the pull request.
