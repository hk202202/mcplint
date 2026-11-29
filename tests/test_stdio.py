import io
import sys
import textwrap
from pathlib import Path

import pytest

from mcplint.stdio import FramingError, ProbeError, iter_messages, probe_stdio, split_command
from tests.helpers import alarm


def test_split_command_quotes_and_rejects_empty() -> None:
    assert split_command('python -c "print(1)"') == ["python", "-c", "print(1)"]
    with pytest.raises(ProbeError, match="empty"):
        split_command("   ")
    with pytest.raises(ProbeError, match="parse"):
        split_command('python "unterminated')


def test_iter_messages_ndjson_content_length_and_garbage() -> None:
    raw = b'{"id": 1}\n\n{"id": 2}\n'
    assert [message["id"] for message in iter_messages(io.BytesIO(raw))] == [1, 2]
    body = b'{"id": 3}'
    framed = f"Content-Length: {len(body)}\r\n\r\n".encode() + body + b'{"id": 4}\n'
    assert [message["id"] for message in iter_messages(io.BytesIO(framed))] == [3, 4]
    assert list(iter_messages(io.BytesIO(b""))) == []
    with pytest.raises(FramingError, match="unexpected"):
        list(iter_messages(io.BytesIO(b"hello\n")))


def test_iter_messages_reads_one_byte_at_a_time() -> None:
    class OneByte(io.BytesIO):
        def read(self, n: int = -1) -> bytes:
            del n
            return super().read(1)

        def read1(self, n: int = -1) -> bytes:
            return self.read(n)

    body = b'{"ok": true}'
    framed = b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body
    message = list(iter_messages(OneByte(framed)))
    assert message == [{"ok": True}]


ROOT = Path(__file__).resolve().parents[1]
CLEAN = {
    "name": "echo_text",
    "description": "Return the text the caller passed in, unchanged.",
    "inputSchema": {
        "type": "object",
        "properties": {"text": {"type": "string"}},
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": True, "destructiveHint": False},
}


def _write(tmp_path: Path, source: str, name: str = "server.py") -> str:
    path = tmp_path / name
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return f"{sys.executable} {path}"


def test_probe_flawed_server_matches_the_manifest() -> None:
    from mcplint.engine import lint
    from mcplint.manifest import load_manifest

    manifest = load_manifest(ROOT / "examples" / "flawed.manifest.json")
    command = f"{sys.executable} {ROOT / 'examples' / 'flawed_server.py'}"
    with alarm():
        live = probe_stdio(command, timeout=5)
    assert live.server_name == "flawed-example"
    assert live.protocol_version == "2025-06-18"
    assert live.instructions == manifest.instructions
    assert [tool.name for tool in live.tools] == [tool.name for tool in manifest.tools]
    assert len(live.resources) == 2
    assert len(live.prompts) == 2

    def signature(catalog: object) -> list[tuple[str, str, str, str]]:
        return [
            (item.rule_id, item.severity, item.pointer, item.message) for item in lint(catalog)
        ]

    assert signature(live) == signature(manifest)
    assert all(item.line is None for item in lint(live))
    assert any(item.line for item in lint(manifest))


def test_probe_pagination_and_content_length(tmp_path: Path) -> None:
    paging = _write(
        tmp_path,
        """
        import json, sys
        def read():
            while True:
                line = sys.stdin.buffer.readline()
                if not line:
                    return None
                text = line.decode().strip()
                if text:
                    return json.loads(text)
        def send(msg):
            sys.stdout.buffer.write(json.dumps(msg).encode() + b"\\n")
            sys.stdout.buffer.flush()
        def tool(name):
            return {
                "name": name,
                "description": "Return a constant string for a smoke test of pagination.",
                "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
                "annotations": {"readOnlyHint": True, "destructiveHint": False},
            }
        pages = [
            {"tools": [tool("page_one")], "nextCursor": "p2"},
            {"tools": [tool("page_two")]},
        ]
        index = {"n": 0}
        while True:
            msg = read()
            if msg is None:
                break
            method, mid = msg.get("method"), msg.get("id")
            if method == "initialize":
                send({"jsonrpc": "2.0", "id": mid, "result": {
                    "protocolVersion": msg["params"]["protocolVersion"],
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "pager", "version": "1"},
                    "instructions": "client=" + msg["params"]["clientInfo"]["name"],
                }})
            elif method == "tools/list":
                send({"jsonrpc": "2.0", "id": mid, "result": pages[index["n"]]})
                index["n"] += 1
            elif method in ("resources/list", "prompts/list"):
                key = "resources" if method.startswith("resources") else "prompts"
                send({"jsonrpc": "2.0", "id": mid, "result": {key: []}})
        """,
        "paging.py",
    )
    framed = _write(
        tmp_path,
        """
        import json, sys
        def read():
            while True:
                line = sys.stdin.buffer.readline()
                if not line:
                    return None
                text = line.decode().strip()
                if text:
                    return json.loads(text)
        def send(msg):
            body = json.dumps(msg).encode()
            sys.stdout.buffer.write(b"Content-Length: %d\\r\\n\\r\\n" % len(body))
            sys.stdout.buffer.write(body)
            sys.stdout.buffer.flush()
        tool = {
            "name": "echo_text",
            "description": "Return the text the caller passed in, unchanged.",
            "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True, "destructiveHint": False},
        }
        while True:
            msg = read()
            if msg is None:
                break
            method, mid = msg.get("method"), msg.get("id")
            if method and method.startswith("notifications/"):
                continue
            if method == "initialize":
                send({"jsonrpc": "2.0", "method": "notifications/message", "params": {"level": "info", "data": "ready"}})
                send({"jsonrpc": "2.0", "id": "server-1", "method": "roots/list"})
                send({"jsonrpc": "2.0", "id": mid, "result": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "framed", "version": "1"},
                }})
            elif method == "tools/list":
                send({"jsonrpc": "2.0", "id": mid, "result": {"tools": [tool]}})
            elif method in ("resources/list", "prompts/list"):
                key = "resources" if method.startswith("resources") else "prompts"
                send({"jsonrpc": "2.0", "id": mid, "result": {key: []}})
            elif "id" in msg:
                send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "no"}})
        """,
        "framed.py",
    )
    with alarm():
        paged = probe_stdio(paging, timeout=5)
        live = probe_stdio(framed, timeout=5)
    assert [tool.name for tool in paged.tools] == ["page_one", "page_two"]
    assert paged.instructions == "client=mcplint"
    assert live.server_name == "framed"
    assert [tool.name for tool in live.tools] == ["echo_text"]


def test_unsupported_resources_and_repeated_cursor(tmp_path: Path) -> None:
    unsupported = _write(
        tmp_path,
        """
        import json, sys
        def read():
            line = sys.stdin.buffer.readline()
            return json.loads(line) if line.strip() else None
        def send(msg):
            sys.stdout.buffer.write(json.dumps(msg).encode() + b"\\n")
            sys.stdout.buffer.flush()
        while True:
            msg = read()
            if not msg:
                break
            method, mid = msg.get("method"), msg.get("id")
            if method and method.startswith("notifications/"):
                continue
            if method == "initialize":
                send({"jsonrpc": "2.0", "id": mid, "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "tools-only", "version": "0"},
                }})
            elif method == "tools/list":
                send({"jsonrpc": "2.0", "id": mid, "result": {"tools": []}})
            elif "id" in msg:
                send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}})
        """,
        "unsupported.py",
    )
    repeat = _write(
        tmp_path,
        """
        import json, sys
        def read():
            line = sys.stdin.buffer.readline()
            return json.loads(line) if line.strip() else None
        def send(msg):
            sys.stdout.buffer.write(json.dumps(msg).encode() + b"\\n")
            sys.stdout.buffer.flush()
        tool = {
            "name": "echo_text",
            "description": "Return the text the caller passed in, unchanged.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True, "destructiveHint": False},
        }
        while True:
            msg = read()
            if not msg:
                break
            method, mid = msg.get("method"), msg.get("id")
            if method and method.startswith("notifications/"):
                continue
            if method == "initialize":
                send({"jsonrpc": "2.0", "id": mid, "result": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "serverInfo": {"name": "loop", "version": "0"},
                }})
            elif method == "tools/list":
                send({"jsonrpc": "2.0", "id": mid, "result": {"tools": [tool], "nextCursor": "again"}})
            elif "id" in msg:
                send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}})
        """,
        "repeat.py",
    )
    with alarm():
        catalog = probe_stdio(unsupported, timeout=5)
        with pytest.raises(ProbeError, match="repeated cursor"):
            probe_stdio(repeat, timeout=5)
    assert catalog.server_name == "tools-only"
    assert catalog.tools_status == "ok"
    assert catalog.resources_status == "unsupported"
    assert catalog.prompts_status == "unsupported"
    assert catalog.protocol_version == "2024-11-05"


def test_dead_server_timeout_and_garbage(tmp_path: Path) -> None:
    dead = _write(
        tmp_path,
        """
        import sys
        sys.stderr.write("boom\\n")
        sys.stderr.flush()
        raise SystemExit(3)
        """,
        "dead.py",
    )
    slow = _write(
        tmp_path,
        """
        import time
        time.sleep(30)
        """,
        "slow.py",
    )
    garbage = _write(
        tmp_path,
        """
        import sys
        sys.stdout.buffer.write(b"hello\\n")
        sys.stdout.buffer.flush()
        """,
        "garbage.py",
    )
    with alarm():
        with pytest.raises(ProbeError, match="boom") as dead_error:
            probe_stdio(dead, timeout=2)
        with pytest.raises(ProbeError, match="timed out"):
            probe_stdio(slow, timeout=0.4)
        with pytest.raises(ProbeError, match="unexpected stdout"):
            probe_stdio(garbage, timeout=2)
    assert "exited with code 3" in str(dead_error.value)
    with pytest.raises(ProbeError, match="could not start"):
        probe_stdio("mcplint-no-such-binary", timeout=2)
