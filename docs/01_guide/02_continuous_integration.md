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
      - uses: Marshal-GG/atlasx@v2026.12.6
```

Each reference to a missing file shows as an annotation on its line of the pull request.

| Input | Default | What it is |
|---|---|---|
| `root` | `.` | The repository to check |
| `exclude` | none | Markdown files to skip, as globs separated by spaces, such as `drafts/* notes/*` |
| `links-only` | `false` | `true` to check links only, not paths written as code |
| `version` | the action's own | The atlasx version to install from PyPI |

The settings in the repository's `pyproject.toml` apply as well.

Pinned to a release, such as `v2026.12.5`, the action installs that release from PyPI. Pinned to a
branch or a commit, it runs the code that came with it. It installs atlasx with pipx, which
GitHub's runners already have.

## Any other CI

```sh
pipx run atlasx check
```

Or install it with `pip install atlasx`, then run `atlasx check`. In a GitHub Actions job of your
own, `atlasx check --format github` shows each finding on the pull request.
