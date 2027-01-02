---
name: atlasx
description: Keep a repository's Markdown docs true to its code - change the page that describes the code you change, and fix links and file paths that point at files that no longer exist. Use when changing, renaming, moving or deleting code, after writing or editing docs, and before a commit that does any of these.
license: Apache-2.0
---

# Keeping docs true to the code

`atlasx check` lists every link, and every path written as code, in a repository's Markdown files
that names a file that is not there. Install it with `pipx install atlasx` or
`uv tool install atlasx`, or run it once with `pipx run atlasx check`. It needs Python 3.11 or newer.

## Files that are gone

1. From the top of the repository, run `atlasx check`. It prints one line for each finding: the doc
   and its line, then the missing path, both from the top of the repository.

   ```text
   docs/guide.md:3: src/refunds.py does not exist
   ```

   Add `--json` for output to parse.
2. Before you change the doc, find out where the file went. When git saw it move, the line says so,
   as in `(now src/payments.py)`: point the doc there. Otherwise the last commit that touched the
   path says:

   ```sh
   git log -1 --format=%h -- <path>
   git show --name-status -M --format= <that commit>
   ```

   A line `D <path>` means it was deleted: name what replaced it, or take the sentence out. A line
   such as `R052 <path> <new path>` means that 52% of it is in the new file: it may have been cut
   into parts, so look at what else that commit added. If the first command prints nothing, git
   never had the file, and the doc was wrong from the start.
3. Fix the doc. Bring the file back only when the doc is right and the deletion was the mistake.
4. Run `atlasx check` again, until it prints `No references to missing files`.

Never make a finding go away by deleting the reference with nothing in its place. A path that is an
example, meant not to exist, goes in a code block, or on a line with `<!-- atlasx: ignore -->`.

## The page that describes the code you change

A page can say which code it describes, in a comment such as
`<!-- atlasx: describes src/refunds.py src/ledger/ -->`. When you change code:

1. Ask which page describes it: `atlasx pages src/refunds.py`. Read that page before you change
   the code: it says what the code is meant to do.
2. Change the page in the same commit, so that it says what the code does now.
3. When no page describes the file, find the page that should, or write one, and name the file in
   its comment. `atlasx pages` lists all code without a page, and `atlasx pages --suggest` names the
   page that speaks most of it: read that page before you take the suggestion.
4. Before you commit, stage everything and run `atlasx check --staged`. It checks what is staged, so
   a page you changed and did not stage does not count, and a file you did not add is reported. In a
   repository with old faults, add `--new-only`: it reports only what your change brought. On a
   branch, `atlasx check --since main` looks at all of it.
5. Before you say that you are done without a commit, run `atlasx check --since HEAD --new-only`: it
   checks the work as it lies on the disk.

When the change leaves nothing to say, such as formatting, put the reason in the commit's message,
on a line of its own: `Docs: none, only the formatting changed`. It needs three words or more, and
it is shown to whoever reviews the change. Never use it to put the docs off: write them now.

The check helps only where it runs. In a repository you start, or work in for the first time, run
`atlasx hook --check`; when it says `off`, it says why and what to do. Tell whoever you work for, and
add it with `atlasx hook` if they want it. `atlasx hook --try` then shows that a commit is refused,
without making one.

`atlasx stale` lists pages whose code changed after they last did. When you are asked to bring docs
up to date, start there.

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

The same settings for every run, CI included, go in `atlasx.toml` at the top of the checked
repository, or in `[tool.atlasx]` of its `pyproject.toml`:

```toml
exclude = ["drafts/*"]
pages = true                   # every code file needs a page
pages-exclude = ["scripts/*"]  # but these
```

`--exclude GLOB` adds to them, and `--links-only` checks links only. The exit status is 0 when
nothing is found, 1 when something is, and 2 when nothing was checked, such as after a wrong
option or setting.

The full documentation: https://github.com/Marshal-GG/atlasx/blob/main/docs/README.md
