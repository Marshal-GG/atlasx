"""The docs keep up with the code: the action and the pre-commit hook pinned to the latest
release."""

from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
CI_GUIDE = ROOT / "docs" / "01_guide" / "02_continuous_integration.md"
CHANGELOG = ROOT / "CHANGELOG.md"


def test_the_action_is_pinned_to_the_latest_release():
    released = re.findall(r"^## (\d{4}\.\d+\.\d+) \(", CHANGELOG.read_text(encoding="utf-8"), re.M)
    assert released, "the changelog names no release"
    latest = released[0]
    for path in (README, CI_GUIDE):
        text = path.read_text(encoding="utf-8")
        pins = re.findall(r"(?:atlasx@v|rev: v)(\d{4}\.\d+\.\d+)", text)
        assert pins, f"{path.name} pins no version"
        stale = sorted(set(pins) - {latest})
        assert not stale, f"{path.name} pins {stale}, not the latest release {latest}"
