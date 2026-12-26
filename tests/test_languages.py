"""What every language's module has in common."""

import pytest

from atlasx.languages import READERS, language_of, reader_of, spoken
from atlasx.reader import Reader


@pytest.mark.parametrize("reader", READERS, ids=lambda reader: reader.SECTION)
def test_each_language_offers_all_that_a_reader_does(reader):
    asked = {*Reader.__annotations__, *(name for name in vars(Reader) if name[0] != "_")}
    assert {"SECTION", "definitions", "test_count"} <= asked
    assert sorted(name for name in asked if not hasattr(reader, name)) == []


def test_a_file_has_one_reader_and_one_language():
    endings = [ending for reader in READERS for ending in reader.ENDINGS]
    assert len(endings) == len(set(endings))
    assert language_of("src/shop.pyi") == "Python"
    assert language_of("src/shop.mjs") == "JavaScript"
    assert language_of("src/shop.d.ts") == "TypeScript"
    assert language_of("README.md") is None
    assert reader_of("README.md") is None


def test_languages_are_listed_as_a_person_lists_them():
    assert spoken([], "or") == ""
    assert spoken(["Python"], "or") == "Python"
    assert spoken(["JavaScript", "TypeScript"], "and") == "JavaScript and TypeScript"
    assert spoken(["Python", "JavaScript", "TypeScript"], "or") == (
        "Python, JavaScript or TypeScript"
    )
