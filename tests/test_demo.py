"""Every question asked of the demo repository in tests/demo, on the command line and over MCP.

The answers here were checked by hand against the demo's files.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from atlasx.cli import main

DEMO = Path(__file__).resolve().parent / "demo"
SOURCE = Path(__file__).resolve().parents[1] / "src"


@pytest.fixture
def demo(tmp_path):
    root = tmp_path / "demo"
    shutil.copytree(DEMO, root)
    return root


def ask(root: Path, capsys, *question: str) -> dict:
    main([*question, "--root", str(root), "--json"])
    return json.loads(capsys.readouterr().out)


def rows(answer: dict) -> list[str]:
    return [
        f"{row['file']}:{row['line']}  {row['what']}".rstrip()
        if row["line"]
        else f"{row['file']}  {row['what']}".rstrip()
        for row in answer["rows"]
    ]


def test_the_demo_is_indexed_whole(demo, capsys):
    assert main(["index", "--root", str(demo)]) == 0
    assert "7 Python files and 3 Markdown files (10 read" in capsys.readouterr().out


def test_find(demo, capsys):
    assert rows(ask(demo, capsys, "find", "Ledger")) == ["src/ledger/core.py:6  class Ledger"]
    assert rows(ask(demo, capsys, "find", "balance")) == [
        "src/ledger/core.py:17  method Ledger.balance"
    ]
    assert rows(ask(demo, capsys, "find", "ledger.report")) == [
        "src/ledger/report.py  module ledger.report"
    ]
    missing = ask(demo, capsys, "find", "Ledgr")
    assert not missing["known"]
    assert "Did you mean Ledger?" in missing["summary"]


def test_dependents(demo, capsys):
    assert rows(ask(demo, capsys, "dependents", "Ledger")) == [
        "scripts/monthly.py:3  imports ledger and uses Ledger (which has it from ledger.core)",
        "src/ledger/__init__.py:3  imports Ledger from ledger.core",
        "src/ledger/export.py:3  imports ledger.core and uses Ledger",
        "src/ledger/report.py:3  imports Ledger from ledger.core",
        "tests/test_core.py:1  imports Ledger from ledger.core",
        "tests/test_report.py:1  imports ledger.report and uses Ledger"
        " (which has it from ledger.core)",
    ]
    assert rows(ask(demo, capsys, "dependents", "src/ledger/report.py")) == [
        "scripts/monthly.py:4  imports ledger.report",
        "tests/test_report.py:1  imports ledger.report",
    ]


def test_docs(demo, capsys):
    answer = ask(demo, capsys, "docs", "Ledger.balance")
    assert answer["summary"] == "Ledger.balance: 1 live doc mentions it, and 1 record of the past"
    assert rows(answer) == ["README.md:5", "CHANGELOG.md:5  record of the past, not to edit"]
    assert rows(ask(demo, capsys, "docs", "ledger/export.py")) == ["docs/guide.md:4"]
    assert rows(ask(demo, capsys, "docs", "ledger.report")) == ["README.md:6", "docs/guide.md:4"]


def test_tests(demo, capsys):
    assert rows(ask(demo, capsys, "tests", "Ledger.balance")) == [
        "tests/test_core.py:1  2 tests; imports Ledger from ledger.core"
    ]
    assert rows(ask(demo, capsys, "tests", "summary")) == [
        "tests/test_report.py:1  1 test; imports ledger.report and uses summary"
    ]


def test_duplicates(demo, capsys):
    assert rows(ask(demo, capsys, "duplicates")) == [
        "src/ledger/core.py:21  function format_amount (2 files)",
        "src/ledger/export.py:10  function format_amount (2 files)",
    ]


def test_the_same_answers_over_mcp(demo):
    calls = [
        ("does_this_exist", "Ledger"),
        ("what_depends_on_this", "src/ledger/report.py"),
        ("what_docs_mention_this", "Ledger.balance"),
        ("what_tests_cover_this", "Ledger.balance"),
        ("what_is_defined_twice", ""),
    ]
    lines = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}}]
    lines += [
        {
            "jsonrpc": "2.0",
            "id": number,
            "method": "tools/call",
            "params": {"name": tool, "arguments": {"name": name}},
        }
        for number, (tool, name) in enumerate(calls, 1)
    ]
    done = subprocess.run(
        [sys.executable, "-m", "atlasx", "mcp", "--root", str(demo)],
        input="".join(json.dumps(line) + "\n" for line in lines).encode(),
        capture_output=True,
        env={**os.environ, "PYTHONPATH": str(SOURCE)},
        timeout=60,
        check=True,
    )
    replies = [json.loads(line) for line in done.stdout.decode("utf-8").splitlines()]
    texts = [reply["result"]["content"][0]["text"] for reply in replies[1:]]
    for (tool, name), text in zip(calls, texts, strict=True):
        question = {
            "does_this_exist": "find",
            "what_depends_on_this": "dependents",
            "what_docs_mention_this": "docs",
            "what_tests_cover_this": "tests",
            "what_is_defined_twice": "duplicates",
        }[tool]
        on_the_command_line = subprocess.run(
            [sys.executable, "-m", "atlasx", question, *([name] if name else [])],
            capture_output=True,
            cwd=demo,
            env={**os.environ, "PYTHONPATH": str(SOURCE)},
            timeout=60,
            check=False,
        )
        # Windows prints its lines with \r\n; the answer is the same text.
        printed = on_the_command_line.stdout.decode("utf-8").replace("\r\n", "\n")
        assert text + "\n" == printed, tool
