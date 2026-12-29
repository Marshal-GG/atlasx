# Set it up in a repository

<!-- atlasx: describes src/atlasx/hook.py src/atlasx/suggest.py -->

From nothing to a repository that refuses a commit whose docs stayed behind. Run each command at the
top of the repository, in any shell. In a new one this takes five minutes; in an old one, step 3 takes
longest.

## 1. Install it

```sh
pipx install atlasx
atlasx --version
```

`uv tool install atlasx` does the same. Both put the command in `~/.local/bin`, and the hook of step 5
looks there too.

## 2. Say what is old

```sh
atlasx check
```

The settings go into a file named `atlasx.toml` at the top. In a **new repository** the check finds
nothing. Put this into the file, and every code file needs a page from the first day:

```toml
pages = true
```

In an **old repository** the check may list hundreds of references to files that are gone. You don't
have to mend them first: with this, a commit is asked only for what it brings.

```toml
new-only = true
```

Some of the list may not be faults at all. These settings, in the same file, take them out:

| The list names | Setting |
|---|---|
| Reports, minutes and other records of the past | `records = ["docs/reports/*"]`: only their links are checked |
| A page that is made from somewhere else | `exclude = ["docs/built/*"]`: it is not read |
| Files of another repository of yours | `[other-repositories]`, then `Till = "../till"`: they are looked for in that folder where a paragraph names Till |
| Paths as they are typed in an app's own folder | `path-roots = ["desktop"]`: paths may start there too |

Lines such as `[other-repositories]` go at the end of the file, after the others.
[Settings and output](01_settings_and_output.md#settings-in-a-file) has them all.

## 3. Say which page describes which code

Each page says it in a comment, which does not show on it:

```md
<!-- atlasx: describes src/shop/refunds.py src/shop/ledger/ -->
```

Where there are docs already, atlasx can propose these comments. It goes by the files and folders
that each page names, and writes nothing:

```text
$ atlasx pages --suggest
docs/ledger.md speaks most of 2 files without a page:
<!-- atlasx: describes src/shop/ledger/ -->

docs/refunds.md speaks most of 1 file without a page:
<!-- atlasx: describes src/shop/refunds.py -->

No page speaks of:
  src/shop/tax.py
```

Read each one before you paste it under the page's title: it is right about two times in three.
What to decide:

- **Take the page you would open to learn what the code does.** An index that lists every file is not
  it, and nor is a plan or a report.
- **Start with the pages you keep up today.** Code without a page is let through, so the rest can
  come later. `atlasx pages` lists it.
- **Name the folder when the page is about all of it**, and the files when it is about some. A page
  that names a file comes before one that names its folder.
- **A page that a program writes** loses the comment at its next run. Put it into the program, where it
  writes the page's first lines.

Beside `new-only = true`, `pages = true` asks for a page only where the code is new. `pages-exclude`
leaves out code that needs none.

## 4. Commit it

The settings, and the pages you changed:

```sh
git add atlasx.toml docs
git commit -m "Each page says which code it describes"
```

## 5. Check each commit

```text
$ atlasx hook
.: added .git/hooks/commit-msg; on
```

When there is a hook already, or another program runs the hooks, it writes nothing and says what to put
where. [Where the hook goes](#where-the-hook-goes) has each case.

Then see that it works. This runs the hook on a made-up commit that it has to refuse, and changes
nothing in the repository:

```text
$ atlasx hook --try
.: on: a commit that changed src/shop/refunds.py without docs/refunds.md was refused
```

From now on, a commit that changes code without its page is refused, and names the page. Change the
page in the same commit. When there is nothing to say, the message says why, on a line of its own, in
three words or more:

```text
Tidy the ledger

Docs: none, only the formatting changed
```

## Where the hook goes

### A folder that everyone gets

git does not share `.git/hooks`: each clone has its own. To give everyone the hook, keep it in a
folder of the repository:

```sh
git config core.hooksPath .githooks
atlasx hook
git add --chmod=+x .githooks/commit-msg
```

Any folder will do. When one holds hooks of yours already, take that one: git looks in one folder only.
`--chmod=+x` matters when you work on Windows: git skips a hook that is not executable on macOS and
Linux. Add this line to `.gitattributes`, so that Windows leaves no line endings in it that other shells
cannot read, and commit the two:

```text
.githooks/* text eol=lf
```

A clone has the folder and does not use it until it is told to, once:

```sh
git config core.hooksPath .githooks
```

Write that line where people read how to start, such as in `CONTRIBUTING.md`. In a clone where it is
missing, `atlasx hook` says so and names the line, also when the folder holds only other hooks so far.
A branch from before the hook has no such file, so its commits are not checked until the hook is
merged into it.

### A hook of your own

Put this line in your `commit-msg` hook, before any line that starts with `exec`, as nothing after
that one runs:

```sh
atlasx check --staged --new-only --message "$1" || exit 1
```

### husky

In `.husky/commit-msg`:

```sh
atlasx check --staged --new-only --message "$1"
```

### lefthook

In `lefthook.yml`, then run `lefthook install`:

```yaml
commit-msg:
  commands:
    atlasx:
      run: atlasx check --staged --new-only --message {1}
```

### pre-commit

In `.pre-commit-config.yaml`, then run `pre-commit install --hook-type commit-msg`, as pre-commit
installs no hook for messages by itself:

```yaml
repos:
  - repo: https://github.com/Marshal-GG/atlasx
    rev: <version>
    hooks:
      - id: atlasx-commit
```

### One folder for all your repositories

When your own git settings name a `core.hooksPath`, every repository on the machine takes its hooks
from there. `atlasx hook` writes nothing into it. Put this line in its `commit-msg` hook, below
`#!/bin/sh` when that is a new file, and each repository that has an `atlasx.toml` is checked:

```sh
[ ! -f atlasx.toml ] || atlasx check --staged --new-only --message "$1" || exit 1
```

### A part of a repository

`atlasx hook packages/till` adds a hook that checks that folder alone, with the settings in it.

### atlasx somewhere else

The hook looks for `atlasx` in the `PATH`, then in `~/.local/bin`. A program that shows git in a window
may have a shorter `PATH` than your terminal, so an atlasx in any other place has to be named. Change
the hook's last line, such as to
`exec /opt/tools/bin/atlasx check --staged --new-only --message "$1"`, and take out the lines above it.
A path into the repository, such as `.venv/bin/atlasx`, is not there in a
[worktree](https://git-scm.com/docs/git-worktree).

## What each way of making a commit does

What is checked is what the commit will hold, whatever else lies on your disk. A page that you
changed and did not stage does not count, and a file that a page names and that you forgot to add is
reported.

| You run | What happens |
|---|---|
| `git commit`, also with `-a` or some files | What goes into it is checked |
| `git commit --amend` | A page that changed in the commit before you amended it counts |
| `git commit --fixup` | A page that changed in the commit it belongs to counts |
| `git merge` | Only what the merge itself broke is reported, and not what one side brought with it. Pages are not compared, as the commits it brings were |
| `git merge --squash`, then `git commit` | It is one commit like any other. A reason in one of the messages it joins counts |
| `git cherry-pick`, `git revert`, `git rebase`, `git am` | git runs no `commit-msg` hook. The first two run it when you go on with `--continue` after a conflict |
| `git commit --no-verify` | git runs no hook |
| A commit, a merge or an edit made on GitHub | No hook runs there |

The last three rows are what [a run in CI](02_continuous_integration.md) is for: it compares the whole
branch, however its commits were made.

```yaml
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0
      - uses: Marshal-GG/atlasx@<version>
        with:
          pages: true
          new-only: true
```

Work that is not committed yet is seen by nobody. To check it as it lies on your disk:

```sh
atlasx check --since HEAD --new-only
```

A coding agent can run that before it says that it is done;
[the skill](../../skills/atlasx/SKILL.md) tells it so.

## All your repositories

```text
$ atlasx hook --check ~/code/*
/home/ada/code/shop: on
/home/ada/code/till: off: tools/hooks/commit-msg runs the check, but git does not take its hooks from there
  Switch the repository's hooks on, once in each clone:
  git config core.hooksPath tools/hooks
/home/ada/code/site: off: no commit-msg hook
1 of 3 repositories check their commits
```

It changes nothing, and exits with 1 when the commits of one are not checked. `--try` in place of
`--check` runs each hook on a made-up commit, which also finds one that only looks right: a line
that is never reached, or whose answer is lost.
