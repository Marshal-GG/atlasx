"""The MCP server: the protocol it speaks, and the questions it answers over it."""

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from atlasx import atlas, mcp

CORE = "class Tree:\n    def exists(self):\n        pass\n"


def write(root: Path, files: dict[str, str]) -> Path:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def server(root: Path, **settings) -> mcp.Server:
    return mcp.Server(root, atlas.Settings(**settings))


def call(handler: mcp.Server, tool: str, arguments: object, ident: int = 7) -> dict:
    return handler.handle(
        {
            "jsonrpc": "2.0",
            "id": ident,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        }
    )


def text_of(reply: dict) -> str:
    return reply["result"]["content"][0]["text"]


def converse(handler: mcp.Server, lines: list[str]) -> list[dict]:
    out = io.BytesIO()
    mcp.serve(handler, io.BytesIO("".join(line + "\n" for line in lines).encode()), out)
    return [json.loads(line) for line in out.getvalue().decode().splitlines()]


# The protocol


@pytest.mark.parametrize(
    ("asked", "answered"),
    [("2025-06-18", "2025-06-18"), ("2024-11-05", "2024-11-05"), ("1999-01-01", "2025-11-25")],
)
def test_initialize_agrees_a_protocol_version(tmp_path, asked, answered):
    reply = server(tmp_path).handle(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": asked}}
    )
    assert reply["id"] == 1
    assert reply["result"]["protocolVersion"] == answered
    assert reply["result"]["capabilities"] == {"tools": {"listChanged": False}}
    assert reply["result"]["serverInfo"]["name"] == "atlasx"


def test_a_notification_gets_no_reply(tmp_path):
    handler = server(tmp_path)
    assert handler.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert handler.handle({"jsonrpc": "2.0", "method": "tools/list"}) is None


def test_a_reply_from_the_client_gets_no_reply(tmp_path):
    assert server(tmp_path).handle({"jsonrpc": "2.0", "id": 4, "result": {}}) is None


def test_a_message_that_is_not_a_request_object_is_refused(tmp_path):
    handler = server(tmp_path)
    for message in ([1, 2], "text", {"id": 1, "method": "ping"}):
        reply = handler.handle(message)
        assert reply["error"]["code"] == -32600
        assert reply["id"] is None


def test_params_that_are_not_an_object_are_refused(tmp_path):
    reply = server(tmp_path).handle({"jsonrpc": "2.0", "id": 2, "method": "ping", "params": [1]})
    assert reply["error"]["code"] == -32602


def test_an_unknown_method_is_refused(tmp_path):
    reply = server(tmp_path).handle({"jsonrpc": "2.0", "id": 3, "method": "resources/list"})
    assert reply["error"] == {"code": -32601, "message": "method not found: resources/list"}


def test_ping_is_answered(tmp_path):
    assert server(tmp_path).handle({"jsonrpc": "2.0", "id": 5, "method": "ping"}) == {
        "jsonrpc": "2.0",
        "id": 5,
        "result": {},
    }


def test_a_line_that_is_not_json_is_refused_and_the_server_goes_on(tmp_path):
    replies = converse(server(tmp_path), ["{not json", '{"jsonrpc":"2.0","id":1,"method":"ping"}'])
    assert replies[0]["error"]["code"] == -32700
    assert replies[1] == {"jsonrpc": "2.0", "id": 1, "result": {}}


def test_a_failure_inside_a_question_does_not_end_the_server(tmp_path, monkeypatch):
    def broken(*args):
        raise RuntimeError("no luck")

    monkeypatch.setattr(mcp.questions, "find", broken)
    monkeypatch.setitem(mcp.questions.QUESTIONS, "find", broken)
    write(tmp_path, {"core.py": CORE})
    call_line = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 8,
            "method": "tools/call",
            "params": {"name": "does_this_exist", "arguments": {"name": "Tree"}},
        }
    )
    replies = converse(server(tmp_path), [call_line, '{"jsonrpc":"2.0","id":9,"method":"ping"}'])
    assert replies[0]["error"]["code"] == -32603
    assert "no luck" in replies[0]["error"]["message"]
    assert replies[1]["id"] == 9


# The tools


def test_the_tools_are_listed_with_what_they_need(tmp_path):
    reply = server(tmp_path).handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    tools = {tool["name"]: tool for tool in reply["result"]["tools"]}
    assert sorted(tools) == [
        "does_this_exist",
        "what_depends_on_this",
        "what_docs_mention_this",
        "what_is_defined_twice",
        "what_page_describes_this",
        "what_tests_cover_this",
    ]
    assert tools["does_this_exist"]["inputSchema"]["required"] == ["name"]
    assert "required" not in tools["what_is_defined_twice"]["inputSchema"]
    assert all(tool["annotations"]["readOnlyHint"] for tool in tools.values())


def test_each_tool_answers_as_the_command_does(tmp_path):
    write(
        tmp_path,
        {
            "core.py": CORE,
            "app.py": "from core import Tree\n",
            "tests/test_core.py": "from core import Tree\ndef test_it():\n    Tree()\n",
            "README.md": "Use `Tree`.\n",
            "other.py": "class Tree:\n    pass\n",
        },
    )
    handler = server(tmp_path)
    assert "core.py:1  class Tree" in text_of(call(handler, "does_this_exist", {"name": "Tree"}))
    assert "app.py:1  " in text_of(call(handler, "what_depends_on_this", {"name": "core.Tree"}))
    assert "README.md:1" in text_of(call(handler, "what_docs_mention_this", {"name": "Tree"}))
    assert "tests/test_core.py:1  1 test;" in text_of(
        call(handler, "what_tests_cover_this", {"name": "core.Tree"})
    )
    assert "class Tree (2 files)" in text_of(call(handler, "what_is_defined_twice", {}))


def test_a_name_passed_under_another_argument_is_taken(tmp_path):
    write(tmp_path, {"core.py": CORE})
    reply = call(server(tmp_path), "does_this_exist", {"symbol": "Tree"})
    assert "core.py:1  class Tree" in text_of(reply)
    assert reply["result"]["isError"] is False


@pytest.mark.parametrize("arguments", [{}, {"name": "  "}, {"name": 3}])
def test_a_tool_without_a_name_says_what_it_needs(tmp_path, arguments):
    reply = call(server(tmp_path), "what_depends_on_this", arguments)
    assert reply["result"]["isError"] is True
    assert "needs a name" in text_of(reply)


def test_an_unknown_tool_is_refused(tmp_path):
    reply = call(server(tmp_path), "delete_everything", {"name": "x"})
    assert reply["error"]["code"] == -32602


def test_arguments_that_are_not_an_object_are_refused(tmp_path):
    reply = call(server(tmp_path), "does_this_exist", ["Tree"])
    assert reply["error"]["code"] == -32602


def test_each_answer_is_about_the_files_as_they_are(tmp_path):
    write(tmp_path, {"core.py": CORE})
    handler = server(tmp_path)
    assert "class Tree" in text_of(call(handler, "does_this_exist", {"name": "Tree"}))
    write(tmp_path, {"core.py": "class Forest:\n    pass\n"})
    assert "is not a file, module or name" in text_of(
        call(handler, "does_this_exist", {"name": "Tree"})
    )


def test_the_atlas_is_worked_out_again_only_when_the_files_moved(tmp_path):
    write(tmp_path, {"core.py": CORE})
    handler = server(tmp_path)
    first = handler.atlas()
    assert handler.atlas() is first
    write(tmp_path, {"core.py": "class Forest:\n    pass\n"})
    assert handler.atlas() is not first


def test_the_tools_answer_when_the_index_cannot_be_written(tmp_path):
    write(tmp_path, {"core.py": CORE})
    (tmp_path / "taken").mkdir()
    reply = call(server(tmp_path, index="taken"), "does_this_exist", {"name": "Tree"})
    assert "core.py:1  class Tree" in text_of(reply)


def test_the_server_speaks_over_standard_input_and_output(tmp_path):
    write(tmp_path, {"café.py": "def thé():\n    pass\n"})
    lines = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "does_this_exist", "arguments": {"name": "thé"}},
        },
    ]
    source = str(Path(__file__).resolve().parents[1] / "src")
    environment = {**os.environ, "PYTHONPATH": source, "PYTHONIOENCODING": "ascii"}
    done = subprocess.run(
        [sys.executable, "-m", "atlasx", "mcp", "--root", str(tmp_path)],
        input="".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines).encode(),
        capture_output=True,
        env=environment,
        timeout=60,
        check=True,
    )
    replies = [json.loads(line) for line in done.stdout.decode("utf-8").splitlines()]
    assert [reply["id"] for reply in replies] == [1, 2]
    assert "café.py:1  function thé" in text_of(replies[1])
