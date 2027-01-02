# How it works

<!-- atlasx: describes src/atlasx/check.py src/atlasx/names.py src/atlasx/git.py -->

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
Markdown that tests read, in a folder named `__fixtures__` or `testdata`, or in the `fixtures`
folder of `test` or `tests`, is not checked either, as its links often lead nowhere on purpose. A
README there is checked, as people read it.
[Settings](../01_guide/01_settings_and_output.md) can skip more.

## Reading a file

Each file is read line by line:

1. **Code blocks are skipped**, from an opening fence of three or more backticks or tildes to the
   fence that closes it, however far the fences are indented. A closing fence may be up to three
   spaces deeper than the text the block is in. A block in a list also ends where the list does, at
   a line that is not indented so far.
2. **A line holding `atlasx: ignore` is skipped.** Write it as an HTML comment, which does not show
   on the page: `<!-- atlasx: ignore -->`.
3. **Links are read:** `[text](target)`, images, and reference definitions such as `[guide]: target`
   at the start of a line. A link whose text wraps onto the next line of a paragraph is read too,
   on the line that holds its target. So are the `src` and `href` of HTML written in Markdown, such
   as `<img src="docs/assets/banner-light.png">`, and the first image of a `srcset`.
4. **Paths written as code are read:** text between backticks that looks like a path, such as
   `app/main.py`.

A file that is not UTF-8 is skipped.

## Where a reference points

A link is read the way GitHub reads it when you click it: from the folder of the file it is in, or
from the top of the repository when it starts with `/`. Its anchor (`#install`) and query are not
part of the path, and escapes such as `%20` are decoded.

A path written as code is looked for from the top of the repository, from the file's folder and
from each folder between them. One that starts with `./` or `../` is looked for from the file's
folder only, as a link is. A line number after it, such as `:42` or `#L10-L20`, is not part of the
path. [Two settings](../01_guide/01_settings_and_output.md#paths-that-are-somewhere-else) name other
places to look in: folders that paths start from, and other repositories that the docs speak of.

### Docs that become a website

Many docs are read on a website made from them, where a link follows the site's addresses. When a
link reaches no file as GitHub reads it, atlasx takes it for the address of a page, and counts it as
present when that page is there:

- a page without its ending: `[setup](setup)` for `setup.md` or `setup.mdx`;
- a page with the ending it gets when it is built: `[setup](setup.html)` for `setup.md` in the same
  place, or in a folder named `src` there, which a built site leaves out;
- an address from the top of the site: `[setup](/guide/setup)` for `guide/setup.md` in any folder
  above the doc, such as `docs`, and `/logo.png` for a file in the `public` or `static` folder
  there;
- an address from the page's own, as when `guide.md` is shown at `guide/`: in `manual/guide.md`,
  `[steps](steps)` for `manual/guide/steps.md`.

A link that names a file by its ending, such as `steps.md` or `/src/app.py`, is that file and no
other, as on GitHub. There are two exceptions besides `public` and `static`: `/guide/setup.md` is
also looked for in the folders above the doc when a site's settings, such as `docusaurus.config.js`
or a `.vitepress` folder, are there or further up, and `@site/guide/setup.md` always is.

A file whose name starts with `README`, a doc at the top of the repository and one in `.github` are
read on GitHub, so their links are read the way GitHub reads them and no other.

The trade-off: in a repository whose docs are only read on GitHub, a link in `manual/guide.md` to
`setup` is not reported when `manual/setup.md` is there, though GitHub would not open it.

## Deciding that a file exists

In a git repository, atlasx first looks in git's list of files and folders, which is fast. A path
not on that list is then looked for on the disk, so a file git ignores, such as build output,
counts as present. A missing path that git ignores is not reported either: a doc may name a file
that only a build makes.

Letter case counts, as it does on Linux and on GitHub: a path that git lists only in another case
is missing, even on Windows or macOS, whose disks would find it.

A path of [another repository](../01_guide/01_settings_and_output.md#paths-that-are-somewhere-else)
is looked for in git's list of that one. When this repository has a file of that name beside the
page, it is that file.

Anywhere else, each path is looked for on the disk.

## Where a missing file went

When git saw the file move, the line says where it is now:

```text
docs/guide.md:3: src/refunds.py does not exist (now src/payments.py)
```

atlasx looks at what is not committed yet, then at the commits that touched the path, the newest
first, and follows a file that moved more than once. What happened to the path last counts: a file
that was deleted in the end is nowhere, and so is one that moved and was deleted since.

A file counts as moved when git finds the two at least 70% alike. git's own limit is 50%, and with
that a file that was split into several would have moved to one of them.

The history is read only when there is something to report. In a clone without it, as CI often makes,
no new place is found, and neither is one that git would need more than ten seconds to look for.

## What it leaves alone

Each of these could look like a missing file without being one, so atlasx does not report it:

- web links, `mailto:` and other links with a scheme, and links to an anchor on the same page;
- a link whose target is a pattern, such as `docs/*.md`, or a template, such as `{name}.md`;
- link syntax written as code, which is an example of a link, not a link, and anything between two
  backticks or more, which shows how something is written;
- a link or a path that leads out of the repository;
- a path written as code whose first folder is not a folder at the top of the repository, such as
  `path/to/file.py` in an example, or, after `./` or `../`, is not where the dots lead;
- a single name without an ending after `./` written as code, such as `./configure` or `./dist`,
  which is a command to run or a folder the reader makes. One with an ending, as a script has, is
  checked;
- a path written as code with a part that stands for a name of your own, such as `foo`, `baz` or
  `xxx.py`, `NNNN`, `YYYY`, `X.Y` or `PACKAGE_NAME`; `foo-client` and `MIME_TYPE.md` are checked;
- a path written as code in `.git`, which holds git's own files, or in `node_modules`, which holds what
  was installed;
- a path written as code in a changelog or in release notes, which name files that went on purpose;
  their links are checked. These are the docs whose name starts with `changelog` or `release-notes`,
  and those in a folder named `changelogs`, `release-notes` or `.changeset`;
- a path written as code with a part made only of dots, such as `src/.../app.py`, which stands for
  a shortened path;
- a name such as `internal/layout.AppID`, which names something inside `internal/layout`: it counts
  as present when `internal/layout` exists;
- a name such as `owner/name` written as code in the text of a link to the web address of that
  repository;
- an item of a Rust crate given as the target of a link, such as `tower::ServiceBuilder`;
- a footnote, such as `[^1]: Some text.`, and a line that only starts as a link definition, such as
  `[::1]:8000 is taken`.

## Names, with --since

`atlasx check --since <rev>` also reports the functions, classes and settings that your code
defined at `<rev>` and no longer defines, wherever a doc still names them in code, such as
`` `refund()` ``. It reads Python, [JavaScript and TypeScript](#javascript-and-typescript), and
[other languages](../01_guide/04_languages.md).
Without `--since`, atlasx checks paths only, as above.

A check of every name a doc mentions could not tell a stale name from a word that was never code:
docs name packages, settings of other tools and classes from libraries all the time. A change can
be told apart, so atlasx compares two versions of the code:

1. **The base** is the commit where `<rev>` and `HEAD` meet, as `git diff <rev>...` reads it. On a
   branch, `--since main` then counts only what the branch changed, not what was added to `main`
   after it.
2. **The code files changed since the base** are read at the base and as they are on the disk now,
   changes not yet committed included: `.py` and `.pyi` files with Python's own parser. A file added
   since the base is not read at the base, as it held nothing then.
3. **A name went** when the base defined it and the file no longer does. The names counted in
   Python are functions, classes and settings at the top of a module, including those under `if`
   and `try`, and the methods of a class, as `Class.method`. Names such as `__init__` are not
   counted, nor is what runs only under `if __name__ == "__main__":`, nor a name the module also
   imports, such as `brotli = None` after a failed `import brotli`.
4. **A name that moved is not reported.** A name still defined or imported anywhere in the
   repository's Python code now, under any module or class, or the name of a module or package
   there, counts as present. So does a name that code in another language defines, and a name in a
   file that cannot be read. Of a method, `Class.method`, both words must be present: another class
   may well have a method called the same.
5. **A name that only a test or an example defined** is reported in the docs beside that code alone:
   in its folder, or in a folder above it that is still part of the tests or examples. For
   `shop/tests/unit/orders.py` those are the docs in `shop/tests/unit` and in `shop/tests`, and not
   those in `shop`. Elsewhere, a doc that writes `user` or `app.load` nearly always means something
   else. One that writes two words of the module, as in `shop.test_client.Client`, does not. A file
   is one of these when the atlas counts it as a test, the `tests` setting included, or when it is
   in a folder named `example`, `examples`, `testdata` or `__fixtures__`. The packages
   `com.example`, `org.example` and `net.example` of Java and Kotlin do not count as such a folder.
6. **Each code span in the live docs is matched** against the names that went: the docs atlasx
   already checks, less the records of the past (below) and those `names-exclude` names, outside
   code blocks and lines with the ignore marker.

A code span names something that went when it is written in one of these ways:

| Written | Matches |
|---|---|
| `` `refund` ``, `` `refund()` ``, `` `refund(order)` ``, `` `@refund` `` | `refund`, a function, class or setting at the top of a module |
| `` `Ledger.post` `` | the method `post` of the class `Ledger`; `` `post` `` alone does not match it |
| `` `app.refund` ``, `` `shop.app.refund` ``, `` `shop.refund` `` | `refund` in `shop/app.py`: before the name, its module, any tail of the module's dotted path, or the package the module is in, which may export it |
| `` `Ledger.balance` `` | anything written after a class that went |

Anything else written before a name keeps it from matching: `` `np.mean` `` and
`` `self.refund` `` are not the repository's `mean` and `refund`. A package further out does not
match either: `` `pydantic.Field` `` does not name a `Field` in `pydantic/v1/fields.py`.

A file that changed but cannot be read as Python now, or that can supply any name at run time
(a `from module import *`, or a module `__getattr__`), is left alone.

### JavaScript and TypeScript

Files ending in `.js`, `.mjs`, `.cjs`, `.jsx`, `.ts`, `.mts`, `.cts` and `.tsx` are read with a
scanner that is part of atlasx, as Python comes with a parser for neither language. It tells code
from text, comments, patterns and JSX, and reads the declarations at the top of each file. The
names counted are:

- functions, declared or given to a name, such as `const refund = (order) => order.total`;
- classes, with their methods;
- constants the file exports, with `export` or through `module.exports`;
- in TypeScript, interfaces, types, enums and namespaces.

A script wrapped whole in a function called at once, `(function () { ... })()`, is read inside it.

A scanner cannot see every way in which a name is made, so **a name from these files is reported
only when its word is nowhere in the repository any more**, except in Markdown files, in `.mdx`
pages and in the comments of JavaScript and TypeScript. A comment that defines something, as
`@typedef` does, still keeps the names in it. A key of an object, a function inside another, the
text that names an event, a file called that, or the same word in a file of any other language keeps
it. So a common word such as `open` is seldom reported, and a name such as `refundOrder` is, as soon
as nothing uses it.

A doc's `Ledger.tsx` is a file, and is not taken for a member of the class `Ledger`.

These files never count, as nobody wrote them there: those in a `node_modules` or `dist` folder,
minified ones, and those whose first comment says that a tool generated them. A file that changed
is left alone when its quotes or brackets do not come out even now, or when it exports all of a
package, as `export * from 'package'` does. When some file exports all of a package that none did
at the base, no name that went is reported, as any of them may be in that package now.

### Records of the past

A doc whose job is the past names deleted code on purpose, so its names are not checked; its paths
still are. A doc is taken for one when its file name, or the name of a folder it is in, is one of
these, with its extension, letter case, `-`, `_` and spaces left out:

- `changelog`, `changes`, `history`, `news`, `releases`, `releasenotes`, `breakingchanges` or
  `whatsnew`, such as `CHANGES.md`, `RELEASE_NOTES.md`, `whats-new.md` or `release-notes/2.0.md`;
- a file name that starts with `changelog` or `releasenote`, such as `CHANGELOG-3.0.md` or
  `release-notes-js.md`, or a folder named `changelogs` or `.changeset`;
- or a name holding `migrat` or `upgrad`, such as `migration.md`, `migrating-to-v2.md` or
  `upgrade-guides.md`.

The words of the first list must be the whole name: `history-of-the-design.md` and `newsletter.md`
are read. Any other doc is left out of the names check with the `names-exclude` setting, or
`--names-exclude`; see [settings](../01_guide/01_settings_and_output.md).

The trade-off: a record of the past is where a removed name belongs, and over 1,600 past commits of
four open-source projects every name atlasx reported was in an upgrade or migration guide. Skipping
them costs a little: a guide whose advice a later change makes wrong, such as "import it from
`pkg.v1`" after `pkg/v1` is deleted, is not reported, and nor is a live doc that only shares such a
name, such as a guide to a framework's own `migrations`. Its paths are still checked either way.

## The commit being made, with --staged

`atlasx check --staged` is about what the commit will hold, which can be neither what is on the disk
nor what the last commit has. So nothing is read from the disk that git holds otherwise:

- **The docs and the code are read as they are staged.** A page that is mended on the disk and not
  staged is still wrong in the commit, and what somebody else is writing is no part of it. When only
  some files are committed, as with `git commit -- <file>`, git hands its hooks a list of those alone,
  and atlasx follows it.
- **A file that was never added is not there.** A page that names it is reported, and the message
  says so: `src/app.py is not in this commit: it was not added`. <!-- atlasx: ignore -->
  A file that git ignores still counts as present.
- **It is compared with the commits it comes after.** That is the last one, and in a merge each of
  those it joins: a fault that one of them had is no fault of the merge. A name that one side removed
  and the other wrote of is one, whichever side is merged into the other.
- **`--amend` and `--fixup`** make one commit with an earlier one, so a page that changed there
  counts. git does not say that a commit is amended. It does give its hooks the commit's author and
  time, and an amended commit keeps those it had.

git also tells its hooks where the repository and its list of files are, in variables that every git
command follows. atlasx leaves them out when it asks about another repository.

## What was wrong before a change

With `--new-only`, `--since` and `--staged` tell what a change brought from what was there. The commit
the change starts from holds every doc and the list of every file as they were, so each reference
that is reported now is looked for there too:

- the doc held the same reference, as many times, and what it points at was missing then as well:
  it was there before, and is only counted;
- anything else is new: the line is new, or the file it names went with this change.

A merge starts from each of the commits it joins, and what any of them had is not new. A doc that was
moved is compared with what it was under its old name. A folder that is new at the top of the
repository can make a path of an old line that named none before; that line is not new.

Docs that did not change are read only when the change removes or renames a file, as only then can
one of them have broken.

## Pages and the code they describe

A page can say which code it describes, and `atlasx check` then reports code that changed without it.
[Pages and code](../01_guide/05_pages_and_code.md) says how.

## The result

Each reference to a missing file is one line: the Markdown file, the line number, and the missing
path, all relative to the top of the repository. With `--since`, each reference to a name that
went is one line too, with the file that defined it. A line after them counts them, and after more
than 20, the files that hold the most are listed with their counts. The exit status is
1 when anything is missing; [settings and output](../01_guide/01_settings_and_output.md) has the
other formats and statuses.
