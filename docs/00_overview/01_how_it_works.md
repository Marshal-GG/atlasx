# How it works

`atlasx check` reads the Markdown files of a repository, finds every reference to a file in them,
and reports each one that points at a file that is not there. It changes nothing, and runs no code
from the repository.

## The files it reads

- **In a git repository:** the Markdown files git tracks, and new ones that `.gitignore` does not
  exclude. A file deleted but not yet committed is not read.
- **Anywhere else:** every Markdown file, except those in hidden folders and in `node_modules`,
  `venv`, `dist`, `build`, `__pycache__` and `site-packages`.

A Markdown file is one whose name ends in `.md` or `.markdown`. Docs that record the past, where a
path to a deleted file is expected, are always skipped: `CHANGELOG.md`, `CHANGES.md`, `HISTORY.md`,
`RELEASES.md`, `AGENT_LOG.md`, and everything in a folder named `archive`, `archived` or `logs`.
[Settings](../01_guide/01_settings_and_output.md) can skip more.

## Reading a file

Each file is read line by line:

1. **Code blocks are skipped**, from an opening fence of three or more backticks or tildes to the
   fence that closes it.
2. **A line holding `atlasx: ignore` is skipped.** Write it as an HTML comment, which does not show
   on the page: `<!-- atlasx: ignore -->`.
3. **Links are read:** `[text](target)`, images, and reference definitions such as `[guide]: target`
   at the start of a line. A link whose text wraps onto the next line of a paragraph is read too,
   on the line that holds its target.
4. **Paths written as code are read:** text between backticks that looks like a path, such as
   `app/main.py`.

A file that is not UTF-8 is skipped.

## Where a reference points

A link is read the way GitHub reads it when you click it: from the folder of the file it is in, or
from the top of the repository when it starts with `/`. Its anchor (`#install`) and query are not
part of the path, and escapes such as `%20` are decoded.

A path written as code is looked for from the top of the repository and from the file's folder,
and only from the file's folder when it starts with `./` or `../`. A line number after it, such as
`:42` or `#L10-L20`, is not part of the path.

## Deciding that a file exists

In a git repository, atlasx first looks in git's list of files and folders, which is fast. A path
not on that list is then looked for on the disk, so a file git ignores, such as build output,
counts as present. A missing path that git ignores is not reported either: a doc may name a file
that only a build makes.

Letter case counts, as it does on Linux and on GitHub: a path that git lists only in another case
is missing, even on Windows or macOS, whose disks would find it.

Anywhere else, each path is looked for on the disk.

## What it leaves alone

Each of these could look like a missing file without being one, so atlasx does not report it:

- web links, `mailto:` and other links with a scheme, and links to an anchor on the same page;
- a link whose target is a pattern, such as `docs/*.md`, or a template, such as `{name}.md`;
- link syntax written as code, which is an example of a link, not a link;
- a link or a path that leads out of the repository;
- a path written as code whose first folder is not a folder at the top of the repository, such as
  `path/to/file.py` in an example;
- a path written as code with a part made only of dots, such as `src/.../app.py`, which stands for
  a shortened path;
- a name such as `internal/layout.AppID`, which names something inside `internal/layout`: it counts
  as present when `internal/layout` exists;
- a footnote, such as `[^1]: Some text.`

## The result

Each reference to a missing file is one line: the Markdown file, the line number, and the missing
path, all relative to the top of the repository. A last line counts them. The exit status is 1
when anything is missing; [settings and output](../01_guide/01_settings_and_output.md) has the
other formats and statuses.
