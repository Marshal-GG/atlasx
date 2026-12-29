# Changelog

Versions are YEAR.MONTH.PATCH, worked out from the `VERSION` file and the release tags.

## Unreleased

- A page can say which code it describes, in a comment such as
  `<!-- atlasx: describes src/app.py src/shop/ -->`. `atlasx check --since <rev>` then reports code
  that changed without its page, and `atlasx check --staged` does so for the commit being made. A
  commit whose docs need no change says why in its message: `Docs: none, <why>`.
- `atlasx check --staged` checks what the commit will hold, not what is on the disk: a page that was
  changed and not staged does not count, and a file that a page names and that was not added is
  reported. A merge answers only for what no branch in it had wrong, and `--amend` and `--fixup` count
  the page that changed in the commit they join.
- `atlasx pages` lists which page describes each code file, and the code no page describes, which
  `atlasx check --pages`, or `pages = true` in the settings, reports. `atlasx pages --suggest` names
  the page that speaks most of that code, as a comment to paste. `atlasx stale` lists the pages whose
  code has changed since they last did.
- The GitHub Action's `pages` input, and a `commit-msg` hook for pre-commit, `id: atlasx-commit`.
- `--new-only`, or `new-only = true` in the settings: with `--since` and `--staged`, only what the
  change brought is reported, and a line counts what was wrong before it. A repository with old
  faults can be checked from today on, and a commit in a large one takes a few seconds, as only the
  docs that changed are read when no file is gone. The GitHub Action has an input of that name.
- `atlasx hook` has git run the check on each commit. `atlasx hook --check <folder>...` says which
  repositories do, and for the others why not and what to do: also in a new clone, with husky, lefthook
  or pre-commit, and where one folder has the hooks of all repositories. `atlasx hook --try` runs the
  hook on a made-up commit that it has to refuse, and changes nothing.
- A guide, `docs/01_guide/06_setting_it_up.md`: how to set atlasx up in a new repository or an old one,
  and what each way of making a commit does.
- A folder that only a build makes, such as `web/dist`, is no longer reported when `.gitignore`
  names it as a folder, `dist/`, and the doc writes it without the slash.
- In the docs that the `records` setting names, only links are checked: a record of the past names
  files and code that have gone since. Until now the setting was the atlas's alone.
- The settings can be in a file of their own, `atlasx.toml`, for a repository without a
  `pyproject.toml`. One that PowerShell wrote, with a mark at its start, is read too.
- The setting `path-roots` names folders that the paths in the docs may start from, such as that of
  an app whose commands the docs give as they are run there.
- The setting `other-repositories` names the repositories the docs speak of. A path in a paragraph
  that names one of them is looked for there too.
- JavaScript and TypeScript, beside Python, in the atlas and in `atlasx check --since`: functions,
  classes with their methods, exported constants, interfaces, types and enums, in `.js`, `.mjs`,
  `.cjs`, `.jsx`, `.ts`, `.mts`, `.cts` and `.tsx` files. The atlas follows their imports, also
  through `index` files, `paths` in `tsconfig.json` and the packages of a workspace, and counts the
  tests that import a file or a name. With `--since`, a name from these files is reported only when
  its word is nowhere in the repository any more, except in Markdown files, `.mdx` pages and
  comments.
- Dart, in the atlas and in `atlasx check --since`, with its packages, exports and parts. See
  `docs/01_guide/04_languages.md`.
- Rust, in the atlas and in `atlasx check --since`, with the modules of a crate, the crates of a
  workspace, and the tests written beside the code.
- Kotlin, in the atlas and in `atlasx check --since`, by package, so that files which see each other
  without an import are known to depend on each other.
- Go, in the atlas and in `atlasx check --since`, by package and by the path of its `go.mod`.
- Swift, in the atlas and in `atlasx check --since`, by the modules that `Package.swift` lists or
  that files import, with what extensions add.
- Java, in the atlas and in `atlasx check --since`, by package, with static imports.
- C and C++, in the atlas and in `atlasx check --since`: a name leads over what a file includes to
  the file that defines it.
- The first index of a large repository is made by several processes at once, one for each core and
  sixteen at most. What it holds is the same, byte for byte.
- A doc may write `Ledger::post`, `Ledger#post` or `ledger!` for what the languages that atlasx
  reads besides Python and JavaScript define.
- With `--since`, a name that went from Python code and that JavaScript or TypeScript code defines
  now is not reported.
- With `--since`, a method such as `Ledger.post` is also reported when its class went and another
  class has a `post`, in Python, JavaScript and TypeScript.
- `atlasx dependents` and `atlasx tests` of a method or a field name the files that use one called
  that without naming its class, when nothing else is called so: they may depend on it too.
- With `--since`, a name that only a test, test data or an example defined is reported only in the
  docs beside that code, and no longer in every doc that writes the same word.
- With `--since`, your own git settings for `git grep`, such as `grep.lineNumber`, no longer change
  what is reported.
- With `--since`, lists of breaking changes, notes in `.changeset`, and changelogs and release notes
  with more in their file name, such as `release-notes-js.md`, count as docs about the past.
- Docs that become a website: a link to a page by its address, such as `/guide/setup`, `setup` or
  `setup.html` for `setup.md`, or to a file in `public` or `static`, is not reported when the page or
  file is there. Links in a README, in a doc at the top of the repository and in `.github` are read
  as GitHub reads them, as before.
- Paths written as code that name no file on purpose are not reported: a command such as
  `./configure`, a part that stands for a name of your own, such as `foo` or `YYYY`, git's own files
  in `.git`, and what a changelog or release notes name.
- A path written as code is also looked for from the folders between the doc's own and the top of
  the repository, as a project inside the repository writes its paths.
- Code blocks are skipped however far they are indented, and one in a list ends where the list does.
- Markdown that tests read, such as that in `testdata`, is not checked, except a README.
- After more than 20 findings, `atlasx check` lists the files that hold the most.

## 2026.12.9 (2026-12-21)

- The atlas, a map of your Python code and Markdown docs: `atlasx find`, `dependents`, `docs`,
  `tests` and `duplicates` say where a name is defined, which files depend on it, which docs
  mention it, which tests cover it, and what is defined twice. `atlasx mcp` answers the same
  questions over MCP, for a coding agent. The map is kept in `.atlasx/index.json` and brought up
  to date before every answer; `atlasx index` writes it on its own. New settings in
  `[tool.atlasx]`: `records`, `tests`, `python-roots` and `index`.

## 2026.12.8 (2026-12-21)

- The `src` and `href` of HTML written in Markdown, such as `<img src="docs/assets/banner-light.png">`,
  and the first image of a `srcset`, are checked as links are; HTML in code blocks and code spans is
  left alone (#17).

## 2026.12.7 (2026-12-21)

- `atlasx check --since <rev>` also reports the functions, classes and settings that your Python
  code defined at `<rev>` and no longer defines, wherever a doc still names them in code, such as
  `` `refund()` `` or `` `Ledger.post` ``. A name that moved to another file is not reported.
  Without `--since`, atlasx checks paths only, as before.
- With `--since`, docs about the past, such as changelogs, release notes, and migration and
  upgrade guides, are not checked for names, as they name removed code on purpose; their paths
  still are. `names-exclude` in `[tool.atlasx]`, or `--names-exclude`, leaves any other doc out of
  the names check.
- The GitHub Action's `names` input, `true` to check names on a pull request against its base,
  and on a push against the commit it started from; check out with `fetch-depth: 0`.

## 2026.12.6 (2026-12-20)

- atlasx runs as a [pre-commit](https://pre-commit.com) hook, `id: atlasx`, on the whole
  repository on every commit (#16).
- A link whose text wraps onto the next line of a paragraph, such as `[development` then
  `guide](docs/guide.md)`, is checked, and reported on the line that holds its target (#15).

## 2026.12.5 (2026-12-20)

- In a git repository, a link or path whose letter case differs from the file's is reported on
  Windows and macOS too, as it always was on Linux and GitHub (#13).
- A path written as code that starts with `./` or `../` is checked from the doc's own folder, as a
  link is, so `./images/plan.png` in `docs/guide.md` means `docs/images/plan.png`; one that leaves
  the repository is skipped (#10).

## 2026.12.4 (2026-12-20)

- A footnote such as `[^1]: Some text.` is no longer read as a link to a file named `Some`;
  a link written inside a footnote is still checked.

## 2026.12.3 (2026-12-20)

- `[tool.atlasx]` in the checked repository's `pyproject.toml` sets `exclude` and `links-only`
  for every run, CI's included; each `--exclude` adds to it (#8).
- `atlasx check --format github` prints each finding as a GitHub Actions annotation, which shows
  on the pull request's line (#9).
- The GitHub Action prints its findings that way.  Pinned to a release, it runs that release;
  otherwise it runs the code it came with, so this repository's CI tests the commit it runs on.

## 2026.12.2 (2026-12-19)

- The action is named `atlasx check`: the GitHub Marketplace needs a name no GitHub account
  already has.

## 2026.12.1 (2026-12-19)

- A GitHub Action, `uses: Marshal-GG/atlasx@<version>`, runs `atlasx check`, with
  `root`, `exclude` and `links-only` as inputs.

## 2026.12.0 (2026-12-19)

- First release. `atlasx check` lists the links and file paths in Markdown files that point at
  files which no longer exist, and exits with 1 when it finds one.
