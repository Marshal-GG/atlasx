import pytest


@pytest.fixture(autouse=True)
def plain_output(monkeypatch):
    """Tests read the plain output, whatever colour settings the shell running them has."""
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)


# A repository the atlas's tests ask questions of: its own tests are not atlasx's.
collect_ignore = ["demo"]
