---
name: atlasx
description: Find and fix the links and file paths in a repository's Markdown docs that point at files that no longer exist. Use after renaming, moving or deleting files, after writing or editing docs, and before a commit that does either.
license: Apache-2.0
---

# Keeping docs pointing at files that exist

`atlasx check` lists every link, and every path written as code, in a repository's Markdown files
that names a file that is not there. Install it with `pipx install atlasx` or
`uv tool install atlasx`, or run it once with `pipx run atlasx check`. It needs Python 3.11 or newer.

## The loop

1. From the top of the repository, run `atlasx check`. It prints one line for each finding: the doc
   and its line, then the missing path, both from the top of the repository.

   ```text
   docs/guide.md:3: src/refunds.py does not exist
   ```

   Add `--json` for output to parse.
2. Before you change the doc, find out where the file went. The last commit that touched the path
   says:

   ```sh
   git log -1 --format=%h -- <path>
   git show --name-status -M --format= <that commit>
   ```

   A line such as `R100 <path> <new path>` means it moved: point the doc at the new path. A line
   `D <path>` means it was deleted: name what replaced it, or take the sentence out. If the first
   command prints nothing, git never had the file, and the doc was wrong from the start.
3. Fix the doc. Bring the file back only when the doc is right and the deletion was the mistake.
4. Run `atlasx check` again, until it prints `No references to missing files`.

Never make a finding go away by deleting the reference with nothing in its place. A path that is an
example, meant not to exist, goes in a code block, or on a line with `<!-- atlasx: ignore -->`.

## What it reads

- Links, images and reference definitions, from the doc's folder, or from the top of the
  repository when the target starts with `/`.
- Paths written as code, when they start with a folder at the top of the repository, or with `./`
  or `../`, which are read from the doc's folder.
- In docs that become a website, a link to the address of a page, such as `/guide/setup` for
  `guide/setup.md`, counts as present when the page is there. A link that names a file by its
  ending, such as `setup.md`, is that file, as on GitHub.
- In a git repository, letter case counts, as on Linux and on GitHub, even where the disk ignores
  it: fix a finding's case rather than calling it a false report.
- It leaves alone code blocks, web links, anchors, patterns such as `*.md`, changelogs, folders
  named `archive` or `logs`, and paths git ignores, such as build output.

## Settings

The same settings for every run, CI included, go in the checked repository's `pyproject.toml`:

```toml
[tool.atlasx]
exclude = ["drafts/*"]
links-only = true
```

`--exclude GLOB` adds to them, and `--links-only` checks links only. The exit status is 0 when
nothing is missing, 1 when something is, and 2 when nothing was checked, such as after a wrong
option or setting.

The full documentation: https://github.com/Marshal-GG/atlasx/blob/main/docs/README.md
