# Releasing

<!-- atlasx: describes scripts/version.py .github/workflows/release.yml -->

## Version numbers

A version is YEAR.MONTH.PATCH, such as 2026.12.0. The month has no leading zero. PATCH counts the
releases already made that month, starting at 0. `scripts/version.py` works it out from the
`VERSION` file and the git tags:

- `VERSION` says `auto`: YEAR.MONTH is today's date, in UTC.
- `VERSION` says a YEAR.MONTH instead: that one is used.

Nobody types a version number. Each release makes a tag `v<version>`. Tags are never deleted or
moved, because PATCH is counted from them.

## Cutting a release

1. Make sure CI is green on `main`, and that `CHANGELOG.md` describes the changes under
   **Unreleased**. When the hook or [the guide to setting it up](../../01_guide/06_setting_it_up.md)
   changed, follow the guide word for word, with the built wheel in an environment of its own: in a new
   repository, and in a clone of an old one that has hooks already. Each place where you have to know
   more than it says is a fault, of the guide or of atlasx.
2. Open **Actions › Release › Run workflow**, on `main`.
3. The workflow:
   1. works out the version and writes it into the package;
   2. builds the wheel and the source archive, installs the wheel, and checks that
      `atlasx --version` prints the new version;
   3. creates the GitHub release and its tag, with the built files attached and notes generated
      from the merged changes;
   4. uploads the files to PyPI.
4. In `CHANGELOG.md`, rename **Unreleased** to the new version and date, and start a new empty
   **Unreleased** section. Move the action's pinned version in `README.md` and
   `docs/01_guide/02_continuous_integration.md`, and the pre-commit hook's `rev:` in
   `README.md`, to it in the same change: `tests/test_docs.py` fails until they match.
5. Add the release to the versions of the
   [Marketplace listing](https://github.com/marketplace/actions/atlasx-check): on the release's
   **Edit** page, **Publish this Action to the GitHub Marketplace** is already ticked; press
   **Update release**. A release the workflow makes is not added by itself, though the listing's
   *Use latest version* follows the newest release either way.

If the PyPI upload fails, the tag already exists, so the next release takes the next number. Fix
the cause, then edit the GitHub release to say that it was never published, or run the workflow
again for a new version.

## One-time setup

- **PyPI trusted publishing.** On pypi.org, under your account's *Publishing* page, add a pending
  publisher: project `atlasx`, this repository's owner and name, workflow `release.yml`,
  environment `pypi`. The workflow then publishes with no stored token.
- **The `pypi` environment.** In the repository's *Settings › Environments*, create `pypi`, limited
  to the `main` branch. Adding yourself as a required reviewer makes every upload wait for a click.
- **Private vulnerability reporting.** In *Settings › Security*, turn it on, so that
  `SECURITY.md`'s instructions work.
