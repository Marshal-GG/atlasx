"""What was wrong before a change, so that only what the change brought is reported."""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path

from atlasx.check import Finding, Others, Tree, _excluded, check_file, top_folders
from atlasx.git import _blobs, _changed, _git, _git_said
from atlasx.pages import Described, PageFinding, described_in


class _Past(Tree):
    """What a commit holds, for a look at what [now] holds."""

    def __init__(self, root: Path, commit: str, now: Tree) -> None:
        self.root = root
        self.files, self.folders, self.casefolded_paths = set(), set(), set()
        # A file that the commit being made leaves out was not in an earlier one for being here.
        self.unadded = now.unadded
        self.in_git = True
        listed = _git_said(root, "ls-tree", "-r", "-z", "--name-only", commit)
        self._hold(name for name in listed.split("\0") if name)


class Before:
    """The repository at [root] before a change that ends in what [now] holds: what is staged, or
    the files on the disk.

    The change comes after the commits [bases], more than one when it merges them.  What any of
    them had wrong was wrong before.  Raises RevisionError when git cannot be read: what could not
    be compared must never pass for what was wrong before.
    """

    def __init__(self, root: Path, bases: list[str], now: Tree) -> None:
        self._sides = [_Side(root.resolve(), base, now) for base in bases]

    def touched(self, docs: list[str]) -> list[str]:
        """Those of [docs] that the change can have broken a reference in."""
        for side in self._sides:
            docs = side.touched(docs)
        return docs

    def new(
        self,
        findings: list[Finding],
        links_only: bool = False,
        records: tuple[str, ...] = (),
        path_roots: tuple[str, ...] = (),
        others: Others | None = None,
    ) -> tuple[list[Finding], int]:
        """Those of [findings] that the change brought, and how many were there before it.

        The settings are those the findings were made with.
        """
        kept = findings
        for side in self._sides:
            kept = side.new(kept, links_only, records, path_roots, others)
        return kept, len(findings) - len(kept)

    def new_code(self, undescribed: list[PageFinding]) -> list[PageFinding]:
        """Those of [undescribed] that are new, or had a page that this change took away."""
        for side in self._sides:
            undescribed = side.new_code(undescribed)
        return undescribed


class _Side:
    """The repository at the commit [base], which the change comes after."""

    def __init__(self, root: Path, base: str, now: Tree) -> None:
        self.root = root
        self.base = base
        compared = ("--cached", base) if now.staged else (base,)
        self.changed = _changed(root, *compared)
        """What the change did to each file: A, D, M or T."""
        self._renamed = _renamed(root, *compared)
        self._prefix = (_git(root, "rev-parse", "--show-prefix") or "").strip()
        self._tree = _Past(root, base, now)

    def touched(self, docs: list[str]) -> list[str]:
        """Those of [docs] that the change can have broken a reference in.

        That is every one when a file is gone, as any of them may name it, and otherwise those that
        changed.
        """
        if "D" in self.changed.values():
            return docs
        return [doc for doc in docs if doc in self.changed or doc not in self._tree.files]

    def new(
        self,
        findings: list[Finding],
        links_only: bool = False,
        records: tuple[str, ...] = (),
        path_roots: tuple[str, ...] = (),
        others: Others | None = None,
    ) -> list[Finding]:
        """Those of [findings] that were not there at this commit.

        One was when the doc, as it was, held the same reference and what it points at was missing
        then too.
        """
        by_doc: dict[str, list[Finding]] = defaultdict(list)
        for finding in findings:
            by_doc[finding.doc].append(finding)
        names = [self._renamed.get(doc, doc) for doc in by_doc]
        texts = self._texts(names)
        # With the folders of today: one that is new makes a path of an old line, which is not new.
        tops = top_folders(self.root)
        others = others.uncounted() if others else None
        kept: list[Finding] = []
        for (doc, now), name, text in zip(by_doc.items(), names, texts, strict=True):
            if text is None:
                kept += now
                continue
            only = links_only or _excluded(doc, records)
            then = check_file(
                self.root, name, tops, only, self._tree, path_roots, others, text=text
            )
            was = Counter((each.kind, each.target, each.repository) for each in then)
            was.update(("describes", path, "") for path in self._not_there(name, text))
            for finding in now:
                key = (finding.kind, finding.target, finding.repository)
                if was[key] > 0:
                    was[key] -= 1
                else:
                    kept.append(finding)
        return kept

    def new_code(self, undescribed: list[PageFinding]) -> list[PageFinding]:
        """Those of [undescribed] that were not here then, or had a page then."""
        pages = [name for name in self.changed if name.lower().endswith((".md", ".markdown"))]
        lost = [
            each
            for name, text in zip(pages, self._texts(pages), strict=True)
            if text is not None
            for each in described_in(name, text, self._tree.folders)
        ]
        return [
            finding
            for finding in undescribed
            if finding.target not in self._tree.files
            or any(each.holds(finding.target) for each in lost)
        ]

    def _texts(self, names: list[str]) -> list[str | None]:
        """What each of [names] held, or None for one that was not there or is not text."""
        if not names:
            return []
        blobs = _blobs(self.root, [f"{self.base}:{self._prefix}{name}" for name in names])
        texts: list[str | None] = []
        for blob in blobs:
            try:
                texts.append(None if blob is None else blob.decode("utf-8"))
            except UnicodeDecodeError:
                texts.append(None)
        return texts

    def _not_there(self, doc: str, text: str) -> list[str]:
        """The paths that the page [doc] said it describes and that were not there."""

        def there(each: Described) -> bool:
            if each.kind == "pattern":
                return any(each.holds(name) for name in self._tree.files)
            return each.kind == "folder" or self._tree.exists(each.path)

        found = described_in(doc, text, self._tree.folders)
        return [each.path for each in found if not there(each)]


def _renamed(root: Path, *compared: str) -> dict[str, str]:
    """The files that ``git diff`` with [compared] says were moved, each with the name it had."""
    listed = _git_said(
        root,
        "diff",
        "--find-renames",
        "--diff-filter=R",
        "--name-status",
        "--relative",
        "-z",
        *compared,
        "--",
    )
    parts = listed.split("\0")
    return {new: old for _, old, new in zip(parts[::3], parts[1::3], parts[2::3], strict=False)}
