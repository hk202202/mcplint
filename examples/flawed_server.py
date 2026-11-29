#!/usr/bin/env python3
"""Minimal stdio MCP server whose catalog is intentionally flawed.

The handshake is ordinary newline-delimited JSON-RPC. The problems mcplint
looks for live in the catalog next to this file (empty descriptions, a loose
schema, a duplicated name, a hidden character, a shell tool with no
destructiveHint, and so on). Point the server at another JSON file to reuse
the same handshake:

    python examples/flawed_server.py path/to/manifest.json

This file uses the standard library only.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    path = Path(args[0]) if args else Path(__file__).resolve().with_name("flawed.manifest.json")
    try:
        catalog = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"flawed_server: {exc}", file=sys.stderr)
        return 2
    if not isinstance(catalog, dict):
        print("flawed_server: manifest must be a JSON object", file=sys.stderr)
        return 2
    while True:
        message = _read()
        if message is None:
            return 0
        if message is _BLANK:
            continue
        _handle(message, catalog)


_BLANK = object()


def _read() -> dict[str, Any] | object | None:
    line = sys.stdin.buffer.readline()
    if not line:
        return None
    text = line.decode("utf-8").strip()
    if not text:
        return _BLANK
    try:
        message = json.loads(text)
    except json.JSONDecodeError:
        _send(
            {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "Parse error"},
            }
        )
        return _BLANK
    if not isinstance(message, dict):
        _send(
            {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid request"},
            }
        )
        return _BLANK
    return message


def _handle(message: dict[str, Any], catalog: dict[str, Any]) -> None:
    method = message.get("method")
    has_id = "id" in message
    mid = message.get("id")
    if not isinstance(method, str):
        if has_id:
            _error(mid, -32600, "Invalid request")
        return
    if method.startswith("notifications/"):
        return
    if not has_id:
        return
    params = message.get("params")
    if not isinstance(params, dict):
        params = {}
    if method == "initialize":
        _send({"jsonrpc": "2.0", "id": mid, "result": _initialize(params, catalog)})
        return
    if method == "ping":
        _send({"jsonrpc": "2.0", "id": mid, "result": {}})
        return
    if method == "tools/list":
        _send({"jsonrpc": "2.0", "id": mid, "result": {"tools": _page(catalog, "tools", params)}})
        return
    if method == "resources/list":
        _send(
            {
                "jsonrpc": "2.0",
                "id": mid,
                "result": {"resources": _page(catalog, "resources", params)},
            }
        )
        return
    if method == "prompts/list":
        _send(
            {
                "jsonrpc": "2.0",
                "id": mid,
                "result": {"prompts": _page(catalog, "prompts", params)},
            }
        )
        return
    _error(mid, -32601, f"Method not found: {method}")


def _initialize(params: dict[str, Any], catalog: dict[str, Any]) -> dict[str, Any]:
    requested = params.get("protocolVersion")
    protocol = requested if isinstance(requested, str) and requested else "2025-06-18"
    info = catalog.get("serverInfo")
    if not isinstance(info, dict):
        info = {}
    result: dict[str, Any] = {
        "protocolVersion": protocol,
        "capabilities": {
            "tools": {"listChanged": False},
            "resources": {"listChanged": False},
            "prompts": {"listChanged": False},
        },
        "serverInfo": {
            "name": info.get("name") if isinstance(info.get("name"), str) else "flawed-example",
            "version": info.get("version") if isinstance(info.get("version"), str) else "0.0.1",
        },
    }
    instructions = catalog.get("instructions")
    if isinstance(instructions, str):
        result["instructions"] = instructions
    return result


def _page(catalog: dict[str, Any], key: str, params: dict[str, Any]) -> list[Any]:
    # The whole catalog was returned on the first page. A cursor means the
    # client asked for a page this server does not have.
    if params.get("cursor"):
        return []
    items = catalog.get(key) or []
    if not isinstance(items, list):
        return []
    return items


def _error(mid: Any, code: int, message: str) -> None:
    _send({"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}})


def _send(message: dict[str, Any]) -> None:
    data = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    sys.stdout.buffer.write(data + b"\n")
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    raise SystemExit(main())
