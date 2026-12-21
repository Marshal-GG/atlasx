# Continuous integration

atlasx exits with status 1 when it finds a reference to a missing file, so a CI job that runs it
fails until the doc is fixed or the file is back.

## GitHub Actions

```yaml
jobs:
  docs:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: Marshal-GG/atlasx@v2026.12.8
```

Each reference to a missing file shows as an annotation on its line of the pull request.

| Input | Default | What it is |
|---|---|---|
| `root` | `.` | The repository to check |
| `exclude` | none | Markdown files to skip, as globs separated by spaces, such as `drafts/* notes/*` |
| `links-only` | `false` | `true` to check links only, not paths written as code |
| `version` | the action's own | The atlasx version to install from PyPI |
| `names` | `false` | `true` to also report the functions, classes and settings that the change removed while a doc still names them |

The settings in the repository's `pyproject.toml` apply as well.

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
checked. Pinned to a version too old for `--since`, the action stops with status 2.

Pinned to a release, such as `v2026.12.5`, the action installs that release from PyPI. Pinned to a
branch or a commit, it runs the code that came with it. It installs atlasx with pipx, which
GitHub's runners already have.

## Any other CI

```sh
pipx run atlasx check
```

Or install it with `pip install atlasx`, then run `atlasx check`. In a GitHub Actions job of your
own, `atlasx check --format github` shows each finding on the pull request.
