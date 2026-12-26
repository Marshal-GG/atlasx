"""The atlas's questions over MCP: ``atlasx mcp`` speaks JSON-RPC 2.0 on its standard input
and output, one message on each line, as MCP's stdio transport does.

It needs nothing outside the standard library: a server that only offers tools uses a small
part of the protocol, which is written here.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import IO

from atlasx import atlas, pages, questions
from atlasx._version import __version__
from atlasx.languages import EVERY, spoken

# The protocol versions this server can speak, newest last.
VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")

INSTRUCTIONS = (
    f"Ask these tools about the repository's {spoken(EVERY, 'and')} code and its Markdown docs "
    "before you change, delete or add code: whether a name already exists, what depends on it, "
    "which docs mention it, which page describes it and which tests cover it. Every answer is "
    "about the files as they are now."
)

_NAME = {
    "type": "string",
    "description": (
        "A function, class, type, method or setting, such as Tree.exists; a module, such as "
        "pkg.core or shop/cart; or a file's path from the root of the repository"
    ),
}

TOOLS = [
    {
        "name": "does_this_exist",
        "question": "find",
        "description": (
            "Where is a function, class, type, method, setting or module defined? Use it before "
            "you write something new, so as not to write a second copy, and to find a name's "
            "file and line. Offers close names when nothing matches."
        ),
    },
    {
        "name": "what_depends_on_this",
        "question": "dependents",
        "description": (
            "Which files import a module or file, or import and use a name? Use it before you "
            "change or delete anything: the answer is not in the file itself. Direct "
            "dependents only; imports made at run time are not seen."
        ),
    },
    {
        "name": "what_docs_mention_this",
        "question": "docs",
        "description": (
            "Which Markdown docs cite a file by its path, or a name written as code? Use it "
            "when you change or remove something, to find the docs to update. Records of the "
            "past, such as changelogs, are listed apart and are not to be edited."
        ),
    },
    {
        "name": "what_page_describes_this",
        "question": "pages",
        "description": (
            "Which Markdown page says that it describes this file? Use it when you change a file "
            "of code: the page changes with it, in the same commit. Takes the file's path from "
            "the root of the repository."
        ),
    },
    {
        "name": "what_tests_cover_this",
        "question": "tests",
        "description": (
            "Which test files import a module or file, or import and use a name, and how many "
            "tests each holds? None is a finding: what you are about to change has no test."
        ),
    },
    {
        "name": "what_is_defined_twice",
        "question": "duplicates",
        "description": (
            "Which functions and classes are defined, under the same name, in more than one "
            "file that is not a test? Give a name to look only at names holding it."
        ),
    },
]
_BY_NAME = {tool["name"]: tool for tool in TOOLS}


def tool_list() -> list[dict]:
    """The tools as MCP lists them."""
    listed = []
    for tool in TOOLS:
        optional = tool["question"] == "duplicates"
        schema: dict = {"type": "object", "properties": {"name": _NAME}}
        if not optional:
            schema["required"] = ["name"]
        listed.append(
            {
                "name": tool["name"],
                "description": tool["description"],
                "inputSchema": schema,
                "annotations": {"readOnlyHint": True, "openWorldHint": False},
            }
        )
    return listed


class Server:
    """Answers MCP messages about the repository at [root]."""

    def __init__(
        self, root: Path, settings: atlas.Settings, about_pages: pages.Settings | None = None
    ) -> None:
        self.root = root
        self.settings = settings
        self.about_pages = about_pages
        self._known: questions.Atlas | None = None

    def atlas(self) -> questions.Atlas:
        """The atlas, brought up to date with the files; worked out again only when they moved."""
        try:
            done = atlas.refresh(self.root, self.settings)
        except OSError:
            done = atlas.refresh(self.root, self.settings, write=False)
        if self._known is None or done.changed:
            self._known = questions.Atlas(done.index, self.settings)
        return self._known

    def handle(self, message: object) -> dict | None:
        """The reply to one message, or None when it needs none (a notification)."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(None, -32600, "invalid request: expected a JSON-RPC 2.0 object")
        if "id" not in message:
            # A notification, such as notifications/initialized, never gets a reply.
            return None
        if "method" not in message and ("result" in message or "error" in message):
            # A reply to a request; this server sends none, so there is nothing to answer.
            return None
        ident = message["id"]
        method = message.get("method")
        params = message.get("params", {})
        if not isinstance(method, str):
            return _error(ident, -32600, "invalid request: no method")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return _error(ident, -32602, "params must be an object")
        if method == "initialize":
            asked = params.get("protocolVersion")
            return _result(
                ident,
                {
                    "protocolVersion": asked if asked in VERSIONS else VERSIONS[-1],
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "atlasx", "version": __version__},
                    "instructions": INSTRUCTIONS,
                },
            )
        if method == "ping":
            return _result(ident, {})
        if method == "tools/list":
            return _result(ident, {"tools": tool_list()})
        if method == "tools/call":
            return self._call(ident, params)
        return _error(ident, -32601, f"method not found: {method}")

    def _call(self, ident: object, params: dict) -> dict:
        tool = _BY_NAME.get(params.get("name"))
        if tool is None:
            return _error(ident, -32602, f"unknown tool: {params.get('name')}")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _error(ident, -32602, "arguments must be an object")
        name = arguments.get("name")
        if name is None:
            # A caller may guess the argument's name; any one piece of text will do.
            texts = [value for value in arguments.values() if isinstance(value, str)]
            name = texts[0] if len(texts) == 1 else None
        question = tool["question"]
        if question == "duplicates":
            name = name or ""
        if not isinstance(name, str) or (not name.strip() and question != "duplicates"):
            return _result(ident, _text(f"{tool['name']} needs a name: pass it as name.", True))
        if question == "pages":
            answer = pages.pages(pages.Pages(self.root, self.about_pages), name)
            return _result(ident, _text(answer.text(), False))
        known = self.atlas()
        if question == "duplicates":
            answer = questions.duplicates(known, name)
        else:
            answer = questions.QUESTIONS[question](known, name)
        return _result(ident, _text(answer.text(), False))


def _result(ident: object, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": ident, "result": result}


def _error(ident: object, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message}}


def _text(text: str, failed: bool) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": failed}


def serve(server: Server, reader: IO[bytes], writer: IO[bytes]) -> None:
    """Answer each line of [reader] on [writer] until [reader] ends."""
    for raw in reader:
        if not raw.strip():
            continue
        try:
            message = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError):
            reply: dict | None = _error(None, -32700, "parse error: a line is not JSON")
        else:
            try:
                reply = server.handle(message)
            except Exception as error:
                # One bad message must not end the server, and every tool with it.
                ident = message.get("id") if isinstance(message, dict) else None
                reply = _error(ident, -32603, f"internal error: {type(error).__name__}: {error}")
        if reply is not None:
            writer.write(json.dumps(reply, ensure_ascii=False).encode("utf-8") + b"\n")
            writer.flush()


def main(root: Path, settings: atlas.Settings, about_pages: pages.Settings | None = None) -> int:
    serve(Server(root, settings, about_pages), sys.stdin.buffer, sys.stdout.buffer)
    return 0
