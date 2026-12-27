"""The programming languages atlasx reads, each a module that offers what a Reader does."""

from __future__ import annotations

from collections.abc import Sequence

from atlasx import c, dart, go, java, javascript, kotlin, python, rust, swift
from atlasx.reader import Reader

READERS: tuple[Reader, ...] = (python, javascript, dart, rust, kotlin, go, swift, java, c)


EVERY = tuple(language for reader in READERS for language in reader.LANGUAGES)
"""What a person calls each of them."""


def reader_of(path: str) -> Reader | None:
    """What reads the file [path], by what its name ends with, or None."""
    return next((reader for reader in READERS if path.endswith(reader.ENDINGS)), None)


def language_of(path: str) -> str | None:
    """What a person calls the language of the file [path], or None when atlasx reads none in it."""
    return next(
        (
            language
            for reader in READERS
            for language, endings in reader.LANGUAGES.items()
            if path.endswith(endings)
        ),
        None,
    )


def spoken(names: Sequence[str], joined_by: str) -> str:
    """[names] as a person lists them: ``Python, JavaScript or TypeScript``."""
    if len(names) < 2:
        return "".join(names)
    return f"{', '.join(names[:-1])} {joined_by} {names[-1]}"
