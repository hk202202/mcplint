"""Speak MCP over stdio: spawn a server, initialize, and list its catalog.

The client writes newline-delimited JSON-RPC, which is the current stdio
transport. When it reads, it also accepts the older Content-Length framing
used by some servers, so a smoke test still works if the server replies that
way.
"""

from __future__ import annotations

import json
import os
import queue
import shlex
import signal
import subprocess
import threading
import time
from collections.abc import Iterator
from typing import Any, BinaryIO

from mcplint import __version__
from mcplint.manifest import ManifestError, catalog_from_data
from mcplint.model import Catalog

PROTOCOL_VERSION = "2025-06-18"
MAX_MESSAGE_BYTES = 8 * 1024 * 1024
_PAGE_LIMIT = 50
_EOF = object()


class ProbeError(Exception):
    """The stdio server could not be started or did not complete the handshake."""


class FramingError(ProbeError):
    """Stdout was not a JSON-RPC message."""


class RpcError(ProbeError):
    def __init__(self, error: dict[str, Any]):
        self.code = error.get("code")
        self.message = str(error.get("message", ""))
        super().__init__(f"{self.code}: {self.message}")


def split_command(command: str) -> list[str]:
    """Split a command the way a POSIX shell would, without invoking a shell."""

    try:
        argv = shlex.split(command, posix=True)
    except ValueError as exc:
        raise ProbeError(f"could not parse stdio command: {exc}") from exc
    if not argv:
        raise ProbeError("stdio command is empty")
    return argv


def probe_stdio(command: str, *, timeout: float) -> Catalog:
    if timeout <= 0:
        raise ProbeError("timeout must be positive")
    with StdioClient(command, timeout=timeout) as client:
        return client.collect()


def iter_messages(stream: BinaryIO) -> Iterator[dict[str, Any]]:
    """Yield JSON-RPC objects from an MCP stdio byte stream."""

    buf = bytearray()

    def pull(needed: int) -> bool:
        while len(buf) < needed:
            chunk = _read_available(stream, max(4096, needed - len(buf)))
            if not chunk:
                return False
            buf.extend(chunk)
            if len(buf) > MAX_MESSAGE_BYTES:
                raise FramingError("message exceeds 8 MiB")
        return True

    if not pull(1):
        return
    if bytes(buf).startswith(b"\xef\xbb\xbf"):
        del buf[:3]

    while True:
        while buf and bytes(buf[:1]) in (b" ", b"\t", b"\r", b"\n"):
            del buf[:1]
        if not buf:
            if not pull(1):
                return
            continue
        if buf[:1] == b"{":
            while b"\n" not in buf:
                if not pull(len(buf) + 1):
                    line = bytes(buf).strip()
                    buf.clear()
                    if line:
                        yield _decode_json(line)
                    return
            raw = bytes(buf)
            line, _, rest = raw.partition(b"\n")
            buf[:] = rest
            line = line.strip()
            if line:
                yield _decode_json(line)
            continue
        if _header_prefix(buf):
            if not bytes(buf).lower().startswith(b"content-length:"):
                if not pull(len(b"content-length:")):
                    raise FramingError("truncated Content-Length header")
                continue
            while b"\r\n\r\n" not in buf and b"\n\n" not in buf:
                if not pull(len(buf) + 1):
                    raise FramingError("truncated Content-Length header")
            raw = bytes(buf)
            if b"\r\n\r\n" in raw:
                header, rest = raw.split(b"\r\n\r\n", 1)
            else:
                header, rest = raw.split(b"\n\n", 1)
            length = _content_length(header)
            buf[:] = rest
            if length > MAX_MESSAGE_BYTES:
                raise FramingError("message exceeds 8 MiB")
            if not pull(length):
                raise FramingError("truncated Content-Length body")
            body = bytes(buf[:length])
            del buf[:length]
            yield _decode_json(body)
            continue
        preview = bytes(buf[:40])
        raise FramingError(f"unexpected stdout bytes: {preview!r}")


class StdioClient:
    def __init__(self, command: str, *, timeout: float) -> None:
        self.command = command
        self.timeout = timeout
        self.argv = split_command(command)
        self.proc: subprocess.Popen[bytes] | None = None
        self._queue: queue.Queue[Any] = queue.Queue()
        self._stderr: list[bytes] = []
        self._id = 0
        self._closed = False
        self._out_thread: threading.Thread | None = None
        self._err_thread: threading.Thread | None = None

    def __enter__(self) -> StdioClient:
        self._start()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> bool:
        self.close()
        return False

    def collect(self) -> Catalog:
        try:
            result = self._request(
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "mcplint", "version": __version__},
                },
            )
        except RpcError as exc:
            raise ProbeError(self._with_stderr(f"initialize failed: {exc}")) from exc
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        tools, tools_status = self._list("tools/list", "tools")
        if tools_status == "unsupported":
            raise ProbeError(self._with_stderr("server does not implement tools/list"))
        resources, resources_status = self._list("resources/list", "resources")
        prompts, prompts_status = self._list("prompts/list", "prompts")
        server = result.get("serverInfo")
        if not isinstance(server, dict):
            server = {}
        instructions = result.get("instructions")
        if not isinstance(instructions, str):
            instructions = None
        protocol = result.get("protocolVersion")
        if not isinstance(protocol, str):
            protocol = None
        capabilities = result.get("capabilities")
        if not isinstance(capabilities, dict):
            capabilities = {}
        try:
            return catalog_from_data(
                {
                    "serverInfo": server,
                    "protocolVersion": protocol,
                    "instructions": instructions,
                    "capabilities": capabilities,
                    "tools": tools,
                    "resources": resources,
                    "prompts": prompts,
                },
                source_kind="stdio",
                source_label=self.command,
                tools_status=tools_status,
                resources_status=resources_status,
                prompts_status=prompts_status,
            )
        except ManifestError as exc:
            raise ProbeError(str(exc)) from exc

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        proc = self.proc
        if proc is None:
            return
        if proc.stdin is not None and not proc.stdin.closed:
            try:
                proc.stdin.close()
            except OSError:
                pass
        if proc.poll() is None:
            try:
                proc.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                _kill_process(proc)
        if proc.poll() is None:
            _kill_process(proc)
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        if self._out_thread is not None:
            self._out_thread.join(timeout=2)
        if self._err_thread is not None:
            self._err_thread.join(timeout=2)

    def _start(self) -> None:
        env = os.environ.copy()
        env.setdefault("PYTHONUNBUFFERED", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        try:
            self.proc = subprocess.Popen(
                self.argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                start_new_session=True,
                # Unbuffered pipes. A buffered stdout read waits until its
                # buffer fills or the process exits, which deadlocks a server
                # that writes one JSON line and then waits for the next request.
                bufsize=0,
            )
        except FileNotFoundError as exc:
            raise ProbeError(f"could not start {self.argv[0]!r}: {exc}") from exc
        except OSError as exc:
            raise ProbeError(f"could not start {self.argv[0]!r}: {exc}") from exc
        self._out_thread = threading.Thread(
            target=self._pump_stdout, name="mcplint-stdout", daemon=True
        )
        self._err_thread = threading.Thread(
            target=self._pump_stderr, name="mcplint-stderr", daemon=True
        )
        self._out_thread.start()
        self._err_thread.start()

    def _pump_stdout(self) -> None:
        assert self.proc is not None and self.proc.stdout is not None
        try:
            for message in iter_messages(self.proc.stdout):
                self._queue.put(message)
        except Exception as exc:
            self._queue.put(exc)
        finally:
            self._queue.put(_EOF)

    def _pump_stderr(self) -> None:
        assert self.proc is not None and self.proc.stderr is not None
        try:
            while True:
                chunk = _read_available(self.proc.stderr, 4096)
                if not chunk:
                    break
                self._stderr.append(chunk)
        except Exception:
            return

    def _send(self, message: dict[str, Any]) -> None:
        if self.proc is None or self.proc.stdin is None:
            raise ProbeError("server is not running")
        data = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        try:
            self.proc.stdin.write(data + b"\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise ProbeError(self._with_stderr(f"server closed stdin ({exc})")) from exc

    def _request(self, method: str, params: dict[str, Any] | None) -> dict[str, Any]:
        self._id += 1
        request_id = self._id
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            payload["params"] = params
        self._send(payload)
        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ProbeError(
                    self._with_stderr(f"timed out after {self.timeout:g}s waiting for {method}")
                )
            try:
                item = self._queue.get(timeout=remaining)
            except queue.Empty:
                raise ProbeError(
                    self._with_stderr(f"timed out after {self.timeout:g}s waiting for {method}")
                ) from None
            if item is _EOF:
                raise ProbeError(
                    self._with_stderr(f"server closed stdout while waiting for {method}")
                )
            if isinstance(item, Exception):
                raise ProbeError(self._with_stderr(str(item))) from item
            if not isinstance(item, dict):
                continue
            if (
                "method" in item
                and "id" in item
                and "result" not in item
                and "error" not in item
            ):
                self._reject_server_request(item)
                continue
            if "method" in item and "id" not in item:
                continue
            if not _same_id(item.get("id"), request_id):
                continue
            if "error" in item:
                error = item["error"]
                if not isinstance(error, dict):
                    error = {"code": None, "message": str(error)}
                raise RpcError(error)
            result = item.get("result")
            if result is None:
                return {}
            if not isinstance(result, dict):
                raise ProbeError(f"{method} result is not an object")
            return result

    def _reject_server_request(self, item: dict[str, Any]) -> None:
        self._send(
            {
                "jsonrpc": "2.0",
                "id": item.get("id"),
                "error": {
                    "code": -32601,
                    "message": f"mcplint does not handle {item.get('method')}",
                },
            }
        )

    def _list(self, method: str, key: str) -> tuple[list[Any], str]:
        items: list[Any] = []
        cursor: str | None = None
        seen: set[str] = set()
        for _ in range(_PAGE_LIMIT):
            params: dict[str, Any] = {}
            if cursor is not None:
                params["cursor"] = cursor
            try:
                result = self._request(method, params)
            except RpcError as exc:
                if _unsupported(exc) and not items and cursor is None:
                    return [], "unsupported"
                raise ProbeError(self._with_stderr(f"{method} failed: {exc}")) from exc
            batch = result.get(key, [])
            if batch is None:
                batch = []
            if not isinstance(batch, list):
                raise ProbeError(f"{method} result {key!r} is not a list")
            items.extend(batch)
            nxt = result.get("nextCursor")
            if not nxt:
                return items, "ok"
            if not isinstance(nxt, str):
                raise ProbeError(f"{method} nextCursor is not a string")
            if nxt in seen:
                raise ProbeError(f"{method} repeated cursor {nxt!r}")
            seen.add(nxt)
            cursor = nxt
        raise ProbeError(f"{method} returned more than {_PAGE_LIMIT} pages")

    def _with_stderr(self, message: str) -> str:
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                proc.wait(timeout=0.2)
            except subprocess.TimeoutExpired:
                pass
        if self._err_thread is not None:
            self._err_thread.join(timeout=0.2)
        text = b"".join(self._stderr).decode("utf-8", errors="replace").strip()
        parts = [message]
        if proc is not None and proc.poll() is not None:
            parts.append(f"server process exited with code {proc.returncode}")
        if text:
            parts.append("stderr:\n" + text[-2000:])
        return "\n".join(parts)


def _kill_process(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        proc.kill()
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=2)


def _read_available(stream: BinaryIO, size: int) -> bytes:
    """Read bytes already written, without waiting to fill ``size``.

    ``BufferedReader.read(n)`` blocks until it has n bytes or hits EOF. An MCP
    server writes one message and waits, so that call deadlocks. ``read1``
    performs a single raw read. Raw streams just use ``read``.
    """

    read1 = getattr(stream, "read1", None)
    if read1 is not None:
        return read1(size)
    return stream.read(size)


def _header_prefix(buf: bytearray) -> bool:
    lower = bytes(buf[:15]).lower()
    return b"content-length:".startswith(lower) or lower.startswith(b"content-length:")


def _content_length(header: bytes) -> int:
    length: int | None = None
    for raw_line in header.split(b"\n"):
        line = raw_line.strip(b"\r")
        if b":" not in line:
            continue
        key, value = line.split(b":", 1)
        if key.strip().lower() != b"content-length":
            continue
        try:
            length = int(value.strip())
        except ValueError as exc:
            raise FramingError("invalid Content-Length") from exc
    if length is None or length < 0:
        raise FramingError("missing Content-Length")
    return length


def _decode_json(payload: bytes) -> dict[str, Any]:
    try:
        value = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FramingError(f"invalid JSON-RPC message: {exc}") from exc
    if not isinstance(value, dict):
        raise FramingError("JSON-RPC message is not an object")
    return value


def _same_id(got: Any, expected: int) -> bool:
    if got is None:
        return False
    return got == expected or str(got) == str(expected)


def _unsupported(exc: RpcError) -> bool:
    if exc.code == -32601:
        return True
    message = exc.message.lower()
    return "method not found" in message or "unknown method" in message
